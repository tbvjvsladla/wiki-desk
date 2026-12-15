// init --answers: 추천안 응답 파일 → 초기화 계획(JSON) → --apply 시 생성.
// 질문·선택지·상수·템플릿은 assets/init/에 있고 이 파일은 그 데이터를 해석만 한다(문구를 코드에 두지 않는다).
// 충돌이 하나라도 풀리지 않았거나 abort·적용 보류(⑨=3·4)이면 아무것도 쓰지 않는다. 커밋은 하지 않는다.
// 적용은 git init을 첫 쓰기로 하고(실패하면 다른 쓰기 없이 이번에 생긴 .git만 지운다), 그 뒤 쓰기가 시스템 오류로 실패하면 이번 적용에서 쓴 것을 되돌린다.
import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import { Transaction, canonicalRoot, isSafeRelative, isBelow, readRegular, resolveInside } from "./fs-safety.ts";
import type { Write } from "./fs-safety.ts";
import { REQUIRED, WIKI_DIRS, CONTRACT_FILE, validateContract } from "./contract.ts";
import { FILENAME_GROUPS } from "./mapping.ts";
import { initWikiBytes } from "./commands.ts";
import { schemaErrors } from "./schema-check.ts";

/** 실행 중인 스킬 폴더(자산을 읽고, 정본이 없으면 이 폴더를 복사한다) */
const SKILL_DIR = path.resolve(import.meta.dirname, "..");
const ASSETS_DIR = "assets/init";
/** 런타임마다 다른 유일한 생성 바이트: 생성 문서에 들어가는 CLI 실행 명령 */
const cliCommand = (skillDir: string): string => `node ${skillDir}/src/cli.ts`;
/** 정본 복사에서 빼는 이름(PACKAGE_MANIFEST의 inventory_excludes와 같은 기준) */
const COPY_EXCLUDES: ReadonlySet<string> = new Set([".git", "node_modules", ".cache"]);
/** 심볼릭링크를 만들 수 없는 환경의 오류 코드 → 같은 버전 사본으로 대신한다 */
const SYMLINK_FALLBACK_CODES: ReadonlySet<string> = new Set(["EPERM", "EACCES", "ENOTSUP", "ENOSYS", "EINVAL", "EXDEV"]);
const MERGEABLE: ReadonlySet<string> = new Set([".gitignore", "AGENTS.md", "CLAUDE.md"]);
const GITIGNORE = ".gitignore";
const AGENTS = "AGENTS.md";
const CLAUDE = "CLAUDE.md";
const CLAUDE_REF = "@AGENTS.md";
const PACKAGE_JSON = "package.json";
/** AGENTS.md 혼합에서 블록을 판정할 수 없을 때 충돌 사유에 붙이는 말 */
const MARKER_MISMATCH = "표식 짝 불일치: 시작·끝 표식이 제 줄에 정확히 한 쌍이 아니어서 혼합할 수 없다";
/** 상위 동명 스킬을 찾는 하네스 스킬 폴더(조상 디렉터리 기준) */
const PARENT_SKILL_PATHS = [".agents/skills/wiki-desk", ".claude/skills/wiki-desk"];
const GIT_DIR = ".git";
const GIT_HEAD = "HEAD";
/** git(`validate_headref`)이 대상과 관계없이 저장소로 보는 심볼릭 링크 `HEAD`의 내용 접두사 */
const GIT_HEAD_REF_PREFIX = "refs/";
/** 교체할 자리를 적용이 끝날 때까지 옮겨 두는 임시 이름 접두사(같은 폴더) */
const ASIDE_PREFIX = ".wiki-desk-aside-";
/** 임시 이름 충돌 방지용 난수 바이트 수 */
const ASIDE_RANDOM_BYTES = 8;
/** 권한 비트(덮어쓴 파일을 되돌릴 때 원래 mode) */
const PERMISSION_BITS = 0o777;
const GIT_UNAVAILABLE = "git을 실행할 수 없다(git init 불가) — git을 설치하거나 프로젝트 루트에서 git init을 직접 실행한 뒤 같은 응답으로 다시 계획한다";
const GIT_LINK = ".git이 git 저장소가 아닌 곳을 가리키는 심볼릭 링크다(링크 대상에 git init하지 않는다) — 링크를 고치거나 지운 뒤 같은 응답으로 다시 계획한다";
const GIT_HEAD_UNREADABLE = ".git/HEAD를 따라갈 수 없다(순환 링크·권한 등, 기존 .git에 git init하지 않는다) — .git을 고치거나 지운 뒤 같은 응답으로 다시 계획한다";
const GIT_REMOVED = "git init이 만든 .git을 지웠다(이번 실행 전에는 없었다)";
const GIT_KEPT = "이번 실행 전부터 있던 .git은 그대로 두었다 — git init이 그 안의 일부를 바꿨을 수 있으니 확인한 뒤 다시 계획한다";
const gitLeftover = (reason: string): string => `git init이 만든 .git을 지우지 못했다(${reason}) — 확인 후 지우고 다시 계획한다`;
const gitInitFailed = (status: number | null, stderr: string): string =>
  `git init 실패(exit ${status}): ${stderr} — 다른 쓰기는 하지 않았다. 프로젝트 루트에서 git init을 직접 실행하거나(sandbox 하네스면 권한 상승 승인) 같은 응답으로 다시 계획·적용한다`;
const RETRY_AFTER_FIX = "그 경로에 쓸 수 있게 한 뒤(sandbox 하네스면 권한 상승 승인이나 사용자의 직접 실행) 같은 응답으로 다시 계획·적용한다";
const applyFailed = (label: string, code: string, exact: boolean): string => exact
  ? `적용 실패(${label}: ${code}) — 이번 적용에서 쓴 것을 모두 되돌렸다. ${RETRY_AFTER_FIX}`
  : `적용 실패(${label}: ${code}) — 이번 적용에서 쓴 것을 되돌렸지만, 이번 실행 전부터 있던 .git 안의 기존 항목(config·hooks 등)을 git init이 바꾼 것은 되돌리지 않았다. ${RETRY_AFTER_FIX}`;
const asideLeft = (entry: string): string => `적용은 끝났지만 옮겨 둔 옛 자리를 지우지 못했다: ${entry} — 확인 후 직접 지운다`;
const QUESTION_IDS = ["root", "skill_layout", "docs_root", "doc_folders", "filename_rule", "git_policy",
  "wiki_ingest", "charter", "apply", "initial_commit"] as const;

type QuestionId = (typeof QUESTION_IDS)[number];
type Resolution = "overwrite" | "merge" | "keep" | "abort";
type Action = "create" | "overwrite" | "merge" | "unchanged" | "keep" | "conflict" | "abort";
type IngestRule = { folder: string; ingest: boolean; authority_rank?: number; document_type?: string; role?: string };
type Answer = {
  choice: 1 | 2 | 3 | 4; note?: string; hosts?: string[]; path?: string; folders?: string[]; pattern?: string;
  lines?: string[]; rules?: IngestRule[]; files?: string[]; exclude?: string[];
};
type Answers = { schema_version: 1; project_name?: string; answers: Record<QuestionId, Answer>; conflicts?: Record<string, Resolution> };
type Authority = { folder: string; document_type: string; authority_rank: number; role: string };
type Questions = {
  constants: {
    skill_dir: string; host_links: Record<string, string>; docs_root: string; wiki_dir: string; example_file: string;
    workflow_folders: string[]; exchange_folders: string[]; folders: Record<string, string[]>; authority: Authority[];
    filename_rules: Record<string, { pattern?: string; summary: string }>;
    ingest_summaries: Record<string, string> & { item: string; separator: string };
    templates: {
      example_md: string; custom_example_md: string; exchange_section: string; charter: Record<string, string>;
      agents_merge_block: string; contract_base: string; gitignore: Record<string, string>;
    };
    markers: { block_start: string; block_end: string; gitignore_start: string; gitignore_end: string };
  };
};

export type CreateItem = { path: string; kind: "file" | "dir" | "skill"; action: Action; question: QuestionId };
export type LinkItem = { path: string; target: string; action: Action; mode: "symlink" | "copy" | null; question: QuestionId };
export type Conflict = { path: string; reason: string; allowed: Resolution[]; resolution: Resolution | null };
export type InitPlan = {
  applied: boolean;
  root: string;
  answers: string;
  create: CreateItem[];
  link: LinkItem[];
  conflicts: Conflict[];
  parent_skills: string[];
  git_init: boolean;
  contract: null | { path: string; action: Action; source_roots: string[]; authority_rules: Record<string, unknown>[] };
  deferred: { question: QuestionId; choice: number; note?: string }[];
  warnings: string[];
  initial_commit: { choice: number; note?: string; performed_by: "agent" };
  writes: number;
  blocked: null | "abort" | "source-roots" | "conflicts" | "git-init" | "apply-choice" | "apply-failed";
};
export type InitOptions = {
  apply: boolean;
  now: string;
  /** 테스트 주입용: 심볼릭링크 생성(기본 fs.symlinkSync 디렉터리 링크) */
  symlink?: (target: string, linkPath: string) => void;
};

/** 계획 안의 파일 항목: 쓸 바이트를 함께 든다(출력에는 싣지 않는다) */
type FileEntry = { item: CreateItem; data: Buffer | null };
/** 혼합 함수: 기존 내용 → 혼합 결과. null이면 이 파일은 혼합할 수 없다. */
type Merge = (existing: string) => string | null;
type Desired =
  | { kind: "file"; path: string; question: QuestionId; data: Buffer; merge: Merge | null; reason?: string }
  | { kind: "dir"; path: string; question: QuestionId }
  | { kind: "skill"; path: string; question: QuestionId }
  | { kind: "link"; path: string; question: QuestionId };

// ───────────────────────── 자산 ─────────────────────────

const assetPath = (rel: string): string => path.join(SKILL_DIR, ASSETS_DIR, rel);
const readAsset = (rel: string): string => fs.readFileSync(assetPath(rel), "utf8");
const readJson = (file: string, label: string): unknown => {
  const text = fs.readFileSync(file, "utf8");
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new Error(`JSON 형식 오류(${label}): ${(err as Error).message}`, { cause: err });
  }
};

/** `{{name}}` 자리를 한 번에 치환한다. 값이 없는 자리는 오류(누락 자리를 남기지 않는다). 넣은 값은 다시 해석하지 않는다. */
export function render(template: string, values: Record<string, string>, label: string): string {
  return template.replace(/\{\{([a-z_]+)\}\}/g, (_, name: string) => {
    if (!Object.hasOwn(values, name)) throw new Error(`템플릿 ${label}: 값이 없는 치환 자리 {{${name}}}`);
    return values[name]!;
  });
}

// ───────────────────────── 응답 검증 ─────────────────────────

function loadAnswers(file: string): Answers {
  const raw = readJson(file, file);
  const schema = readJson(assetPath("answers.schema.json"), "answers.schema.json") as Record<string, unknown>;
  const errors = schemaErrors(raw, schema);
  if (errors.length > 0) throw new Error(`응답 파일 검증 실패(${file}):\n- ${errors.join("\n- ")}`);
  return raw as Answers;
}

/** 스키마가 못 보는 질문 사이 조건. 위반 목록(빈 목록 = 통과). */
function semanticErrors(a: Answers, q: Questions, root: string): string[] {
  const c = q.constants;
  const ans = a.answers;
  const errors: string[] = [];
  if (ans.docs_root.choice === 3) {
    for (const id of ["doc_folders", "filename_rule", "wiki_ingest"] as const) {
      if (ans[id].choice !== 3) errors.push(`answers.${id}: docs_root가 3(나중에)이면 3이어야 한다`);
    }
  }
  const docsPath = ans.docs_root.path;
  if ((ans.docs_root.choice === 2 || ans.docs_root.choice === 4) && !isSafeRelative(docsPath)) {
    errors.push(`answers.docs_root.path: 안전한 상대경로가 아니다: ${JSON.stringify(docsPath)}`);
  } else if (ans.docs_root.choice === 2) {
    const st = fs.lstatSync(resolveInside(root, docsPath!), { throwIfNoEntry: false });
    if (st === undefined || !st.isDirectory()) errors.push(`answers.docs_root.path: 기존 문서 폴더가 없다: ${docsPath}`);
  }
  if (ans.filename_rule.choice === 4) {
    const pattern = ans.filename_rule.pattern!;
    try {
      RegExp(pattern);
      const groups = new Set([...pattern.matchAll(/\(\?<([A-Za-z_][A-Za-z0-9_]*)>/g)].map((m) => m[1]));
      const missing = FILENAME_GROUPS.filter((g) => !groups.has(g));
      if (missing.length > 0) errors.push(`answers.filename_rule.pattern: named group 필요: ${missing.join(", ")}`);
    } catch (err) {
      errors.push(`answers.filename_rule.pattern: 정규식 오류 — ${(err as Error).message}`);
    }
  }
  const recommended = new Set(c.folders["1"]);
  const ruleFolders = new Set((ans.wiki_ingest.rules ?? []).map((r) => r.folder));
  if (ans.wiki_ingest.choice === 1 || ans.wiki_ingest.choice === 4) {
    for (const f of ans.doc_folders.choice === 4 ? ans.doc_folders.folders! : []) {
      if (!recommended.has(f) && !ruleFolders.has(f)) errors.push(`answers.wiki_ingest.rules: 직접 입력 폴더 ${f}의 입고 여부·권위가 없다`);
    }
  }
  for (const [rel, how] of Object.entries(a.conflicts ?? {})) {
    if (!isSafeRelative(rel)) errors.push(`conflicts: 안전한 상대경로가 아니다: ${JSON.stringify(rel)}`);
    else if (how === "merge" && !MERGEABLE.has(rel)) errors.push(`conflicts.${rel}: merge는 ${[...MERGEABLE].join("·")}에만 쓸 수 있다`);
  }
  return errors;
}

// ───────────────────────── 생성 내용 계산 ─────────────────────────

const folderList = (choice: number, list: Record<string, string[]>): string[] => list[String(choice)] ?? [];

/** 문서 루트 아래 이미 있는 하위 폴더(정렬). 문서 루트가 없으면 빈 목록. */
function existingFolders(root: string, docsRoot: string): string[] {
  const abs = resolveInside(root, docsRoot);
  const st = fs.lstatSync(abs, { throwIfNoEntry: false });
  if (st === undefined || !st.isDirectory()) return [];
  return fs.readdirSync(abs, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name).sort();
}

/** 입고 규칙: ⑦=1은 권위 표(작업 절차 4개 중 있는 폴더) + rules, ⑦=4는 rules. 입고하는 것만, 권위 표·rules 순서. */
function ingestRules(ans: Answers["answers"], c: Questions["constants"], folderSet: Set<string>): Authority[] {
  const rules = ans.wiki_ingest.rules ?? [];
  const named = new Set(rules.map((r) => r.folder));
  const base = ans.wiki_ingest.choice === 1 ? c.authority.filter((x) => folderSet.has(x.folder) && !named.has(x.folder)) : [];
  const custom = rules.filter((r) => r.ingest).map((r) => ({
    folder: r.folder, document_type: r.document_type!, authority_rank: r.authority_rank!, role: r.role!,
  }));
  return [...base, ...custom];
}

function contractBytes(a: Answers, c: Questions["constants"], projectName: string, docsRoot: string,
  ingest: Authority[], examples: string[], filenamePattern: string): Buffer {
  const base = JSON.parse(readAsset(c.templates.contract_base)) as Record<string, unknown>;
  const whole = a.answers.wiki_ingest.choice === 2;
  const sourceRoots = whole ? [docsRoot] : ingest.map((x) => `${docsRoot}/${x.folder}`);
  const fill: Record<string, unknown> = {
    project_name: projectName,
    source_roots: sourceRoots,
    excluded_roots: examples.filter((e) => sourceRoots.some((r) => isBelow(e, r))).sort(),
    authority_rules: whole ? [] : ingest.map((x) => ({
      pattern: `${docsRoot}/${x.folder}/**`, document_type: x.document_type, authority_rank: x.authority_rank, role: x.role,
    })),
    filename_pattern: filenamePattern,
  };
  const contract = Object.fromEntries(REQUIRED.map((k) => [k, Object.hasOwn(fill, k) ? fill[k] : base[k]]));
  validateContract(contract);
  return Buffer.from(JSON.stringify(contract, null, 2) + "\n");
}

/** 코드 펜스 밖 Markdown 제목을 한 단계 내린다 */
function demoteHeadings(md: string): string {
  let fenced = false;
  return md.split("\n").map((line) => {
    if (line.startsWith("```")) fenced = !fenced;
    return !fenced && /^#{1,5} /.test(line) ? `#${line}` : line;
  }).join("\n");
}

const titleAnchor = (md: string): string => `#${md.split("\n")[0]!.replace(/^#+ /, "").trim().toLowerCase().replace(/\s+/g, "-")}`;

/** ⑧=2 단일 헌장: AGENTS.md 머리 + 두 규칙(제목 한 단계 내림, 서로의 링크는 문서 안 앵커) + AGENTS.md 마지막 절(wiki-desk 조회) */
function singleCharter(agents: string, workflow: string, docs: string): string {
  const first = agents.indexOf("\n## ");
  const last = agents.lastIndexOf("\n## ");
  if (first < 0) throw new Error("템플릿 AGENTS.md: ## 절이 없다");
  const links = (md: string): string => md
    .replaceAll("](workflow.md)", `](${titleAnchor(workflow)})`)
    .replaceAll("](docs.md)", `](${titleAnchor(docs)})`);
  return agents.slice(0, first + 1) + demoteHeadings(links(workflow)) + "\n" + demoteHeadings(links(docs)) + "\n" + agents.slice(last + 1);
}

const withNewline = (s: string): string => (s === "" || s.endsWith("\n") ? s : `${s}\n`);
const appendBlock = (existing: string, block: string): string => (existing === "" ? block : `${withNewline(existing)}\n${block}`);

/** .gitignore 혼합: 기존 파일 어디에도 없는 블록 규칙만 더한다(표식 블록이 있으면 그 끝 표식 앞에). */
function mergeGitignore(existing: string, generated: string, m: Questions["constants"]["markers"]): string {
  const have = new Set(existing.split(/\r?\n/));
  const wanted = generated.split("\n").filter((l) => l !== "" && l !== m.gitignore_start && l !== m.gitignore_end);
  const missing = wanted.filter((l) => !have.has(l));
  if (missing.length === 0) return existing;
  const lines = existing.split("\n");
  const start = lines.indexOf(m.gitignore_start);
  const end = lines.indexOf(m.gitignore_end, start + 1);
  if (start >= 0 && end > start) {
    lines.splice(end, 0, ...missing);
    return lines.join("\n");
  }
  return appendBlock(existing, [m.gitignore_start, ...missing, m.gitignore_end].join("\n") + "\n");
}

/**
 * AGENTS.md 혼합: 표식이 없으면 블록을 끝에 덧붙이고, 시작·끝 표식이 제 줄에 정확히 한 쌍(시작이 먼저)이면 그 블록을 새 블록으로 바꾼다.
 * 그 밖(시작만·끝만·여러 쌍·본문에 인용된 표식)은 어디까지가 블록인지 판정할 수 없으므로 null(혼합 불가)이다.
 */
function mergeMarked(existing: string, block: string, m: Questions["constants"]["markers"]): string | null {
  const occurrences = (marker: string): number => existing.split(marker).length - 1;
  const ownLines = (marker: string): number => existing.split("\n").filter((l) => l.replace(/\r$/, "") === marker).length;
  const starts = occurrences(m.block_start);
  const ends = occurrences(m.block_end);
  if (starts === 0 && ends === 0) return appendBlock(existing, block);
  if (starts !== 1 || ends !== 1 || ownLines(m.block_start) !== 1 || ownLines(m.block_end) !== 1) return null;
  const s = existing.indexOf(m.block_start);
  const e = existing.indexOf(m.block_end);
  if (e < s) return null;
  let tail = e + m.block_end.length;
  if (existing[tail] === "\r") tail += 1;
  if (existing[tail] === "\n") tail += 1;
  return existing.slice(0, s) + block + existing.slice(tail);
}

/** CLAUDE.md 혼합: `@AGENTS.md` 줄이 이미 있으면 그대로, 없으면 표식 블록으로 그 한 줄을 덧붙인다. */
function mergeClaude(existing: string, m: Questions["constants"]["markers"]): string {
  if (existing.split(/\r?\n/).includes(CLAUDE_REF)) return existing;
  return appendBlock(existing, `${m.block_start}\n${CLAUDE_REF}\n${m.block_end}\n`);
}

// ───────────────────────── 디스크 상태 ─────────────────────────

const packageVersion = (dir: string): string | null => {
  const file = path.join(dir, PACKAGE_JSON);
  if (!fs.existsSync(file)) return null;
  const v = (readJson(file, file) as { version?: unknown }).version;
  return typeof v === "string" ? v : null;
};

/** 루트의 부모부터 파일시스템 루트까지 조상마다 하네스 스킬 폴더에 같은 이름 스킬이 있는지 본다(가까운 조상 먼저). */
function parentSkills(root: string, warnings: string[]): string[] {
  const found: string[] = [];
  let dir = path.dirname(root);
  for (;;) {
    for (const rel of PARENT_SKILL_PATHS) {
      const p = path.join(dir, rel);
      try {
        if (fs.lstatSync(p, { throwIfNoEntry: false }) !== undefined) found.push(p);
      } catch (err) {
        const code = (err as NodeJS.ErrnoException).code;
        // 중간 조각이 파일이면 그 자리에 스킬이 있을 수 없다. 권한 때문에 못 보면 경고로 남긴다.
        if (code === "EACCES") warnings.push(`상위 경로를 확인할 수 없다(권한): ${p}`);
        else if (code !== "ENOTDIR") throw err;
      }
    }
    const up = path.dirname(dir);
    if (up === dir) break;
    dir = up;
  }
  return found;
}

/** 링크 자리의 lstat(조상 경로는 심링크를 거부한다) */
function lstatLink(root: string, rel: string): fs.Stats | undefined {
  const parent = path.posix.dirname(rel);
  const base = parent === "." ? canonicalRoot(root) : resolveInside(root, parent);
  return fs.lstatSync(path.join(base, path.posix.basename(rel)), { throwIfNoEntry: false });
}

/**
 * 이 자리를 교체(overwrite)하면 실행 중인 스킬 폴더가 지워지는지. 실제 디렉터리가 실행 중인 스킬 폴더이거나 그 조상이면 참이다.
 * 심볼릭 링크와 파일은 그 자리 하나만 지우므로 거짓이다.
 */
function holdsRunningSkill(abs: string, st: fs.Stats): boolean {
  if (st.isSymbolicLink() || !st.isDirectory()) return false;
  const rel = path.relative(fs.realpathSync(abs), fs.realpathSync(SKILL_DIR));
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

/** 교체할 자리 하나를 지운다: 실제 디렉터리는 그 폴더째, 심볼릭 링크·파일은 그 항목만(링크 대상은 건드리지 않는다). */
function removeEntry(abs: string): void {
  if (fs.lstatSync(abs).isDirectory()) fs.rmSync(abs, { recursive: true });
  else fs.unlinkSync(abs);
}

/** 정본 폴더 내용을 dest에 복사한다(제외 이름 생략, 심링크 거부, 실행 비트 보존). */
function copyTree(src: string, dest: string): void {
  const rel = path.relative(src, dest);
  if (rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel))) throw new Error(`복사 대상이 원본 안이다: ${dest}`);
  const walk = (from: string, to: string): void => {
    fs.mkdirSync(to, { recursive: true });
    for (const e of fs.readdirSync(from, { withFileTypes: true })) {
      if (COPY_EXCLUDES.has(e.name)) continue;
      const a = path.join(from, e.name);
      const b = path.join(to, e.name);
      if (e.isSymbolicLink()) throw new Error(`스킬 폴더 안 심볼릭링크는 복사하지 않는다: ${a}`);
      if (e.isDirectory()) walk(a, b);
      else if (e.isFile()) {
        fs.copyFileSync(a, b);
        fs.chmodSync(b, fs.statSync(a).mode & 0o777);
      } else throw new Error(`스킬 폴더 안 특수 파일: ${a}`);
    }
  };
  walk(src, dest);
}

/**
 * `.git`의 상태. repo=자체 git 저장소, link=저장소가 아닌 곳을 가리키는 심볼릭 링크,
 * unreadable=실제 `.git` 디렉터리의 `HEAD`를 따라갈 수 없음, none=그 밖(없음·`HEAD` 없는 `.git` 등).
 */
type GitState = "repo" | "link" | "unreadable" | "none";

/**
 * `.git`의 상태를 본다. 자체 저장소는 `.git`이 파일(worktree·submodule의 gitdir 포인터)이거나 `HEAD`가 있는 디렉터리다.
 * 설치 블록(`[ -f .git ] || [ -e .git/HEAD ]`)과 같게 심볼릭 링크는 따라가 판정하고,
 * 따라가다 난 시스템 오류(순환·권한·중간 경로가 파일 등)는 종류와 관계없이 저장소가 아니다.
 * lstat으로는 있고 stat으로는 없는 `HEAD`(끊긴 링크)도 unreadable이다.
 * 다만 git과 같게 내용이 `refs/`로 시작하는 `HEAD` 링크는 따라가지 않고 저장소로 본다(unborn·packed-refs면 대상 ref 파일이 없다).
 * 빈 `.git`(sandbox가 읽기 전용으로 막아 둔 자리 등)은 저장소가 아니다.
 */
function gitState(root: string): GitState {
  const dir = path.join(root, GIT_DIR);
  const notRepo: GitState = gitLink(root) ? "link" : "none";
  let st: fs.Stats | undefined;
  try {
    st = fs.statSync(dir, { throwIfNoEntry: false });
  } catch (err) {
    if (systemErrorCode(err) !== null && notRepo === "link") return "link";
    throw err;
  }
  if (st === undefined) return notRepo;
  if (st.isFile()) return "repo";
  if (!st.isDirectory()) return notRepo;
  const head = path.join(dir, GIT_HEAD);
  const unreadable: GitState = notRepo === "link" ? "link" : "unreadable";
  try {
    const lst = fs.lstatSync(head, { throwIfNoEntry: false });
    if (lst === undefined) return notRepo;
    if (lst.isSymbolicLink() && fs.readlinkSync(head).startsWith(GIT_HEAD_REF_PREFIX)) return "repo";
    return fs.statSync(head, { throwIfNoEntry: false }) !== undefined ? "repo" : unreadable;
  } catch (err) {
    if (systemErrorCode(err) !== null) return unreadable;
    throw err;
  }
}

/** `.git`이 심볼릭 링크인지(링크 대상에는 git init하지 않는다) */
const gitLink = (root: string): boolean => fs.lstatSync(path.join(root, GIT_DIR), { throwIfNoEntry: false })?.isSymbolicLink() === true;

/** git 실행 파일을 쓸 수 있는지(`git --version`, 쓰기 없음) */
function gitRunnable(root: string): boolean {
  const r = spawnSync("git", ["--version"], { cwd: root, stdio: "ignore" });
  return r.error === undefined && r.status === 0;
}

// ───────────────────────── 계획 ─────────────────────────

type Built = {
  plan: InitPlan;
  files: FileEntry[];
  wiki: Buffer | null;
  canonical: string;
};

function build(rootArg: string, answersFile: string): Built {
  const root = canonicalRoot(rootArg);
  const q = readJson(assetPath("questions.json"), "questions.json") as Questions;
  const c = q.constants;
  const m = c.markers;
  const a = loadAnswers(answersFile);
  const errors = semanticErrors(a, q, root);
  if (errors.length > 0) throw new Error(`응답 파일 조건 위반(${answersFile}):\n- ${errors.join("\n- ")}`);
  const ans = a.answers;
  const warnings: string[] = [];
  const deferred: InitPlan["deferred"] = [];
  // ⑨=2: 뺀 질문. 폴더 집합·입고·계약은 이 제외를 반영한 적용 결과로 계산한다.
  const excluded = new Set<string>(ans.apply.choice === 2 ? ans.apply.exclude! : []);

  // ③ 문서 루트·④ 폴더
  const docsRoot = ans.docs_root.choice === 1 || ans.docs_root.choice === 3 ? c.docs_root : ans.docs_root.path!;
  const hasDocsRoot = ans.docs_root.choice !== 3;
  const folders = ans.doc_folders.choice === 4 ? ans.doc_folders.folders! : folderList(ans.doc_folders.choice, c.folders);
  const onDisk = hasDocsRoot ? existingFolders(root, docsRoot) : [];
  /** 응답대로라면 있을 폴더(응답 자체의 조건 검사용) */
  const answeredSet = new Set([...folders, ...onDisk]);
  /** 적용 뒤 실제로 있을 폴더: ④를 빼면 이미 있는 폴더뿐 */
  const made = excluded.has("doc_folders") ? [] : folders;
  const folderSet = new Set([...made, ...onDisk]);
  // 입고 범위에서 뺄 example.md: ④가 만들거나 이미 있는 것
  const examples = [...folderSet].map((f) => ({ f, rel: `${docsRoot}/${f}/${c.example_file}` }))
    .filter(({ f, rel }) => made.includes(f) || fs.existsSync(path.join(root, rel))).map(({ rel }) => rel);

  // ⑤ 파일명 규칙
  const fr = c.filename_rules[String(ans.filename_rule.choice)]!;
  const filenamePattern = ans.filename_rule.choice === 4 ? ans.filename_rule.pattern! : fr.pattern!;
  const filenameRule = render(fr.summary, { pattern: filenamePattern }, "filename_rules");

  // ⑦ 입고: 응답 자체의 조건은 제외 전 폴더로 검사하고, 계약은 적용 뒤 폴더로 만든다
  const answeredIngest = ingestRules(ans, c, answeredSet);
  if ((ans.wiki_ingest.choice === 1 || ans.wiki_ingest.choice === 4) && answeredIngest.length === 0) {
    throw new Error(`응답 파일 조건 위반(${answersFile}):\n- answers.wiki_ingest: 입고할 폴더가 없다(④에서 폴더를 만들거나 ⑦을 2·3으로)`);
  }
  for (const r of answeredIngest) {
    if (!answeredSet.has(r.folder)) throw new Error(`응답 파일 조건 위반(${answersFile}):\n- answers.wiki_ingest.rules: 폴더 ${r.folder}가 ④에도 문서 루트에도 없다`);
  }
  const ingest = ingestRules(ans, c, folderSet);
  const s = c.ingest_summaries;
  const items = ingest.map((x) => render(s.item, { docs_root: docsRoot, folder: x.folder, authority_rank: String(x.authority_rank) }, "ingest_summaries.item"))
    .join(s.separator);
  const ingestSummary = render(s[String(ans.wiki_ingest.choice)]!, { items, docs_root: docsRoot }, "ingest_summaries");

  // 템플릿 값
  const exchange = c.exchange_folders.every((f) => folderSet.has(f))
    ? render(readAsset(c.templates.exchange_section), { docs_root: docsRoot }, c.templates.exchange_section) : "";
  const values: Record<string, string> = {
    docs_root: docsRoot, skill_dir: c.skill_dir, cli: cliCommand(c.skill_dir),
    filename_rule: filenameRule, ingest_summary: ingestSummary, exchange_section: exchange,
  };
  const tpl = (rel: string, extra: Record<string, string> = {}): string => render(readAsset(rel), { ...values, ...extra }, rel);

  const desired: Desired[] = [];
  const file = (p: string, question: QuestionId, text: string, merge: Merge | null, reason?: string): void => {
    desired.push({ kind: "file", path: p, question, data: Buffer.from(text), merge, ...(reason === undefined ? {} : { reason }) });
  };

  // ② 스킬 배치
  const hosts = ans.skill_layout.choice === 1 ? Object.keys(c.host_links) : ans.skill_layout.choice === 3 ? [] : ans.skill_layout.hosts!;
  desired.push({ kind: "skill", path: c.skill_dir, question: "skill_layout" });
  for (const link of [...new Set(hosts.map((h) => c.host_links[h]!))]) desired.push({ kind: "link", path: link, question: "skill_layout" });

  // ③·④
  if (hasDocsRoot) desired.push({ kind: "dir", path: docsRoot, question: "docs_root" });
  for (const f of folders) {
    const known = c.folders["1"]!.includes(f);
    const text = known ? tpl(c.templates.example_md.replace("<folder>", f)) : tpl(c.templates.custom_example_md, { folder: f });
    file(`${docsRoot}/${f}/${c.example_file}`, "doc_folders", text, null);
  }

  // ⑥ git 정책
  if (ans.git_policy.choice !== 3) {
    const block = ans.git_policy.choice === 4
      ? [m.gitignore_start, ...ans.git_policy.lines!, m.gitignore_end].join("\n") + "\n"
      : tpl(c.templates.gitignore[String(ans.git_policy.choice)]!);
    file(GITIGNORE, "git_policy", block, (existing) => mergeGitignore(existing, block, m));
  }

  // ⑧ 헌장
  const charter = c.templates.charter;
  const charterFiles = ans.charter.choice === 1 ? Object.keys(charter)
    : ans.charter.choice === 2 ? [AGENTS, CLAUDE] : ans.charter.choice === 3 ? [] : ans.charter.files!;
  for (const rel of charterFiles) {
    let text = tpl(charter[rel]!);
    let merge: Merge | null = null;
    let reason: string | undefined;
    if (rel === AGENTS) {
      if (ans.charter.choice === 2) text = singleCharter(text, tpl(charter["rules/workflow.md"]!), tpl(charter["rules/docs.md"]!));
      const block = ans.charter.choice === 2 ? `${m.block_start}\n${text}${m.block_end}\n` : tpl(c.templates.agents_merge_block);
      merge = (existing) => mergeMarked(existing, block, m);
    } else if (rel === CLAUDE) {
      merge = (existing) => mergeClaude(existing, m);
      reason = `${CLAUDE}가 ${CLAUDE_REF}만이 아니다`;
    }
    file(rel, "charter", text, merge, reason);
  }

  // ⑨=2: 뺀 질문의 생성 항목을 계획에서 지운다
  for (const id of excluded) deferred.push({ question: id as QuestionId, choice: ans[id as QuestionId].choice, note: "적용에서 뺐다" });
  const kept = desired.filter((d) => !excluded.has(d.question));

  // 디스크와 대조
  const resolutions = a.conflicts ?? {};
  const conflicts: Conflict[] = [];
  /** stale: 응답이 이 처리를 골랐어도 지금 디스크로는 할 수 없으면(혼합 불가 파일의 merge) 오류 대신 미정으로 두고 다시 묻는다 */
  const conflict = (p: string, reason: string, allowed: Resolution[], stale: Resolution | null = null): Resolution | null => {
    const asked = Object.hasOwn(resolutions, p) ? resolutions[p]! : null;
    const how = asked === stale ? null : asked;
    if (how !== null && !allowed.includes(how)) {
      throw new Error(`응답 파일 조건 위반(${answersFile}):\n- conflicts.${p}: ${how}는 이 충돌에 쓸 수 없다(허용: ${allowed.join(", ")})`);
    }
    conflicts.push({ path: p, reason, allowed, resolution: how });
    return how;
  };
  const resolved = (how: Resolution | null): Action => (how === null ? "conflict" : how === "abort" ? "abort" : how === "keep" ? "keep" : "overwrite");

  const runningVersion = packageVersion(SKILL_DIR);
  const canonical = path.join(root, c.skill_dir);
  const files: FileEntry[] = [];
  const create: CreateItem[] = [];
  const link: LinkItem[] = [];
  for (const d of kept) {
    if (d.kind === "file") {
      const abs = resolveInside(root, d.path);
      const st = fs.lstatSync(abs, { throwIfNoEntry: false });
      let action: Action = "create";
      let data: Buffer | null = d.data;
      if (st !== undefined) {
        if (!st.isFile()) throw new Error(`생성할 파일 자리에 파일이 아닌 것이 있다: ${d.path}`);
        const existing = fs.readFileSync(abs);
        if (existing.equals(d.data)) action = "unchanged";
        else {
          const merged = d.merge === null ? null : d.merge(existing.toString("utf8"));
          const unmergeable = d.merge !== null && merged === null;
          const reason = d.reason ?? "기존 파일이 생성할 내용과 다르다";
          const how = unmergeable
            ? conflict(d.path, `${reason}; ${MARKER_MISMATCH}`, ["overwrite", "keep", "abort"], "merge")
            : conflict(d.path, reason, merged === null ? ["overwrite", "keep", "abort"] : ["overwrite", "merge", "keep", "abort"]);
          if (how === "merge") {
            const bytes = Buffer.from(merged!);
            action = bytes.equals(existing) ? "unchanged" : "merge";
            data = bytes;
          } else action = resolved(how);
        }
      }
      const item: CreateItem = { path: d.path, kind: "file", action, question: d.question };
      create.push(item);
      files.push({ item, data });
    } else if (d.kind === "dir") {
      const st = fs.lstatSync(resolveInside(root, d.path), { throwIfNoEntry: false });
      if (st !== undefined && !st.isDirectory()) throw new Error(`문서 루트 자리에 디렉터리가 아닌 것이 있다: ${d.path}`);
      create.push({ path: d.path, kind: "dir", action: st === undefined ? "create" : "unchanged", question: d.question });
    } else if (d.kind === "skill") {
      const st = lstatLink(root, d.path);
      let action: Action = "create";
      if (st !== undefined) {
        const same = fs.existsSync(canonical) && fs.realpathSync(canonical) === fs.realpathSync(SKILL_DIR);
        const version = st.isDirectory() || st.isSymbolicLink() ? packageVersion(canonical) : null;
        if (same || (version !== null && version === runningVersion)) action = "unchanged";
        else {
          const allowed: Resolution[] = holdsRunningSkill(canonical, st) ? ["keep", "abort"] : ["overwrite", "keep", "abort"];
          action = resolved(conflict(d.path, `정본 자리에 다른 버전의 스킬이 있다: ${version ?? "버전 불명"} (실행 중 ${runningVersion ?? "버전 불명"})`, allowed));
        }
      } else {
        // 복사 대상이 실행 중인 스킬 폴더 안이면 적용 도중이 아니라 계획에서 멈춘다
        const inside = path.relative(fs.realpathSync(SKILL_DIR), canonical);
        if (!inside.startsWith("..") && !path.isAbsolute(inside)) throw new Error(`프로젝트 루트가 실행 중인 스킬 폴더 안이다: ${root}`);
      }
      create.push({ path: d.path, kind: "skill", action, question: d.question });
    } else {
      const st = lstatLink(root, d.path);
      const abs = path.join(root, d.path);
      let action: Action = "create";
      let mode: LinkItem["mode"] = null;
      if (st?.isSymbolicLink()) {
        const target = path.resolve(path.dirname(abs), fs.readlinkSync(abs));
        if (target === canonical) { action = "unchanged"; mode = "symlink"; }
        else action = resolved(conflict(d.path, `링크가 정본이 아닌 곳을 가리킨다: ${fs.readlinkSync(abs)}`, ["overwrite", "keep", "abort"]));
      } else if (st?.isDirectory()) {
        const version = packageVersion(abs);
        if (version !== null && version === runningVersion) { action = "unchanged"; mode = "copy"; }
        else {
          const allowed: Resolution[] = holdsRunningSkill(abs, st) ? ["keep", "abort"] : ["overwrite", "keep", "abort"];
          action = resolved(conflict(d.path, "링크 자리에 다른 버전의 스킬 폴더가 있다", allowed));
        }
      } else if (st !== undefined) {
        action = resolved(conflict(d.path, "링크 자리에 파일이 있다", ["overwrite", "keep", "abort"]));
      }
      link.push({ path: d.path, target: c.skill_dir, action, mode, question: d.question });
    }
  }

  // ⑦ 위키 계약: 원문 루트가 적용 뒤에도 없으면(⑨=2로 ③·④를 뺀 결과) 쓸 수 없는 위키이므로 만들지 않고 막는다
  let contract: InitPlan["contract"] = null;
  let wiki: Buffer | null = null;
  const wantsWiki = ans.wiki_ingest.choice !== 3 && !excluded.has("wiki_ingest");
  /** 적용 뒤 이 상대경로 디렉터리가 있는지: 이미 있거나, 계획에 남은 디렉터리·그 아래 파일로 생긴다 */
  const willExist = (rel: string): boolean =>
    fs.lstatSync(resolveInside(root, rel), { throwIfNoEntry: false })?.isDirectory() === true ||
    kept.some((d) => (d.kind === "dir" && d.path === rel) || (d.kind === "file" && d.path !== rel && isBelow(d.path, rel)));
  const sourceRoots = (list: Authority[]): string[] => (ans.wiki_ingest.choice === 2 ? [docsRoot] : list.map((x) => `${docsRoot}/${x.folder}`));
  // ⑦=1에서 적용 뒤 남는 입고 폴더가 없으면 응답이 원한 루트를 그대로 없는 루트로 보고한다
  const missingRoots = wantsWiki ? sourceRoots(ingest.length > 0 ? ingest : answeredIngest).filter((r) => !willExist(r)) : [];
  if (missingRoots.length > 0) {
    warnings.push(`⑨=2 exclude(${[...excluded].join(", ")})로 위키 원문 루트가 생기지 않는다: ${missingRoots.join(", ")} — exclude를 줄이거나 ⑦을 3으로 하거나 wiki_ingest도 뺀다`);
  } else if (wantsWiki) {
    const projectName = a.project_name ?? path.basename(root);
    const bytes = contractBytes(a, c, projectName, docsRoot, ingest, examples, filenamePattern);
    const parsed = JSON.parse(bytes.toString("utf8")) as { source_roots: string[]; authority_rules: Record<string, unknown>[] };
    const rel = `${c.wiki_dir}/${CONTRACT_FILE}`;
    const present = WIKI_DIRS.filter((dir) => fs.lstatSync(resolveInside(root, dir), { throwIfNoEntry: false }) !== undefined);
    let action: Action = "create";
    if (present.length > 0) {
      const existing = resolveInside(root, rel);
      const same = present.length === 1 && present[0] === c.wiki_dir &&
        fs.lstatSync(existing, { throwIfNoEntry: false })?.isFile() === true && fs.readFileSync(existing).equals(bytes);
      action = same ? "unchanged" : resolved(conflict(present.join(", "), "위키 폴더가 이미 있고 계약이 다르다", ["keep", "abort"]));
    }
    contract = { path: rel, action, source_roots: parsed.source_roots, authority_rules: parsed.authority_rules };
    if (action === "create") wiki = bytes;
  }

  // ① 루트·git
  const parents = parentSkills(root, warnings);
  for (const p of parents) warnings.push(`상위 폴더에 같은 이름의 스킬이 있다(이 프로젝트는 쓰지 않는다): ${p}`);
  const git = gitState(root);
  const hasGit = git === "repo";
  const wantsGitInit = ans.root.choice === 1 && !hasGit && !excluded.has("root");
  // 링크 .git에 git init하면 링크 대상이 바뀌고, HEAD를 따라갈 수 없는 .git은 손상됐을 수 있으므로 하지 않고 막는다
  const gitUnsafe = wantsGitInit && (git === "link" || git === "unreadable");
  const gitInit = wantsGitInit && !gitUnsafe;
  if ((ans.root.choice === 2 || ans.root.choice === 3) && !hasGit) warnings.push("자체 git 저장소가 아니다(git init을 하지 않았다)");
  if (gitUnsafe) warnings.push(git === "link" ? GIT_LINK : GIT_HEAD_UNREADABLE);
  const gitMissing = gitInit && !gitRunnable(root);
  if (gitMissing) warnings.push(GIT_UNAVAILABLE);
  if (ans.root.choice === 4) deferred.push({ question: "root", choice: 4, note: ans.root.note! });
  if (ans.apply.choice === 3) deferred.push({ question: "apply", choice: 3 });
  if (ans.apply.choice === 4) deferred.push({ question: "apply", choice: 4, note: ans.apply.note! });

  const byPath = (x: { path: string }, y: { path: string }): number => (x.path < y.path ? -1 : x.path > y.path ? 1 : 0);
  create.sort(byPath);
  link.sort(byPath);
  conflicts.sort(byPath);
  const changes = (act: Action): boolean => act === "create" || act === "overwrite" || act === "merge";
  const writes = create.filter((x) => changes(x.action)).length + link.filter((x) => changes(x.action)).length +
    (gitInit ? 1 : 0) + (contract !== null && changes(contract.action) ? 1 : 0);
  const blocked: InitPlan["blocked"] = conflicts.some((x) => x.resolution === "abort") ? "abort"
    : missingRoots.length > 0 ? "source-roots"
      : conflicts.some((x) => x.resolution === null) ? "conflicts"
        : gitMissing || gitUnsafe ? "git-init"
          : ans.apply.choice === 3 || ans.apply.choice === 4 ? "apply-choice" : null;
  const ic = ans.initial_commit;

  return {
    plan: {
      applied: false, root, answers: answersFile, create, link, conflicts, parent_skills: parents,
      git_init: gitInit, contract, deferred, warnings,
      initial_commit: { choice: ic.choice, ...(ic.note === undefined ? {} : { note: ic.note }), performed_by: "agent" },
      writes, blocked,
    },
    files, wiki, canonical,
  };
}

// ───────────────────────── 적용 ─────────────────────────

/** fs·프로세스 시스템 오류(errno가 있는 오류)의 코드. 그 밖의 오류는 null. */
function systemErrorCode(err: unknown): string | null {
  const e = err as NodeJS.ErrnoException | null;
  return typeof e?.errno === "number" && typeof e.code === "string" ? e.code : null;
}

const present = (abs: string): boolean => fs.lstatSync(abs, { throwIfNoEntry: false }) !== undefined;

/**
 * 적용 일지(단일 writer 전제): 쓰기 전에 되돌리는 법을 적어 두고, 실패하면 거꾸로 모두 되돌린다.
 * 새로 생기는 자리는 지우고, 덮어쓴 파일은 원래 바이트·mode로 다시 쓰고, 교체할 자리는 지우지 않고 옆으로 옮겨 두었다가 제자리로 돌린다.
 */
class ApplyJournal {
  readonly #root: string;
  readonly #undo: (() => void)[] = [];
  readonly #aside: string[] = [];

  constructor(root: string) {
    this.#root = root;
  }

  /** abs는 이번 적용이 새로 만든 자리다: 되돌릴 때 지운다(폴더면 그 아래째). */
  created(abs: string): void {
    this.#undo.push(() => {
      if (present(abs)) removeEntry(abs);
    });
  }

  /** rel 자신과 조상 중 아직 없는 가장 위 자리를 새로 만들 자리로 적는다. 모두 있으면 적지 않는다. */
  claim(rel: string): void {
    const parts = rel.split("/");
    for (let i = 1; i <= parts.length; i++) {
      const abs = path.join(this.#root, ...parts.slice(0, i));
      if (!present(abs)) {
        this.created(abs);
        return;
      }
    }
  }

  /** 기존 파일을 다른 바이트로 쓰기 전에: 되돌릴 때 원래 바이트·mode로 다시 쓴다. */
  keepFile(rel: string): void {
    const data = readRegular(this.#root, rel);
    const mode = fs.lstatSync(resolveInside(this.#root, rel)).mode & PERMISSION_BITS;
    this.#undo.push(() => {
      const tx = new Transaction(this.#root, [rel]);
      tx.apply(tx.plan([{ rel, data, mode }]));
    });
  }

  /** 교체할 자리를 같은 폴더의 임시 이름으로 옮긴다. 되돌릴 때 새로 놓인 것을 지우고 제자리로 돌리며, 적용이 끝나면 지운다. */
  setAside(abs: string): void {
    const aside = path.join(path.dirname(abs), ASIDE_PREFIX + crypto.randomBytes(ASIDE_RANDOM_BYTES).toString("hex"));
    fs.renameSync(abs, aside);
    this.#aside.push(aside);
    this.#undo.push(() => {
      if (present(abs)) removeEntry(abs);
      fs.renameSync(aside, abs);
    });
  }

  /** 적어 둔 되돌리기를 거꾸로 모두 실행한다. 실패한 되돌리기가 있으면 끝까지 한 뒤 남은 문제를 오류로 낸다. */
  rollback(cause: unknown): void {
    const errors: string[] = [];
    for (const undo of [...this.#undo].reverse()) {
      try {
        undo();
      } catch (err) {
        errors.push((err as Error).message);
      }
    }
    if (errors.length > 0) throw new Error(`적용 되돌리기 불완전: ${errors.join("; ")}`, { cause });
  }

  /**
   * 적용이 끝났다: 옮겨 둔 자리를 모두 지운다. 쓰기는 이미 끝났으므로 지우지 못해도 되돌리지 않고,
   * 남은 자리를 `경로 (사유)`로 돌려준다.
   */
  commit(): string[] {
    const left: string[] = [];
    for (const aside of this.#aside) {
      try {
        removeEntry(aside);
      } catch (err) {
        left.push(`${aside} (${systemErrorCode(err) ?? (err as Error).message})`);
      }
    }
    return left;
  }
}

/** gitInit 결과: failed=git init 실패(다른 쓰기 없음), exact=되돌리면 .git이 원래대로, partial=기존 .git 안의 변경은 되돌리지 못함 */
type GitInitResult = "failed" | "exact" | "partial";

/**
 * 적용의 첫 쓰기 `git init -q`(계획이 링크 `.git`은 막았으므로 `.git`은 없거나 실제 디렉터리다).
 * 실패하면 경고를 더하고 "failed"다. 다른 쓰기는 하지 않고, 이번 실행 전에 없던 `.git`이 생겼으면 지운다.
 * 이번 실행 전부터 있던 `.git`(HEAD 없는)은 손대지 않는다.
 * 성공하면 되돌리기를 일지에 적는다: 새 `.git`은 통째로, 기존 `.git`은 그 안에 새로 생긴 항목만.
 * 기존 `.git`이 비어 있지 않았으면 그 안의 기존 항목을 git init이 바꾼 것은 되돌리지 못하므로 "partial"이다.
 */
function gitInit(root: string, journal: ApplyJournal, warnings: string[]): GitInitResult {
  const gitDir = path.join(root, GIT_DIR);
  const st = fs.lstatSync(gitDir, { throwIfNoEntry: false });
  const before = st?.isDirectory() ? new Set(fs.readdirSync(gitDir)) : null;
  const r = spawnSync("git", ["init", "-q"], { cwd: root, stdio: ["ignore", "pipe", "pipe"], encoding: "utf8" });
  if (r.error !== undefined) {
    warnings.push(GIT_UNAVAILABLE);
    return "failed";
  }
  if (r.status !== 0) {
    warnings.push(gitInitFailed(r.status, r.stderr.trim()));
    if (st !== undefined) warnings.push(GIT_KEPT);
    else if (present(gitDir)) {
      try {
        removeEntry(gitDir);
        warnings.push(GIT_REMOVED);
      } catch (err) {
        warnings.push(gitLeftover(systemErrorCode(err) ?? (err as Error).message));
      }
    }
    return "failed";
  }
  if (st === undefined) {
    journal.created(gitDir);
    return "exact";
  }
  if (before === null) return "partial";
  for (const name of fs.readdirSync(gitDir)) if (!before.has(name)) journal.created(path.join(gitDir, name));
  return before.size === 0 ? "exact" : "partial";
}

/**
 * 계획대로 쓴다. git init이 실패하면 다른 쓰기 없이 "git-init", 그 뒤 쓰기가 시스템 오류로 실패하면 쓴 것을 되돌리고 "apply-failed".
 * 둘 다 사유를 warnings에 더한다. 시스템 오류가 아닌 실패는 되돌린 뒤 그대로 던진다.
 * 성공하면 null이다. 옮겨 둔 옛 자리를 지우지 못했으면 그 경로를 warnings에 더하고 그래도 성공이다.
 */
function applyPlan(b: Built, opts: InitOptions): "git-init" | "apply-failed" | null {
  const { plan } = b;
  const root = plan.root;
  const journal = new ApplyJournal(root);
  const git = plan.git_init ? gitInit(root, journal, plan.warnings) : "exact";
  if (git === "failed") return "git-init";
  const modes = new Map<LinkItem, "symlink" | "copy">();
  let label = "";
  try {
    for (const d of plan.create.filter((x) => x.kind === "dir" && x.action === "create")) {
      label = d.path;
      journal.claim(d.path);
      fs.mkdirSync(resolveInside(root, d.path), { recursive: true });
    }
    for (const f of b.files) {
      const { item, data } = f;
      if (data === null || !(item.action === "create" || item.action === "overwrite" || item.action === "merge")) continue;
      label = item.path;
      if (item.action === "create") journal.claim(item.path);
      else journal.keepFile(item.path);
      const tx = new Transaction(root, [item.path]);
      tx.apply(tx.plan([{ rel: item.path, data }]));
    }
    const skill = plan.create.find((x) => x.kind === "skill");
    if (skill?.action === "create" || skill?.action === "overwrite") {
      label = skill.path;
      if (skill.action === "overwrite") journal.setAside(b.canonical);
      else journal.claim(skill.path);
      copyTree(SKILL_DIR, b.canonical);
    }
    const symlink = opts.symlink ?? ((target: string, p: string): void => fs.symlinkSync(target, p, "dir"));
    for (const l of plan.link.filter((x) => x.action === "create" || x.action === "overwrite")) {
      label = l.path;
      const abs = path.join(root, l.path);
      journal.claim(l.path);
      fs.mkdirSync(path.dirname(abs), { recursive: true });
      if (l.action === "overwrite") journal.setAside(abs);
      try {
        symlink(path.relative(path.dirname(abs), b.canonical), abs);
        modes.set(l, "symlink");
      } catch (err) {
        if (!SYMLINK_FALLBACK_CODES.has((err as NodeJS.ErrnoException).code ?? "")) throw err;
        copyTree(b.canonical, abs);
        modes.set(l, "copy");
      }
    }
    if (b.wiki !== null) {
      label = path.posix.dirname(plan.contract!.path);
      journal.claim(label);
      initWikiBytes(root, b.wiki, "init --answers 합성 계약", { apply: true, now: opts.now });
    }
  } catch (err) {
    journal.rollback(err);
    const code = systemErrorCode(err);
    if (code === null) throw err;
    plan.warnings.push(applyFailed(label, code, git === "exact"));
    return "apply-failed";
  }
  for (const entry of journal.commit()) plan.warnings.push(asideLeft(entry));
  for (const [l, mode] of modes) l.mode = mode;
  return null;
}

/**
 * 응답 파일로 초기화 계획을 세우고, opts.apply이고 막힘(blocked)이 없으면 적용한다.
 * 막힘이 있으면 아무것도 쓰지 않고 계획만 돌려준다(applied=false). 적용 중 git init이 실패하면 blocked="git-init"(다른 쓰기 없음),
 * 다른 쓰기가 시스템 오류로 실패하면 쓴 것을 되돌리고 blocked="apply-failed"다. CLI는 --apply인데 막히면 exit 1.
 */
export function initFromAnswers(root: string, answersFile: string, opts: InitOptions): InitPlan {
  const built = build(root, answersFile);
  if (opts.apply && built.plan.blocked === null) {
    const failed = applyPlan(built, opts);
    if (failed === null) built.plan.applied = true;
    else built.plan.blocked = failed;
  }
  return built.plan;
}
