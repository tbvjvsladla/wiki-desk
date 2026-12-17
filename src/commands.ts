// 명령 구현(통합 계층). CLI는 이 함수들을 그대로 호출하고 JSON을 출력한다.
// 쓰기는 Transaction(scope = wiki_dir) 경유 — 원문 경로에는 쓰기 경로 자체가 없다.
// 예외 하나: remove 뒤 비게 된 위키 안 디렉터리 정리(pruneEmptyAncestors)는 rmdir을 직접 쓴다(빈 디렉터리만, wiki_dir 안).
import fs from "node:fs";
import { isUtf8 } from "node:buffer";
import path from "node:path";
import type { Contract, HeadingNode, IndexDoc, QueryResult, CheckIssue, Card, DeprecatedNotice } from "./types.ts";
import { Transaction, readRegular, sha256, safeRelative, isSafeRelative, canonicalRoot, isBelow, SHA256_HEX } from "./fs-safety.ts";
import type { Write } from "./fs-safety.ts";
import { findContract, validateContract, authorityFor, ruleFor, listSources, WIKI_DIRS, CONTRACT_FILE } from "./contract.ts";
import { splitFrontmatter, emitYaml, locate, bodyText } from "./frontmatter.ts";
import { buildCard, checkStructure, inferFromPath, mapFrontmatter } from "./mapping.ts";
import { renderCard, tryParseCard, checkConcept, freshnessOf, isAllowedRootIndexKey } from "./okf.ts";
import { headingTree } from "./tree.ts";
import { normalize, queryTokens } from "./tokenize.ts";
import { loadOrRebuild, scoreQuery, termWeights } from "./index.ts";
import { findSpans, matchingLines } from "./query.ts";
import { buildLinkIndex, relatedFor } from "./links.ts";
import {
  DEFAULT_GRAPH_SEED_K,
  DEFAULT_RRF_ARM_CAP,
  DEFAULT_RRF_K,
  DEFAULT_RRF_WEIGHTS,
  DEFAULT_TEMPORAL_HALF_LIFE_DAYS,
  capPerSource,
  extractDocTimestamp,
  graphExpandArm,
  parseDateBound,
  reciprocalRankFusion,
  temporalArm,
} from "./recall.ts";
import { parseRef, readSpan } from "./read.ts";
import { DEFAULT_GLOSSARY, GLOSSARY_FILE, expandTerms, extractPairs, filterCommon, filterUnambiguous, parseGlossary } from "./glossary.ts";

// 위키 bundle 안 고정 파일명. OKF §3.1 예약 파일과 운영 파일.
const GITIGNORE_FILE = ".gitignore";
const INDEX_FILE = "index.md";
const LOG_FILE = "log.md";
const RECEIPT_FILE = "receipt.json";
const INDEX_CACHE_FILE = "index.json";
const OKF_VERSION = "0.3";
// OKF §5.2 사람/기계 확인 이력 키 — 확인한 내용에 묶이므로 원문이 바뀌면 옮기지 않는다
const HUMAN_ATTESTATION_KEY = "verified";
const LOG_HEADER = "# 위키 변경 이력\n";
// 카드 파일명 = 원문 상대경로 + 이 접미사. 원문 이름(index.md·log.md·.txt·.MD)과 무관하게 OKF concept(.md)이 되고,
// 접미사를 떼면 원문 경로로 되돌아가는 1:1 대응이 된다.
const CARD_SUFFIX = ".card.md";
const MD_SUFFIX = ".md";
// 날짜 그룹 헤딩(OKF §9) — ISO 날짜 길이
const ISO_DATE_LEN = 10;

type Wiki = { root: string; contract: Contract; wikiDir: string };
type Receipt = { files: Record<string, string> };

const open = (root: string): Wiki => {
  const r = canonicalRoot(root);
  const { wikiDir, contract } = findContract(r);
  return { root: r, contract, wikiDir };
};
const inWiki = (w: Wiki, ...parts: string[]): string => path.posix.join(w.wikiDir, ...parts);
const cardRel = (w: Wiki, src: string): string => inWiki(w, w.contract.layout.cards_dir, src + CARD_SUFFIX);
const archiveRel = (w: Wiki, src: string): string => inWiki(w, w.contract.layout.archive_dir, src + CARD_SUFFIX);
const cacheRel = (w: Wiki, name: string): string => inWiki(w, w.contract.layout.cache_dir, name);
const exists = (root: string, rel: string): boolean => fs.existsSync(path.join(root, rel));
const splitLines = (text: string): string[] => text.split(/\r?\n/);

/** 원문 읽기: 해시는 원 바이트 기준(모든 명령 공통). UTF-8이 아니면 사유를 돌려주고 손실 디코딩본으로 색인한다. */
function readSource(root: string, rel: string): { sha: string; text: string; decodeError: string | null } {
  const buf = readRegular(root, rel);
  return { sha: sha256(buf), text: buf.toString("utf8"), decodeError: isUtf8(buf) ? null : "원문이 UTF-8이 아님(손실 디코딩으로 색인)" };
}
const readText = (root: string, rel: string): string => readRegular(root, rel).toString("utf8");

/** dir(루트 상대) 아래 파일의 dir 기준 상대 경로 목록(정렬). 없으면 빈 목록. */
function listFiles(root: string, dir: string, skip: Set<string> = new Set()): string[] {
  const out: string[] = [];
  const walk = (rel: string): void => {
    for (const e of fs.readdirSync(path.join(root, dir, rel), { withFileTypes: true })) {
      const child = rel === "" ? e.name : `${rel}/${e.name}`;
      if (skip.has(child)) continue;
      if (e.isSymbolicLink()) throw new Error(`위키 안 심볼릭링크 거부: ${dir}/${child}`);
      if (e.isDirectory()) walk(child);
      else if (e.isFile()) out.push(child);
    }
  };
  if (exists(root, dir)) walk("");
  return out.sort();
}

/** cards/archive 디렉터리의 카드 → 원문 경로. 접미사 규칙 밖 파일은 unrecognized로 따로 돌려준다. */
function listCards(w: Wiki, dirName: string): { sources: string[]; unrecognized: string[] } {
  const dir = inWiki(w, dirName);
  const files = listFiles(w.root, dir);
  return {
    sources: files.filter((f) => f.endsWith(CARD_SUFFIX)).map((f) => f.slice(0, -CARD_SUFFIX.length)),
    unrecognized: files.filter((f) => !f.endsWith(CARD_SUFFIX)).map((f) => `${dir}/${f}`),
  };
}

/** receipt(추적 대상): 위키 생성물의 sha. 입력 계약 — 위키 밖 경로·잘못된 해시면 거부. */
function readReceipt(w: Wiki): Receipt {
  const rel = inWiki(w, RECEIPT_FILE);
  if (!exists(w.root, rel)) throw new Error(`receipt 없음(${rel}) — 생성물 소유 근거가 없어 적용 거부. init으로 만든 위키인지 확인`);
  const raw = parseJsonAt(readText(w.root, rel), rel);
  const files = (raw as { files?: unknown }).files;
  if (typeof files !== "object" || files === null || Array.isArray(files)) throw new Error(`receipt 형식 오류: files 객체 필요 (${rel})`);
  for (const [f, sha] of Object.entries(files as Record<string, unknown>)) {
    if (!isSafeRelative(f) || !isBelow(f, w.wikiDir) || typeof sha !== "string" || !SHA256_HEX.test(sha)) {
      throw new Error(`receipt 형식 오류: 위키 밖 경로이거나 해시가 아님 — ${f} (${rel})`);
    }
  }
  return { files: files as Record<string, string> };
}

/** JSON 문법 오류에 파일 경로를 붙여 다시 던진다(원래 오류는 cause로 보존 — 삼키지 않음) */
function parseJsonAt(text: string, rel: string): unknown {
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new Error(`JSON 형식 오류(${rel}): ${(err as Error).message}`, { cause: err });
  }
}

const gitignoreBytes = (contract: Contract): Buffer => Buffer.from(`${contract.layout.cache_dir}/\n`);

const receiptBytes = (files: Record<string, string>): Buffer => {
  const sorted = Object.fromEntries(Object.entries(files).sort(([a], [b]) => (a < b ? -1 : 1)));
  return Buffer.from(JSON.stringify({ files: sorted }, null, 1) + "\n");
};

/**
 * writes를 receipt 갱신과 함께 하나의 트랜잭션으로 계획·적용.
 * owners: 쓴 바이트의 해시 대신 지정한 소유 기록을 남길 경로(null = 소유 기록 없음).
 * 보존 이동처럼 바이트를 옮기기만 할 때 원래 소유 상태(사람 수정 여부)를 그대로 넘기는 데 쓴다.
 */
function commit(w: Wiki, writes: Write[], receipt: Receipt, owners: Map<string, string | null> = new Map()): void {
  const files = { ...receipt.files };
  for (const wr of writes) {
    if (wr.data === null) delete files[wr.rel];
    else files[wr.rel] = sha256(wr.data);
  }
  for (const [rel, owned] of owners) {
    if (owned === null) delete files[rel];
    else files[rel] = owned;
  }
  const tx = new Transaction(w.root, [w.wikiDir]);
  tx.apply(tx.plan([...writes, { rel: inWiki(w, RECEIPT_FILE), data: receiptBytes(files) }]));
}

/**
 * 카드 소유 상태.
 * - owned: receipt 해시와 바이트가 같다(도구가 마지막에 쓴 그대로)
 * - owned-with-human-keys: 사람이 frontmatter에 OKF 키(verified 등)만 더했다 — 카드 키·본문은 도구 것 그대로.
 *   receipt에는 사람 키를 뺀 렌더의 해시를 둔다. 원문이 바뀌면 갱신하되 사람 키는 다시 쓴다.
 * - edited: 그 밖의 수정(본문·카드 키 변경·형식 오류) — 덮어쓰지 않는다(protected)
 */
type Ownership =
  | { state: "absent" }
  | { state: "owned" | "owned-with-human-keys"; text: string; card: Card | null }
  | { state: "edited"; text: string; card: Card | null };

const pureSha = (card: Card): string => sha256(renderCard({ ...card, extra: {} }));

/**
 * 사람이 더한 내용이 도구 렌더로 손실 없이 다시 쓰이는가: 카드 frontmatter의 모든 줄이 도구 렌더(사람 키 포함)에 그대로 있어야 한다.
 * 주석·다른 따옴표·들여쓰기 등 도구가 재현하지 못하는 모양은 하나라도 있으면 false — 사람 글로 보고 보호한다.
 * 키의 위치는 상관없다(줄 집합 비교).
 */
function rerenderLossless(text: string, card: Card): boolean {
  const located = locate(text);
  if (located.kind !== "found") return false;
  // 비교 대상은 도구 렌더의 frontmatter 줄만 — 본문 줄(`# 제목` 등)과 우연히 같은 주석이 통과하지 않도록
  const rendered = locate(renderCard(card));
  const canon = new Set(rendered.kind === "found" ? rendered.raw.split("\n") : []);
  return located.raw.split("\n").every((line) => canon.has(line));
}

function cardOwnership(w: Wiki, receipt: Receipt, rel: string): Ownership {
  if (!exists(w.root, rel)) return { state: "absent" };
  const text = readText(w.root, rel);
  const parsed = tryParseCard(text, rel);
  const card = "card" in parsed ? parsed.card : null;
  if (receipt.files[rel] === sha256(text)) return { state: "owned", text, card };
  // 사람 키만 더했는지: 사람 키를 뺀 렌더가 소유 기록과 같고, 본문(frontmatter 아래)이 도구 렌더와 같아야 한다
  // (키 위치는 어디에 더했든 상관없다 — 다시 쓸 때 도구 키 뒤로 정렬된다)
  const sameBody = card !== null && bodyText(text, splitFrontmatter(text)) === bodyText(renderCard(card), splitFrontmatter(renderCard(card)));
  if (card !== null && Object.keys(card.extra).length > 0 && sameBody && rerenderLossless(text, card) && pureSha(card) === receipt.files[rel]) {
    return { state: "owned-with-human-keys", text, card };
  }
  return { state: "edited", text, card };
}

type IndexOwnership =
  | { state: "absent" }
  | { state: "owned"; text: string; meta: Record<string, unknown> }
  | { state: "owned-with-bundle-meta"; text: string; meta: Record<string, unknown> }
  | { state: "edited"; text: string };

function frontmatterRerenderLossless(text: string, data: Record<string, unknown>): boolean {
  const located = locate(text);
  if (located.kind !== "found") return false;
  const canon = new Set(emitYaml(data).split("\n"));
  return located.raw.split("\n").every((line) => canon.has(line));
}

function indexOwnership(w: Wiki, receipt: Receipt, rel: string): IndexOwnership {
  if (!exists(w.root, rel)) return { state: "absent" };
  const text = readText(w.root, rel);
  const fm = splitFrontmatter(text);
  if (receipt.files[rel] === sha256(text)) {
    return { state: "owned", text, meta: fm.kind === "ok" ? fm.data : { okf_version: OKF_VERSION } };
  }
  if (fm.kind === "ok") {
    const keys = Object.keys(fm.data);
    if (keys.length > 0 && keys.every(isAllowedRootIndexKey) && frontmatterRerenderLossless(text, fm.data)) {
      const okfVer = typeof fm.data.okf_version === "string" ? fm.data.okf_version : OKF_VERSION;
      const pureText = `---\n${emitYaml({ okf_version: okfVer })}---\n${bodyText(text, fm)}`;
      if (sha256(pureText) === receipt.files[rel]) {
        return { state: "owned-with-bundle-meta", text, meta: fm.data };
      }
    }
  }
  return { state: "edited", text };
}

/** 위키 생성물이 마지막 기록 이후 사람이 고쳤는가(receipt sha ≠ 현재 sha). 없는 파일은 false. */
function userEdited(w: Wiki, receipt: Receipt, rel: string): boolean {
  if (!exists(w.root, rel)) return false;
  return receipt.files[rel] !== sha256(readRegular(w.root, rel));
}

// ───────────────────────── init ─────────────────────────

export function initWiki(root: string, contractFile: string, opts: { apply: boolean; now: string }) {
  return initWikiBytes(root, fs.readFileSync(contractFile), contractFile, opts);
}

/** 계약 바이트로 위키를 만든다. label은 JSON 오류 메시지에 붙일 출처(파일 경로 등). 계약 바이트는 그대로 contract.json이 된다. */
export function initWikiBytes(root: string, raw: Buffer, label: string, opts: { apply: boolean; now: string }) {
  const r = canonicalRoot(root);
  const contract = validateContract(parseJsonAt(raw.toString("utf8"), label));
  const present = WIKI_DIRS.filter((d) => exists(r, d));
  if (present.length > 0) throw new Error(`위키가 이미 존재한다(덮어쓰기 없음): ${present.join(", ")}`);
  const w: Wiki = { root: r, contract, wikiDir: contract.wiki_dir };
  const writes: Write[] = [
    { rel: inWiki(w, CONTRACT_FILE), data: raw },
    { rel: inWiki(w, GITIGNORE_FILE), data: gitignoreBytes(contract) },
    { rel: inWiki(w, INDEX_FILE), data: Buffer.from(renderIndex(w, [])) },
    { rel: inWiki(w, LOG_FILE), data: Buffer.from(appendLog(LOG_HEADER, opts.now, ["init: 위키 생성"])) },
    // 기본 용어집(자동 추출 켬) — receipt 소유, 사람이 고치면 remove가 보존한다
    { rel: inWiki(w, GLOSSARY_FILE), data: Buffer.from(DEFAULT_GLOSSARY) },
  ];
  if (opts.apply) commit(w, writes, { files: {} });
  return { applied: opts.apply, wiki_dir: w.wikiDir, writes: [...writes.map((x) => x.rel), inWiki(w, RECEIPT_FILE)] };
}

// ───────────────────────── 카드 생성 공통 ─────────────────────────

function buildFor(w: Wiki, src: string, now: string): Card {
  const s = readSource(w.root, src);
  const rule = ruleFor(w.contract, src);
  return buildCard({ path: src, sha256: s.sha, text: s.text }, splitFrontmatter(s.text), w.contract, authorityFor(w.contract, src), now, s.decodeError, rule);
}

/**
 * 기존 카드와 generated.at·사람 키(extra)를 제외하고 같으면 기존 바이트 유지(고정점 — 사람 키의 위치도 그대로).
 * 다르면 새로 렌더하며 기존 카드의 extra(사람이 더한 OKF 키)를 도구 키 뒤에 다시 쓴다.
 */
function reconcile(built: Card, prev: Card | null, prevText: string | null): { text: string; changed: boolean } {
  if (prev === null || prevText === null) return { text: renderCard(built), changed: true };
  const sameToolPart = renderCard({ ...built, extra: {}, generated: { ...built.generated, at: prev.generated.at } }) === renderCard({ ...prev, extra: {} });
  return sameToolPart ? { text: prevText, changed: false } : { text: renderCard({ ...built, extra: prev.extra }), changed: true };
}

function renderIndex(w: Wiki, cards: { src: string; card: Card }[], meta?: Record<string, unknown>): string {
  const byType = new Map<string, { src: string; card: Card }[]>();
  for (const c of cards) {
    const list = byType.get(c.card.type);
    if (list === undefined) byType.set(c.card.type, [c]);
    else list.push(c);
  }
  const sections = [...byType.keys()].sort().map((t) => {
    const items = byType.get(t)!.map(({ src, card }) => {
      const label = (card.title ?? card.resource).replace(/[\[\]\n]/g, " ");
      const href = path.posix.relative(w.wikiDir, cardRel(w, src));
      return `* [${label}](${href})${card.description === null ? "" : ` - ${card.description.replace(/\n/g, " ")}`}`;
    });
    return `# ${t}\n\n${items.join("\n")}\n`;
  });
  const fmData = meta !== undefined && Object.keys(meta).length > 0 ? meta : { okf_version: OKF_VERSION };
  const head = `---\n${emitYaml(fmData)}---\n\n`;
  return head + (sections.length === 0 ? `# ${w.contract.project_name}\n\n카드 없음\n` : sections.join("\n"));
}

/** OKF §9: 최신 날짜 그룹이 위. 같은 날짜면 그 그룹 끝에 덧붙인다. */
function appendLog(current: string, now: string, entries: string[]): string {
  const date = now.slice(0, ISO_DATE_LEN);
  const lines = current.replace(/\n+$/, "").split("\n");
  const bullets = entries.map((e) => `- ${e}`);
  const first = lines.findIndex((l) => /^##\s/.test(l));
  if (first !== -1 && lines[first].trim() === `## ${date}`) {
    let end = first + 1;
    while (end < lines.length && !/^##\s/.test(lines[end])) end++;
    while (end > first + 1 && lines[end - 1].trim() === "") end--;
    lines.splice(end, 0, ...bullets);
  } else {
    const at = first === -1 ? lines.length : first;
    const lead = at > 0 && lines[at - 1].trim() !== "" ? [""] : [];
    const trail = first === -1 ? [] : [""];
    lines.splice(at, 0, ...lead, `## ${date}`, ...bullets, ...trail);
  }
  return lines.join("\n") + "\n";
}

// ───────────────────────── sync ─────────────────────────

export type SyncOptions = { apply: boolean; now: string; acceptRemoved?: string[]; relocate?: [string, string][] };

export function syncWiki(root: string, opts: SyncOptions) {
  const w = open(root);
  const receipt = readReceipt(w);
  const sources = listSources(w.root, w.contract);
  const sourceSet = new Set(sources);
  const existing = new Set(listCards(w, w.contract.layout.cards_dir).sources);
  const accept = (opts.acceptRemoved ?? []).map(safeRelative);
  const relocate = (opts.relocate ?? []).map(([a, b]) => [safeRelative(a), safeRelative(b)] as [string, string]);

  const orphans = [...existing].filter((s) => !sourceSet.has(s));
  const resolved = new Set<string>();
  for (const old of [...accept, ...relocate.map(([o]) => o)]) {
    if (resolved.has(old)) throw new Error(`수용 지정 중복: ${old}`);
    if (!orphans.includes(old)) throw new Error(`수용 지정이 고아가 아님(원문 존재 또는 카드 없음): ${old}`);
    resolved.add(old);
  }
  for (const [, neu] of relocate) if (!sourceSet.has(neu)) throw new Error(`이동 목적지가 원문 범위에 없음: ${neu}`);
  const blocked = orphans.filter((o) => !resolved.has(o));

  const writes: Write[] = [];
  const created: string[] = [];
  const updated: string[] = [];
  const needsReview: string[] = [];
  const protectedFiles: string[] = [];
  const invalid: string[] = [];
  const reverify: string[] = [];
  const owners = new Map<string, string | null>();
  const indexCards: { src: string; card: Card }[] = [];
  for (const src of sources) {
    const built = buildFor(w, src, opts.now);
    if (built.needs_review) needsReview.push(src);
    const rel = cardRel(w, src);
    const own = cardOwnership(w, receipt, rel);
    if (own.state === "edited") {
      // 사람이 본문·카드 키를 고친 카드는 덮어쓰지 않는다(원문이 바뀌었어도) — 보고만 한다
      protectedFiles.push(rel);
      if (own.card === null) invalid.push(rel);
      indexCards.push({ src, card: own.card ?? built });
      continue;
    }
    const prev = own.state === "absent" ? null : own.card;
    const prevText = own.state === "absent" ? null : own.text;
    const { text, changed } = reconcile(built, prev, prevText);
    if (changed && prev !== null && Object.hasOwn(prev.extra, HUMAN_ATTESTATION_KEY)) {
      // 사람 확인(OKF §5.2 verified)은 확인한 내용에 묶인다 — 바뀐 원문에 옮기지 않고 재확인을 요청한다
      reverify.push(src);
      indexCards.push({ src, card: prev });
      continue;
    }
    const merged: Card = { ...built, extra: prev?.extra ?? {} };
    if (changed) {
      writes.push({ rel, data: Buffer.from(text) });
      // 사람 키가 실린 카드는 사람 키를 뺀 렌더 해시를 소유 기록으로 둔다(remove는 사람 키 카드를 보존)
      if (Object.keys(merged.extra).length > 0) owners.set(rel, pureSha(merged));
      (prevText === null ? created : updated).push(src);
    }
    indexCards.push({ src, card: merged });
  }

  const archived: string[] = [];
  const logEntries: string[] = [];
  const archive = (old: string, note: string): void => {
    const target = archiveRel(w, old);
    if (exists(w.root, target)) throw new Error(`보존 위치에 이미 파일이 있다(덮어쓰기 없음): ${target}`);
    writes.push({ rel: target, data: readRegular(w.root, cardRel(w, old)) }, { rel: cardRel(w, old), data: null });
    // 옮긴 바이트를 새로 소유하지 않는다: 원래 카드의 소유 기록을 그대로 넘겨 사람 수정분이 계속 보호되게
    owners.set(target, receipt.files[cardRel(w, old)] ?? null);
    archived.push(old);
    logEntries.push(`보존이동: ${note}`);
  };
  for (const old of accept) archive(old, `${old} (원문 삭제 수용)`);
  for (const [old, neu] of relocate) archive(old, `${old} → ${neu} (이동)`);

  const logRel = inWiki(w, LOG_FILE);
  if (created.length + updated.length + archived.length > 0) {
    logEntries.unshift(`sync: 생성 ${created.length} · 갱신 ${updated.length} · 보존이동 ${archived.length}`);
    if (userEdited(w, receipt, logRel)) protectedFiles.push(logRel);
    else writes.push({ rel: logRel, data: Buffer.from(appendLog(exists(w.root, logRel) ? readText(w.root, logRel) : LOG_HEADER, opts.now, logEntries)) });
  }
  // remove 뒤에는 .gitignore가 없을 수 있다 → 캐시가 git에 드러나지 않도록 다시 만든다
  const ignoreRel = inWiki(w, GITIGNORE_FILE);
  if (!exists(w.root, ignoreRel)) writes.push({ rel: ignoreRel, data: gitignoreBytes(w.contract) });
  const indexRel = inWiki(w, INDEX_FILE);
  const idxOwn = indexOwnership(w, receipt, indexRel);
  if (idxOwn.state === "edited") {
    if (renderIndex(w, indexCards) !== idxOwn.text) protectedFiles.push(indexRel);
  } else if (idxOwn.state === "owned-with-bundle-meta") {
    const nextIndex = renderIndex(w, indexCards, idxOwn.meta);
    if (nextIndex !== idxOwn.text) {
      writes.push({ rel: indexRel, data: Buffer.from(nextIndex) });
      const okfVer = typeof idxOwn.meta.okf_version === "string" ? idxOwn.meta.okf_version : OKF_VERSION;
      owners.set(indexRel, sha256(renderIndex(w, indexCards, { okf_version: okfVer })));
    }
  } else {
    const nextIndex = renderIndex(w, indexCards);
    if (idxOwn.state === "absent" || nextIndex !== idxOwn.text) {
      writes.push({ rel: indexRel, data: Buffer.from(nextIndex) });
    }
  }

  if (opts.apply) {
    if (blocked.length > 0) throw new Error(`원문 없는 고아 카드가 있어 적용 거부(--accept-removed 또는 --relocate로 명시 조정): ${blocked.join(", ")}`);
    if (writes.length > 0) commit(w, writes, receipt, owners);
  }
  return {
    applied: opts.apply, sources: sources.length, created, updated, archived,
    unchanged: sources.length - created.length - updated.length - reverify.length - protectedFiles.filter((p) => p.endsWith(CARD_SUFFIX)).length,
    protected: protectedFiles, invalid, reverify, orphans_blocked: blocked, needs_review: needsReview, writes: writes.map((x) => x.rel),
  };
}

// ───────────────────────── query·read·tree ─────────────────────────

type Loaded = {
  doc: IndexDoc;
  card: Card | null;
  invalid: boolean;
  docType: string;
  role: string;
  status: string | null;
  supersededBy: string | null;
  taskId: string | null;
  relatedRefs: string[];
  date: string | null;
  timestampMs: number | null;
};

/** 메타 색인용: 중첩 값에서 스칼라만 문자열로 펼친다(null 제외) */
function scalars(v: unknown): string[] {
  if (v === null || v === undefined) return [];
  if (Array.isArray(v)) return v.flatMap(scalars);
  if (typeof v === "object") return Object.values(v as Record<string, unknown>).flatMap(scalars);
  return [String(v)];
}

function metaString(key: string, ...bags: Record<string, unknown>[]): string | null {
  for (const bag of bags) {
    if (!Object.hasOwn(bag, key)) continue;
    const raw = bag[key];
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (trimmed !== "") return trimmed;
    }
  }
  return null;
}

function extractRelatedRefs(sourceMeta: Record<string, unknown>, sourceMetaUnknown: Record<string, unknown>): string[] {
  const out: string[] = [];
  for (const bag of [sourceMeta, sourceMetaUnknown]) {
    for (const [key, value] of Object.entries(bag)) {
      if (!key.toLowerCase().startsWith("related_")) continue;
      for (const s of scalars(value)) {
        const trimmed = s.trim();
        if (trimmed !== "") out.push(trimmed);
      }
    }
  }
  return out;
}

function normalizeFilterValues(values?: string[]): Set<string> {
  const out = new Set<string>();
  if (values === undefined) return out;
  for (const entry of values) {
    for (const part of entry.split(",")) {
      const norm = part.trim().toLowerCase();
      if (norm !== "") out.add(norm);
    }
  }
  return out;
}

function loadDocs(w: Wiki): Loaded[] {
  return listSources(w.root, w.contract).map((src) => {
    const s = readSource(w.root, src);
    const rel = cardRel(w, src);
    const parsed = exists(w.root, rel) ? tryParseCard(readText(w.root, rel), rel) : null;
    const card = parsed !== null && "card" in parsed ? parsed.card : null;
    const authority = authorityFor(w.contract, src);
    const inferred = inferFromPath(src, w.contract.filename_pattern);
    const date = inferred.matches ? inferred.yymmddhh : null;
    let sourceMeta: Record<string, unknown>;
    let sourceMetaUnknown: Record<string, unknown>;
    let docType: string;
    let role: string;
    let bodyStartLine: number;
    if (card !== null) {
      sourceMeta = card.source_meta;
      sourceMetaUnknown = card.source_meta_unknown;
      docType = card.type.toLowerCase();
      role = card.authority.role.toLowerCase();
      // 카드가 있으면 질의에는 본문 시작 줄만 필요 — YAML 파싱 없이 구분선 위치만 찾는다
      bodyStartLine = locate(s.text).bodyStartLine;
    } else {
      // 카드가 없어도(sync 전) 필터·시간·링크 메타가 동작하도록 원문 frontmatter에서 폴백 추출
      const fm = splitFrontmatter(s.text);
      const mapped = mapFrontmatter(fm.kind === "ok" ? fm.data : {}, w.contract.frontmatter_aliases);
      sourceMeta = mapped.source_meta;
      sourceMetaUnknown = mapped.source_meta_unknown;
      docType = (mapped.docType ?? authority.document_type).toLowerCase();
      role = authority.role.toLowerCase();
      bodyStartLine = fm.bodyStartLine;
    }
    // 카드 메타: type·tags·관례 키(source_meta)·미매핑 원문 키(source_meta_unknown) 값 — frontmatter에만 있는 식별자도 검색되게
    const meta = card === null ? [] : [card.type, ...card.tags, ...scalars(card.source_meta), ...scalars(card.source_meta_unknown)];
    const title = card?.title ?? (inferred.matches ? inferred.koTitle : path.posix.basename(src));
    const statusBags = card !== null ? [card.extra, sourceMeta, sourceMetaUnknown] : [sourceMeta, sourceMetaUnknown];
    const rawStatus = metaString("status", ...statusBags);
    return {
      card,
      invalid: parsed !== null && "error" in parsed,
      docType,
      role,
      status: rawStatus === null ? null : rawStatus.toLowerCase(),
      supersededBy: metaString("superseded_by", ...statusBags),
      taskId: metaString("task_id", sourceMeta, sourceMetaUnknown),
      relatedRefs: extractRelatedRefs(sourceMeta, sourceMetaUnknown),
      date,
      timestampMs: extractDocTimestamp(sourceMeta, sourceMetaUnknown, date),
      doc: {
        path: src, sha256: s.sha, title, metaText: meta.join(" "),
        lines: splitLines(s.text), bodyStartLine,
        authorityRank: authority.authority_rank,
      },
    };
  });
}

export type QueryOptions = {
  withText?: boolean;
  types?: string[];
  roles?: string[];
  statuses?: string[];
  includeDeprecated?: boolean;
  since?: string;
  until?: string;
  now?: string;
};

/**
 * glossary.json이 있으면 묶음(수동 + auto_extract 시 말뭉치 괄호 병기 중 모호하지 않고 일반어가 아닌 쌍)을 돌려준다.
 * 없으면 null(확장 안 함).
 */
function glossaryBundles(w: Wiki, docs: IndexDoc[]): string[][] | null {
  const rel = inWiki(w, GLOSSARY_FILE);
  if (!exists(w.root, rel)) return null;
  const g = parseGlossary(readText(w.root, rel));
  if (!g.auto_extract) return g.manual;
  const pairs = filterUnambiguous(docs.flatMap((d) => extractPairs(d.lines, d.bodyStartLine)));
  const texts = docs.map((d) => normalize(d.lines.join("\n")));
  const df = (term: string): number => {
    const t = normalize(term);
    return texts.filter((x) => x.includes(t)).length;
  };
  return [...g.manual, ...filterCommon(pairs, df, docs.length)];
}

export function queryWiki(root: string, termGroups: string[], limit?: number, opts: QueryOptions = {}) {
  if (limit !== undefined && !(Number.isInteger(limit) && limit > 0)) throw new Error(`limit는 양의 정수: ${limit}`);
  const tokens = queryTokens(termGroups);
  if (tokens.length === 0) throw new Error(`질의어가 색인 가능한 토큰을 만들지 못함(1글자 영숫자·기호만): ${JSON.stringify(termGroups)}`);
  const sinceMs = opts.since === undefined ? null : parseDateBound(opts.since, "start");
  const untilMs = opts.until === undefined ? null : parseDateBound(opts.until, "end");
  if (sinceMs !== null && untilMs !== null && sinceMs > untilMs) {
    throw new Error(`--since가 --until보다 늦다: ${opts.since} > ${opts.until}`);
  }
  const nowMs = opts.now === undefined ? Date.now() : parseDateBound(opts.now, "start");
  const typeSet = normalizeFilterValues(opts.types);
  const roleSet = normalizeFilterValues(opts.roles);
  const statusSet = normalizeFilterValues(opts.statuses);
  const allowDeprecated = opts.includeDeprecated === true || statusSet.has("deprecated");

  const w = open(root);
  const started = performance.now();
  const loaded = loadDocs(w);
  const docs = loaded.map((l) => l.doc);
  const bundles = glossaryBundles(w, docs);
  const expansion = bundles === null ? null : expandTerms(termGroups, bundles);
  const searchTokens = expansion === null ? tokens : queryTokens(expansion.groups);
  const cacheFile = cacheRel(w, INDEX_CACHE_FILE);
  const cached = exists(w.root, cacheFile) ? readText(w.root, cacheFile) : null;
  const { index, json, rebuilt, cacheReset } = loadOrRebuild(cached, docs);
  if (json !== cached) {
    // 파생 캐시 — 카드가 아니므로 --apply 대상이 아니다
    const tx = new Transaction(w.root, [inWiki(w, w.contract.layout.cache_dir)]);
    tx.apply(tx.plan([{ rel: cacheFile, data: Buffer.from(json) }]));
  }
  const cfg = w.contract.search;
  const loadedByPath = new Map(loaded.map((l) => [l.doc.path, l]));
  const weights = termWeights(index, searchTokens);

  const nonDeprecatedFiltered = new Set<string>();
  const allowedPaths = new Set<string>();
  for (const l of loaded) {
    if (typeSet.size > 0 && !typeSet.has(l.docType)) continue;
    if (roleSet.size > 0 && !roleSet.has(l.role)) continue;
    if (statusSet.size > 0 && (l.status === null || !statusSet.has(l.status))) continue;
    if (sinceMs !== null || untilMs !== null) {
      if (l.timestampMs === null) continue;
      if (sinceMs !== null && l.timestampMs < sinceMs) continue;
      if (untilMs !== null && l.timestampMs > untilMs) continue;
    }
    nonDeprecatedFiltered.add(l.doc.path);
    if (!allowDeprecated && l.status === "deprecated") continue;
    allowedPaths.add(l.doc.path);
  }

  const rawBm25 = scoreQuery(index, weights, cfg);
  const deprecatedExcluded: DeprecatedNotice[] = [];
  for (const hit of rawBm25) {
    if (nonDeprecatedFiltered.has(hit.path) && !allowedPaths.has(hit.path)) {
      const entry = loadedByPath.get(hit.path)!;
      deprecatedExcluded.push({ path: hit.path, superseded_by: entry.supersededBy });
    }
  }
  const bm25Filtered = rawBm25.filter((hit) => allowedPaths.has(hit.path));

  // 링크 그래프(RRF 1-hop 확장 및 related 칸 공용)
  const links = buildLinkIndex(loaded.map((l) => ({
    path: l.doc.path,
    date: l.date,
    title: l.doc.title,
    lines: l.doc.lines,
    taskId: l.taskId,
    relatedRefs: l.relatedRefs,
  })));

  const resultLimit = limit ?? cfg.result_limit;
  let ranked: { path: string; score: number }[];
  if (cfg.rrf_enabled !== false) {
    const rrfK = cfg.rrf_k ?? DEFAULT_RRF_K;
    const rrfWeights = cfg.rrf_weights ?? DEFAULT_RRF_WEIGHTS;
    const armCap = cfg.rrf_arm_cap ?? DEFAULT_RRF_ARM_CAP;
    const seedK = cfg.graph_seed_k ?? DEFAULT_GRAPH_SEED_K;
    const halfLifeDays = cfg.temporal_half_life_days ?? DEFAULT_TEMPORAL_HALF_LIFE_DAYS;
    const bm25Arm = capPerSource(bm25Filtered, armCap);
    const graphArm = graphExpandArm(links, bm25Filtered, allowedPaths, searchTokens, seedK, armCap);
    const candidatePool = new Set<string>([...bm25Arm.map((x) => x.path), ...graphArm.map((x) => x.path)]);
    const refMs = sinceMs !== null && untilMs !== null ? (sinceMs + untilMs) / 2 : untilMs !== null ? untilMs : nowMs;
    const timestamps = new Map(loaded.map((l) => [l.doc.path, l.timestampMs]));
    const tempArm = temporalArm(candidatePool, timestamps, refMs, halfLifeDays, armCap);
    ranked = reciprocalRankFusion([
      { name: "bm25", weight: rrfWeights.bm25, results: bm25Arm },
      { name: "graph", weight: rrfWeights.graph, results: graphArm },
      { name: "temporal", weight: rrfWeights.temporal, results: tempArm },
    ], rrfK).slice(0, resultLimit);
  } else {
    ranked = bm25Filtered.slice(0, resultLimit);
  }

  // 질의 그룹별 토큰(P4b 커버리지 판정) — 확장된 그룹 포함, 색인에 있는 토큰만
  const groupTokens = (expansion === null ? termGroups : expansion.groups).map((g) => queryTokens([g]).filter((t) => weights.has(t)));
  const results: QueryResult[] = ranked.map(({ path: p, score }) => {
    const entry = loadedByPath.get(p)!;
    const doc = entry.doc;
    const tree = headingTree(doc.lines, doc.bodyStartLine);
    const spans = findSpans(doc, tree, weights, cfg, groupTokens);
    // 더 읽을 곳(P1a): 구간이 덮지 못한 일치 줄 — 에이전트가 '모른다' 전에 read할 범위를 고르게 한다
    const inSpan = (n: number): boolean => spans.some((sp) => sp.start <= n && n <= sp.end);
    return {
      path: p, score, authority_rank: doc.authorityRank, title: doc.title, lines_total: doc.lines.length,
      // ref 형식(path:N-N)으로 낸다 — 줄 번호만 주면 에이전트가 끝 줄 없는 `path:N`으로 인용한다(2차 봉인 평가 형식 오류의 출처)
      match_lines: matchingLines(doc, weights).filter((n) => !inSpan(n)).slice(0, cfg.match_lines_max).map((n) => `${p}:${n}-${n}`),
      spans: opts.withText ? spans.map((sp) => ({ ...sp, text: readSpan(doc.lines, sp.start, sp.end) })) : spans,
      ...(entry.status === "deprecated"
        ? { status: entry.status, ...(entry.supersededBy === null ? {} : { superseded_by: entry.supersededBy }) }
        : {}),
    };
  });
  // 관련·이후 문서(P2): 순위와 별도 칸. 결과 구간 원문의 식별자·명시 참조·사이클 ID로 결정론 계산
  const excludedRelated = allowDeprecated
    ? undefined
    : new Set(loaded.filter((l) => l.status === "deprecated").map((l) => l.doc.path));
  const related = relatedFor(links, results.map((r) => ({
    path: r.path, spanLines: r.spans.flatMap((sp) => loadedByPath.get(r.path)!.doc.lines.slice(sp.start - 1, sp.end)),
  })), cfg.related_max, searchTokens, excludedRelated);
  return {
    terms: termGroups,
    // glossary.json이 있을 때만 키를 낸다(없는 프로젝트의 출력은 이전과 같다)
    ...(expansion === null ? {} : { expanded_terms: expansion.added }),
    query_tokens: searchTokens, unmatched_tokens: searchTokens.filter((t) => !weights.has(t)),
    results, related,
    ...(deprecatedExcluded.length === 0 ? {} : { deprecated_excluded: deprecatedExcluded }),
    stale: loaded.filter((l) => l.card !== null && l.card.source_sha256 !== l.doc.sha256).map((l) => l.doc.path),
    missing_cards: loaded.filter((l) => l.card === null && !l.invalid).map((l) => l.doc.path),
    invalid_cards: loaded.filter((l) => l.invalid).map((l) => l.doc.path),
    corpus: docs.length, index_rebuilt: rebuilt.length, index_cache_reset: cacheReset,
    elapsed_ms: Math.round(performance.now() - started),
  };
}

function sourceLines(w: Wiki, rel: string): { lines: string[]; bodyStartLine: number } {
  const src = safeRelative(rel);
  if (!listSources(w.root, w.contract).includes(src)) throw new Error(`원문 범위 밖 경로: ${rel}`);
  const text = readSource(w.root, src).text;
  return { lines: splitLines(text), bodyStartLine: locate(text).bodyStartLine };
}

export function readRef(root: string, ref: string) {
  const w = open(root);
  const { path: p, start, end } = parseRef(ref);
  return { ref, text: readSpan(sourceLines(w, p).lines, start, end) };
}

export function treeOf(root: string, rel: string): HeadingNode[] {
  const w = open(root);
  const { lines, bodyStartLine } = sourceLines(w, rel);
  return headingTree(lines, bodyStartLine);
}

// ───────────────────────── check·status ─────────────────────────

function inspectGuideFile(root: string, rel: string): { exists: true } | { exists: false; reason: string } {
  const parts = safeRelative(rel).split("/");
  let cursor = root;
  for (const [i, part] of parts.entries()) {
    cursor = path.join(cursor, part);
    const st = fs.lstatSync(cursor, { throwIfNoEntry: false });
    if (st === undefined) return { exists: false, reason: "파일 없음" };
    if (st.isSymbolicLink()) return { exists: false, reason: "심볼릭링크 거부" };
    if (i < parts.length - 1) {
      if (!st.isDirectory()) return { exists: false, reason: "상위 경로가 디렉터리가 아님" };
    } else if (!st.isFile()) {
      return { exists: false, reason: "일반 파일이 아님" };
    }
  }
  const real = fs.realpathSync(cursor);
  if (real !== root && !real.startsWith(root + path.sep)) return { exists: false, reason: "루트 밖 경로" };
  return { exists: true };
}

export function checkWiki(root: string, opts?: { now?: string }) {
  const w = open(root);
  const now = opts?.now ?? new Date().toISOString();
  const issues: CheckIssue[] = [];
  for (const rule of w.contract.authority_rules) {
    if (rule.guide === undefined) continue;
    const g = inspectGuideFile(w.root, rule.guide);
    if (!g.exists) {
      issues.push({ code: "structure.guide_missing", path: rule.guide, detail: `${rule.document_type} 작성 가이드 확인 불가: ${g.reason}` });
    }
  }
  const skip = new Set([w.contract.layout.cache_dir]);
  for (const rel of listFiles(w.root, w.wikiDir, skip).filter((f) => f.endsWith(MD_SUFFIX))) {
    for (const i of checkConcept(readText(w.root, inWiki(w, rel)), rel)) issues.push({ ...i, path: inWiki(w, rel) });
  }
  const sources = listSources(w.root, w.contract);
  const { sources: cardSources, unrecognized } = listCards(w, w.contract.layout.cards_dir);
  for (const u of unrecognized) issues.push({ code: "card.unrecognized", path: u, detail: `카드 이름 규칙(*${CARD_SUFFIX}) 밖 파일` });
  const cards = new Set(cardSources);
  let needsReview = 0;
  for (const src of sources) {
    let srcDoc: ReturnType<typeof readSource> | null = null;
    const getSource = () => (srcDoc ??= readSource(w.root, src));
    const rule = ruleFor(w.contract, src);
    const hasStructureRule = rule !== null && ((rule.required_frontmatter?.length ?? 0) > 0 || (rule.required_headings?.length ?? 0) > 0);
    if (hasStructureRule) {
      const s = getSource();
      const fm = splitFrontmatter(s.text);
      const mapped = mapFrontmatter(fm.kind === "ok" ? fm.data : {}, w.contract.frontmatter_aliases);
      const st = checkStructure(s.text, fm, mapped, rule);
      if (st.missingFrontmatter.length > 0) {
        issues.push({ code: "structure.missing_frontmatter", path: src, detail: `필수 frontmatter 누락: ${st.missingFrontmatter.join(", ")}` });
      }
      if (st.missingHeadings.length > 0) {
        issues.push({ code: "structure.missing_headings", path: src, detail: `필수 헤딩 누락: ${st.missingHeadings.join(", ")}` });
      }
    }
    if (!cards.has(src)) { issues.push({ code: "card.missing", path: src, detail: "원문은 있으나 카드 없음" }); continue; }
    const rel = cardRel(w, src);
    const cardText = readText(w.root, rel);
    const parsed = tryParseCard(cardText, rel);
    if ("error" in parsed) { issues.push({ code: "card.invalid", path: src, detail: parsed.error }); continue; }
    if (parsed.card.needs_review) needsReview++;
    if (parsed.card.source_sha256 !== getSource().sha) issues.push({ code: "card.stale", path: src, detail: "원문 해시가 카드와 다름" });
    const cardFm = splitFrontmatter(cardText);
    if (cardFm.kind === "ok") {
      const fresh = freshnessOf(cardFm.data, now);
      if (fresh.stale && fresh.reason === "expired") {
        issues.push({ code: "okf.stale_after_expired", path: rel, detail: `stale_after 만료: ${fresh.stale_after} <= ${now}` });
      }
    }
  }
  const srcSet = new Set(sources);
  for (const c of cards) if (!srcSet.has(c)) issues.push({ code: "card.orphan", path: c, detail: "카드는 있으나 원문 없음" });
  const archived = listCards(w, w.contract.layout.archive_dir).sources.length;
  return { ok: issues.length === 0, issues, counts: { sources: sources.length, cards: cards.size, archived, needs_review: needsReview } };
}

export function guideWiki(root: string, docType?: string) {
  const w = open(root);
  const rules = w.contract.authority_rules.map((r) => ({
    document_type: r.document_type,
    role: r.role,
    pattern: r.pattern,
    authority_rank: r.authority_rank,
    guide: r.guide ?? null,
    guide_exists: r.guide === undefined ? null : inspectGuideFile(w.root, r.guide).exists,
    required_frontmatter: r.required_frontmatter ?? [],
    required_headings: r.required_headings ?? [],
  }));
  if (docType === undefined || docType === "") {
    return {
      project_name: w.contract.project_name,
      wiki_dir: w.wikiDir,
      filename_pattern: w.contract.filename_pattern,
      frontmatter_aliases: w.contract.frontmatter_aliases,
      rules,
      fallback: w.contract.fallback,
    };
  }
  const matched = rules.filter((r) => r.document_type === docType);
  if (matched.length === 0) {
    const available = [...new Set(rules.map((r) => r.document_type))];
    throw new Error(`알 수 없는 문서유형: ${docType} (사용 가능: ${available.join(", ")})`);
  }
  return {
    project_name: w.contract.project_name,
    wiki_dir: w.wikiDir,
    document_type: docType,
    filename_pattern: w.contract.filename_pattern,
    frontmatter_aliases: w.contract.frontmatter_aliases,
    rules: matched,
  };
}

export function statusWiki(root: string) {
  const w = open(root);
  return {
    wiki_dir: w.wikiDir, project_name: w.contract.project_name,
    sources: listSources(w.root, w.contract).length,
    cards: listCards(w, w.contract.layout.cards_dir).sources.length,
    archived: listCards(w, w.contract.layout.archive_dir).sources.length,
    index_cache: exists(w.root, cacheRel(w, INDEX_CACHE_FILE)),
  };
}

// ───────────────────────── remove ─────────────────────────

export function removeWiki(root: string, opts: { apply: boolean }) {
  const w = open(root);
  const receipt = readReceipt(w);
  const deletes: string[] = [];
  const preserved: string[] = [];
  // 남는 receipt에 계속 둘 소유 기록: 사람 키만 더한 카드는 remove 뒤에도 원문 변경 시 갱신되게 순수 렌더 해시를 유지
  const remaining: Record<string, string> = {};
  const keep = inWiki(w, CONTRACT_FILE);
  for (const [rel, sha] of Object.entries(receipt.files).sort()) {
    if (rel === keep || !exists(w.root, rel)) continue;
    if (sha256(readRegular(w.root, rel)) === sha) { deletes.push(rel); continue; }
    preserved.push(rel);
    if (rel.endsWith(CARD_SUFFIX) && cardOwnership(w, receipt, rel).state === "owned-with-human-keys") remaining[rel] = sha;
    if (rel === inWiki(w, INDEX_FILE) && indexOwnership(w, receipt, rel).state === "owned-with-bundle-meta") remaining[rel] = sha;
  }
  const cacheFile = cacheRel(w, INDEX_CACHE_FILE);
  if (exists(w.root, cacheFile)) deletes.push(cacheFile);
  if (opts.apply) {
    // 남는 receipt = 사람 키 카드의 소유 기록만. 이후 sync --apply가 위키를 다시 채우며, 그 밖의 남은 파일(사람 수정분)은 보호한다.
    const tx = new Transaction(w.root, [w.wikiDir]);
    tx.apply(tx.plan([...deletes.map((rel) => ({ rel, data: null })), { rel: inWiki(w, RECEIPT_FILE), data: receiptBytes(remaining) }]));
    pruneEmptyAncestors(w, deletes);
  }
  return { applied: opts.apply, deletes, preserved, kept: [keep, inWiki(w, RECEIPT_FILE)] };
}

/** 지운 파일의 상위 디렉터리 중 비게 된 것만 wiki_dir 경계 안에서 제거 */
function pruneEmptyAncestors(w: Wiki, deleted: string[]): void {
  const dirs = new Set<string>();
  for (const rel of deleted) {
    for (let d = path.posix.dirname(rel); d !== w.wikiDir && isBelow(d, w.wikiDir); d = path.posix.dirname(d)) dirs.add(d);
  }
  // 깊은 디렉터리부터
  for (const d of [...dirs].sort((a, b) => b.split("/").length - a.split("/").length)) {
    const abs = path.join(w.root, d);
    if (fs.existsSync(abs) && fs.readdirSync(abs).length === 0) fs.rmdirSync(abs);
  }
}
