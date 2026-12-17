// 통합 행동: init → sync → query/read/tree → check → remove. 원문 불변·--apply 규율·고아 차단·사용자 수정 보호를 핀한다.
import { test, describe, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawnSync } from "node:child_process";
import { initWiki, syncWiki, queryWiki, readRef, treeOf, checkWiki, statusWiki, guideWiki, removeWiki } from "../src/commands.ts";

const CONTRACT = path.join(import.meta.dirname, "fixtures", "contract", "valid.json");
const CLI = path.join(import.meta.dirname, "..", "src", "cli.ts");
const NOW = "2026-10-14T00:00:00Z";
const LATER = "2026-10-15T00:00:00Z";

const PLAN_REL = "docs/plan/plan_26100101_멀티턴_전환.md";
const DEVLOG_REL = "docs/devlog/devlog_26100102_세션.md";
const card = (src: string): string => `__llm-wiki/cards/${src}.card.md`;

let root = "";
const put = (rel: string, data: string | Buffer): void => {
  const p = path.join(root, rel);
  fs.mkdirSync(path.dirname(p), { recursive: true });
  fs.writeFileSync(p, data);
};
const read = (rel: string): string => fs.readFileSync(path.join(root, rel), "utf8");
const exists = (rel: string): boolean => fs.existsSync(path.join(root, rel));
const snapshot = (dir: string): Record<string, string> => {
  const out: Record<string, string> = {};
  const walk = (d: string): void => {
    for (const e of fs.readdirSync(path.join(root, d), { withFileTypes: true })) {
      const rel = path.posix.join(d, e.name);
      if (e.isDirectory()) walk(rel);
      else out[rel] = fs.readFileSync(path.join(root, rel)).toString("base64");
    }
  };
  if (exists(dir)) walk(dir);
  return out;
};

const PLAN = `---
title: 멀티턴 기본값 전환 계획
document_type: plan
created: 2026-10-01
plan: plan_26093001_이전계획
---
# 멀티턴 기본값 전환

## 배경
멀티턴 RAG는 기본 OFF였다.

## 결정
커밋 기본 workflow를 멀티턴 ON으로 바꾼다.
gemini-embedding-2 임베딩 차원은 768로 둔다.
`;
const DEVLOG = `# 세션 기록

## 결과
임베딩 output_dimensionality 768 적용 완료.
`;
const BADNAME = `---
title: "깨진" 제목
---
본문
`;

beforeEach(() => {
  root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "wiki-desk-cmd-")));
  put(PLAN_REL, PLAN);
  put(DEVLOG_REL, DEVLOG);
  put("docs/misc/notes.md", BADNAME);
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

const init = (): void => { initWiki(root, CONTRACT, { apply: true, now: NOW }); };
const synced = (): void => { init(); syncWiki(root, { apply: true, now: NOW }); };

describe("init", () => {
  test("기본은 계획만 출력하고 아무것도 쓰지 않는다", () => {
    const r = initWiki(root, CONTRACT, { apply: false, now: NOW });
    assert.equal(r.applied, false);
    assert.ok(r.writes.includes("__llm-wiki/contract.json"));
    assert.equal(exists("__llm-wiki"), false);
  });
  test("--apply는 계약·receipt·캐시 제외 .gitignore·index·log를 만든다", () => {
    init();
    assert.deepEqual(JSON.parse(read("__llm-wiki/contract.json")), JSON.parse(fs.readFileSync(CONTRACT, "utf8")));
    assert.match(read("__llm-wiki/.gitignore"), /^\.cache\/$/m);
    assert.ok(exists("__llm-wiki/receipt.json"), "receipt는 추적 대상(캐시 밖)");
    assert.ok(exists("__llm-wiki/index.md") && exists("__llm-wiki/log.md"));
    assert.match(read("__llm-wiki/index.md"), /^okf_version: "0\.3"$/m);
  });
  test("--apply는 기본 glossary.json(auto_extract 켬)을 만들고 receipt에 소유를 기록한다", () => {
    init();
    assert.deepEqual(JSON.parse(read("__llm-wiki/glossary.json")), { schema_version: 1, auto_extract: true, manual: [] });
    assert.ok(Object.hasOwn(JSON.parse(read("__llm-wiki/receipt.json")).files, "__llm-wiki/glossary.json"));
  });
  test("기존 위키가 있으면 거부한다(덮어쓰기 없음)", () => {
    init();
    assert.throws(() => initWiki(root, CONTRACT, { apply: true, now: NOW }), /이미 존재/);
  });
  test("다른 리터럴의 위키(__llm_wiki)가 있어도 거부한다", () => {
    put("__llm_wiki/contract.json", "{}");
    assert.throws(() => initWiki(root, CONTRACT, { apply: true, now: NOW }), /이미 존재/);
    assert.equal(exists("__llm-wiki"), false);
  });
});

describe("sync", () => {
  test("계획은 쓰기 0, 적용은 원문당 카드 1개를 만들고 원문은 불변", () => {
    init();
    const before = snapshot("docs");
    const wikiBefore = snapshot("__llm-wiki");
    const plan = syncWiki(root, { apply: false, now: NOW });
    assert.equal(plan.applied, false);
    assert.equal(plan.created.length, 3);
    assert.deepEqual(snapshot("__llm-wiki"), wikiBefore);
    const r = syncWiki(root, { apply: true, now: NOW });
    assert.equal(r.applied, true);
    assert.deepEqual(snapshot("docs"), before);
    const c = read(card(PLAN_REL));
    assert.match(c, /^type: plan$/m);
    assert.match(c, /^resource: docs\/plan\/plan_26100101_멀티턴_전환\.md$/m);
    assert.match(c, /^description: null$/m); // 원문에 description 없음 → 생성하지 않는다
  });
  test("변경 없는 재실행은 고정점(쓰기 0, generated.at 유지)", () => {
    synced();
    const wiki = snapshot("__llm-wiki");
    const r = syncWiki(root, { apply: true, now: LATER });
    assert.equal(r.created.length + r.updated.length + r.archived.length, 0);
    assert.deepEqual(snapshot("__llm-wiki"), wiki);
  });
  test("파일명 규칙 위반·frontmatter 파싱 불가는 needs_review로 표면화", () => {
    init();
    const r = syncWiki(root, { apply: true, now: NOW });
    assert.deepEqual(r.needs_review, ["docs/misc/notes.md"]);
    const c = read(card("docs/misc/notes.md"));
    assert.match(c, /^needs_review: true$/m);
    assert.match(c, /파일명 규칙 위반/);
    assert.match(c, /frontmatter 파싱 불가/);
  });
  test("frontmatter 닫힘 누락은 명령을 멈추지 않고 needs_review", () => {
    put("docs/plan/plan_26100105_닫힘없음.md", "---\ntitle: x\n본문\n");
    init();
    const r = syncWiki(root, { apply: true, now: NOW });
    assert.ok(r.needs_review.includes("docs/plan/plan_26100105_닫힘없음.md"));
    assert.match(read(card("docs/plan/plan_26100105_닫힘없음.md")), /닫힘/);
  });
  test("UTF-8이 아닌 원문은 needs_review, 해시는 원 바이트 기준이라 check·query·sync가 일치", () => {
    put("docs/plan/plan_26100106_인코딩.md", Buffer.from([0x23, 0x20, 0xb0, 0xa1, 0x0a])); // "# " + CP949 '가'
    init();
    const r = syncWiki(root, { apply: true, now: NOW });
    assert.ok(r.needs_review.includes("docs/plan/plan_26100106_인코딩.md"));
    assert.match(read(card("docs/plan/plan_26100106_인코딩.md")), /UTF-8/);
    assert.equal(syncWiki(root, { apply: true, now: LATER }).updated.length, 0);
    assert.deepEqual(checkWiki(root).issues, []);
    assert.deepEqual(queryWiki(root, ["멀티턴"]).stale, []);
  });
  test("원문이 바뀌면 해당 카드만 갱신하고 log에 기록한다", () => {
    synced();
    put(DEVLOG_REL, DEVLOG + "\n추가 줄\n");
    const r = syncWiki(root, { apply: true, now: LATER });
    assert.deepEqual(r.updated, [DEVLOG_REL]);
    assert.match(read("__llm-wiki/log.md"), /^## 2026-10-15$/m);
  });
  test("예약 파일명 원문(index.md·log.md)도 카드는 concept 이름을 쓴다 — check 통과", () => {
    put("docs/index.md", "---\ntitle: 홈\n---\n# 홈\n");
    put("docs/sub/log.md", "# 기록\n");
    synced();
    assert.ok(exists(card("docs/index.md")) && exists(card("docs/sub/log.md")));
    assert.deepEqual(checkWiki(root).issues, []);
  });
  test("대문자·다른 접미사 원문도 멱등(재생성 반복 없음)", () => {
    const c = JSON.parse(fs.readFileSync(CONTRACT, "utf8"));
    c.source_suffixes = [".md", ".txt"];
    const alt = path.join(root, "alt-contract.json");
    fs.writeFileSync(alt, JSON.stringify(c));
    put("docs/UP.MD", "# 대문자\n");
    put("docs/note.txt", "메모\n");
    initWiki(root, alt, { apply: true, now: NOW });
    syncWiki(root, { apply: true, now: NOW });
    const again = syncWiki(root, { apply: false, now: LATER });
    assert.equal(again.created.length + again.updated.length, 0);
    fs.rmSync(path.join(root, "docs/note.txt"));
    assert.deepEqual(syncWiki(root, { apply: false, now: LATER }).orphans_blocked, ["docs/note.txt"]);
  });

  describe("사용자 수정 보호", () => {
    test("사람이 고친 카드(본문 메모·verified 키)는 덮어쓰지 않고 protected로 보고", () => {
      synced();
      const edited = read(card(PLAN_REL)).replace(/^---\n/, "---\nverified:\n  by: \"human:ash\"\n  at: \"2026-10-14T09:00:00+09:00\"\n") + "\n사용자 메모\n";
      put(card(PLAN_REL), edited);
      put(PLAN_REL, PLAN + "\n원문 변경\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.protected, [card(PLAN_REL)]);
      assert.equal(read(card(PLAN_REL)), edited);
      assert.ok(!r.updated.includes(PLAN_REL));
    });
    test("도구 형식 그대로 사람 키(reviewed_by)만 추가한 카드는 원문 변경 시 갱신되고 키는 보존, remove는 지우지 않는다", () => {
      synced();
      const withKey = read(card(PLAN_REL)).replace(/^---\n/, "---\nreviewed_by: kim\n");
      put(card(PLAN_REL), withKey);
      put(PLAN_REL, PLAN + "\n원문 변경\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.protected, []);
      assert.deepEqual(r.updated, [PLAN_REL]);
      const after = read(card(PLAN_REL));
      assert.match(after, /^reviewed_by: kim$/m);
      assert.deepEqual(checkWiki(root).issues, []); // stale 해소
      assert.equal(syncWiki(root, { apply: true, now: LATER }).writes.length, 0); // 고정점
      // 원문이 그대로면 사람 키를 더한 것만으로 재기록하지 않는다(키 위치가 달라도)
      const top = read(card(DEVLOG_REL)).replace(/^---\n/, "---\nverified_by: \"human:kim\"\n");
      put(card(DEVLOG_REL), top);
      assert.equal(syncWiki(root, { apply: true, now: LATER }).updated.length, 0);
      assert.equal(read(card(DEVLOG_REL)), top);
      removeWiki(root, { apply: true });
      assert.match(read(card(PLAN_REL)), /^reviewed_by: kim$/m);
    });
    test("사람 확인(verified)이 있는 카드는 원문이 바뀌어도 확인을 새 내용에 옮기지 않는다 — reverify로 보고", () => {
      synced();
      const attested = read(card(PLAN_REL)).replace(/^---\n/, "---\nverified:\n  by: human:ash\n  at: \"2026-10-14T09:00:00+09:00\"\n");
      put(card(PLAN_REL), attested);
      put(PLAN_REL, PLAN + "\n결정 뒤집힘\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.reverify, [PLAN_REL]);
      assert.ok(!r.updated.includes(PLAN_REL));
      assert.equal(read(card(PLAN_REL)), attested);
      assert.ok(checkWiki(root).issues.some((i) => i.code === "card.stale" && i.path === PLAN_REL));
    });
    for (const [name, line] of [
      ["따옴표가 섞인 plain 값 뒤 주석", "reviewer: kim's check # 근거: 3절 표 대조 완료 '중요'"],
      ["인치 표기 뒤 주석", "screen: 27\" monitor # 메모: 표는 \"부록 B\" 참조"],
      ["도구 형식과 다른 따옴표", "reviewed_by: \"kim\""],
      ["카드 본문 제목과 같은 주석 줄", "# 멀티턴 기본값 전환 계획\nreviewed_by: kim"],
    ] as const) {
      test(`사람 키가 도구 형식으로 다시 쓸 수 없는 모양이면 보호(${name})`, () => {
        synced();
        const edited = read(card(PLAN_REL)).replace(/\n---\n/, `\n${line}\n---\n`);
        put(card(PLAN_REL), edited);
        put(PLAN_REL, PLAN + "\n원문 변경\n");
        const r = syncWiki(root, { apply: true, now: LATER });
        assert.ok(r.protected.includes(card(PLAN_REL)));
        assert.equal(read(card(PLAN_REL)), edited);
      });
    }
    for (const sourceChanged of [false, true]) {
      test(`사람 키를 더하면서 도구 키(description)도 고친 카드는 보호(원문 변경 ${sourceChanged})`, () => {
        synced();
        const edited = read(card(PLAN_REL))
          // 도구 출력 형식 그대로(따옴표 없이) 고쳐야 무손실 검사를 통과해 pureSha 가드까지 도달한다
          .replace(/^description: null$/m, "description: 사람 설명")
          .replace(/^---\n/, "---\nreviewed_by: kim\n");
        put(card(PLAN_REL), edited);
        if (sourceChanged) put(PLAN_REL, PLAN + "\n원문 변경\n");
        const r = syncWiki(root, { apply: true, now: LATER });
        assert.ok(r.protected.includes(card(PLAN_REL)));
        assert.ok(!r.updated.includes(PLAN_REL));
        assert.equal(read(card(PLAN_REL)), edited);
      });
    }
    test("사람이 frontmatter에 YAML 주석을 남긴 카드는 사람 글로 보고 보호한다(주석 유실 방지)", () => {
      synced();
      const withComment = read(card(PLAN_REL)).replace(/^---\n/, "---\nverified:\n  by: \"human:ash\" # 확인 메모\n  at: \"2026-10-14T09:00:00+09:00\"\n");
      put(card(PLAN_REL), withComment);
      put(PLAN_REL, PLAN + "\n원문 변경\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.protected, [card(PLAN_REL)]);
      assert.equal(read(card(PLAN_REL)), withComment);
    });
    test("remove 뒤에도 사람 키 카드는 소유 기록이 남아 원문 변경 시 계속 갱신된다", () => {
      synced();
      put(card(PLAN_REL), read(card(PLAN_REL)).replace(/^---\n/, "---\nreviewed_by: kim\n"));
      removeWiki(root, { apply: true });
      assert.ok(exists(card(PLAN_REL)));
      put(PLAN_REL, PLAN + "\n원문 변경\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.protected, []);
      assert.ok(r.updated.includes(PLAN_REL));
      assert.match(read(card(PLAN_REL)), /^reviewed_by: kim$/m);
    });
    test("frontmatter의 넘치는 실수(1e999)도 sync를 멈추지 않는다", () => {
      put("docs/plan/plan_26100110_큰수.md", "---\nversion: 1e999\n---\n# 큰수\n");
      init();
      const r = syncWiki(root, { apply: true, now: NOW });
      assert.ok(r.created.includes("docs/plan/plan_26100110_큰수.md"));
      assert.match(read(card("docs/plan/plan_26100110_큰수.md")), /1e999/);
    });
    test("사람이 고친 index.md도 보존하고 remove가 지우지 않는다", () => {
      synced();
      put("__llm-wiki/index.md", read("__llm-wiki/index.md") + "\n사용자 추가 섹션\n");
      put("docs/plan/plan_26100107_신규.md", "# 신규\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.ok(r.protected.includes("__llm-wiki/index.md"));
      assert.match(read("__llm-wiki/index.md"), /사용자 추가 섹션/);
      removeWiki(root, { apply: true });
      assert.match(read("__llm-wiki/index.md"), /사용자 추가 섹션/);
    });
    test("루트 index.md에 번들 메타(title·description·license·x-*)만 추가하면 메타를 보존하며 본문을 갱신하고 remove 뒤에도 유지한다", () => {
      synced();
      const withMeta = read("__llm-wiki/index.md").replace(
        /^---\n/,
        "---\ntitle: 내 위키\ndescription: 프로젝트 포인터 위키\nlicense: MIT\nx-team: core\n",
      );
      put("__llm-wiki/index.md", withMeta);
      put("docs/plan/plan_26100107_신규.md", "# 신규\n");
      const r = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r.protected, []);
      const after = read("__llm-wiki/index.md");
      assert.match(after, /^title: 내 위키$/m);
      assert.match(after, /^license: MIT$/m);
      assert.match(after, /^x-team: core$/m);
      assert.match(after, /plan_26100107_신규\.md/);
      assert.equal(syncWiki(root, { apply: true, now: LATER }).writes.length, 0);
      removeWiki(root, { apply: true });
      assert.ok(exists("__llm-wiki/index.md"));
      put("docs/plan/plan_26100108_추가.md", "# 추가\n");
      const r2 = syncWiki(root, { apply: true, now: LATER });
      assert.deepEqual(r2.protected, []);
      const after2 = read("__llm-wiki/index.md");
      assert.match(after2, /^title: 내 위키$/m);
      assert.match(after2, /plan_26100108_추가\.md/);
    });
    test("receipt가 없으면 sync 적용을 거부한다(소유 근거 없음)", () => {
      synced();
      fs.rmSync(path.join(root, "__llm-wiki/receipt.json"));
      assert.throws(() => syncWiki(root, { apply: true, now: LATER }), /receipt/);
    });
  });

  describe("고아 조정", () => {
    const orphaned = (): void => { synced(); fs.rmSync(path.join(root, DEVLOG_REL)); };
    test("고아가 있으면 적용 거부 — 신규 원문 카드도 만들지 않는다(쓰기 0)", () => {
      orphaned();
      put("docs/plan/plan_26100108_새것.md", "# 새것\n");
      const wiki = snapshot("__llm-wiki");
      assert.deepEqual(syncWiki(root, { apply: false, now: LATER }).orphans_blocked, [DEVLOG_REL]);
      assert.throws(() => syncWiki(root, { apply: true, now: LATER }), /고아/);
      assert.deepEqual(snapshot("__llm-wiki"), wiki);
    });
    test("명시 수용 시 archive로 바이트 보존 이동", () => {
      orphaned();
      const before = read(card(DEVLOG_REL));
      const r = syncWiki(root, { apply: true, now: LATER, acceptRemoved: [DEVLOG_REL] });
      assert.deepEqual(r.archived, [DEVLOG_REL]);
      assert.equal(exists(card(DEVLOG_REL)), false);
      assert.equal(read(`__llm-wiki/archive/${DEVLOG_REL}.card.md`), before);
    });
    test("relocate는 옛 카드를 보존 이동하고 새 경로 카드를 만들며 log에 이동을 기록", () => {
      synced();
      const neu = "docs/devlog/devlog_26100103_세션.md";
      fs.renameSync(path.join(root, DEVLOG_REL), path.join(root, neu));
      const r = syncWiki(root, { apply: true, now: LATER, relocate: [[DEVLOG_REL, neu]] });
      assert.deepEqual(r.archived, [DEVLOG_REL]);
      assert.ok(r.created.includes(neu));
      assert.match(read("__llm-wiki/log.md"), /devlog_26100102_세션\.md → docs\/devlog\/devlog_26100103_세션\.md/);
    });
    const rejects: [string, () => Parameters<typeof syncWiki>[1], RegExp][] = [
      ["고아가 아닌 수용 지정", () => ({ apply: true, now: LATER, acceptRemoved: [PLAN_REL] }), /고아가 아님/],
      ["수용 지정 중복", () => ({ apply: true, now: LATER, acceptRemoved: [DEVLOG_REL, DEVLOG_REL] }), /중복/],
      ["accept와 relocate에 같은 경로", () => ({ apply: true, now: LATER, acceptRemoved: [DEVLOG_REL], relocate: [[DEVLOG_REL, PLAN_REL]] }), /중복/],
      ["relocate 목적지가 원문 범위 밖", () => ({ apply: true, now: LATER, relocate: [[DEVLOG_REL, "docs/none.md"]] }), /원문 범위/],
      ["안전하지 않은 경로", () => ({ apply: true, now: LATER, acceptRemoved: ["../x.md"] }), /경로/],
    ];
    for (const [name, opts, msg] of rejects) {
      test(`거부: ${name} — 위키 불변`, () => {
        orphaned();
        const wiki = snapshot("__llm-wiki");
        assert.throws(() => syncWiki(root, opts()), msg);
        assert.deepEqual(snapshot("__llm-wiki"), wiki);
      });
    }
    test("거부: archive 위치에 이미 파일이 있으면 덮어쓰지 않는다", () => {
      orphaned();
      put(`__llm-wiki/archive/${DEVLOG_REL}.card.md`, "이전 보존본\n");
      assert.throws(() => syncWiki(root, { apply: true, now: LATER, acceptRemoved: [DEVLOG_REL] }), /보존 위치/);
      assert.equal(read(`__llm-wiki/archive/${DEVLOG_REL}.card.md`), "이전 보존본\n");
    });
  });
});

describe("query·read·tree", () => {
  test("질의는 path:L-L span을 돌려주고, 변형 질의(OR)를 받는다", () => {
    synced();
    const r = queryWiki(root, ["임베딩 차원", "output_dimensionality"]);
    const paths = r.results.map((x) => x.path);
    assert.ok(paths.includes(PLAN_REL));
    assert.ok(paths.includes(DEVLOG_REL));
    const planHit = r.results.find((x) => x.path === PLAN_REL)!;
    assert.match(planHit.spans[0].ref, /^docs\/plan\/plan_26100101_멀티턴_전환\.md:\d+-\d+$/);
    assert.match(readRef(root, planHit.spans[0].ref).text, /임베딩 차원/);
    assert.equal(planHit.spans[0].heading_path.at(-1), "결정");
  });
  test("출력 키 계약과 query_tokens·unmatched_tokens", () => {
    synced();
    const r = queryWiki(root, ["멀티턴 zzqqxx"]);
    assert.deepEqual(Object.keys(r).sort(), [
      "corpus", "elapsed_ms", "expanded_terms", "index_cache_reset", "index_rebuilt", "invalid_cards", "missing_cards",
      "query_tokens", "related", "results", "stale", "terms", "unmatched_tokens",
    ]);
    assert.ok(r.unmatched_tokens.includes("zzqqxx"));
    assert.deepEqual(Object.keys(r.results[0]).sort(), ["authority_rank", "lines_total", "match_lines", "path", "score", "spans", "title"]);
  });
  test("색인 가능한 토큰이 없는 질의는 거부(빈 결과와 구분)", () => {
    synced();
    assert.throws(() => queryWiki(root, ["a", "#"]), /토큰/);
  });
  test("--limit이 result_limit보다 커도 그 수만큼 돌려준다", () => {
    init();
    for (let i = 0; i < 13; i++) put(`docs/plan/plan_261001${String(i).padStart(2, "0")}_공통${i}.md`, `# 공통어휘 ${i}\n`);
    syncWiki(root, { apply: true, now: NOW });
    assert.equal(queryWiki(root, ["공통어휘"]).results.length, 10); // fixture result_limit
    assert.equal(queryWiki(root, ["공통어휘"], 13).results.length, 13);
  });
  test("frontmatter에만 있는 관례 값(source_meta·source_meta_unknown)도 검색된다", () => {
    put("docs/plan/plan_26100109_메타.md", "---\ntitle: 메타\nouroboros_seed_id: seed_b061f7a39e47\ntags: [zebraword]\n---\n# 본문\n내용\n");
    synced();
    assert.equal(queryWiki(root, ["seed_b061f7a39e47"]).results[0].path, "docs/plan/plan_26100109_메타.md");
    assert.equal(queryWiki(root, ["zebraword"]).results[0].path, "docs/plan/plan_26100109_메타.md");
  });
  test("질의는 카드를 쓰지 않고, 파생 캐시만 cache_dir에 만든다", () => {
    synced();
    const cards = snapshot("__llm-wiki/cards");
    queryWiki(root, ["멀티턴"]);
    assert.deepEqual(snapshot("__llm-wiki/cards"), cards);
    assert.ok(exists("__llm-wiki/.cache/index.json"));
  });
  test("원문이 카드보다 새로우면 stale 목록에 표시한다", () => {
    synced();
    put(PLAN_REL, PLAN + "\n멀티턴 추가 메모\n");
    assert.ok(queryWiki(root, ["멀티턴"]).stale.includes(PLAN_REL));
  });
  test("손상 카드는 질의를 멈추지 않고 invalid_cards로 보고", () => {
    synced();
    put(card(PLAN_REL), read(card(PLAN_REL)).replace(/^type: plan\n/m, ""));
    const r = queryWiki(root, ["멀티턴"]);
    assert.ok(r.invalid_cards.includes(PLAN_REL));
    assert.ok(r.results.some((x) => x.path === PLAN_REL)); // 원문 검색은 계속된다
  });
  test("read는 원문 범위만 허용한다(범위 밖·원문 외 경로 거부)", () => {
    init();
    assert.match(readRef(root, `${DEVLOG_REL}:3-4`).text, /^## 결과/);
    assert.throws(() => readRef(root, `${DEVLOG_REL}:3-99`), /범위/);
    assert.throws(() => readRef(root, "__llm-wiki/contract.json:1-2"), /원문 범위 밖/);
  });
  test("tree는 헤딩 줄범위를 돌려준다", () => {
    init();
    const titles = JSON.stringify(treeOf(root, PLAN_REL));
    assert.match(titles, /"배경"/);
    assert.match(titles, /"결정"/);
  });
});

describe("P1a 더 읽을 곳 안내(lines_total·section·match_lines)", () => {
  const LONG_REL = "docs/plan/plan_26100106_긴문서.md";
  const LONG = ["# 긴 문서", "", "## 배경", "서문 문단이다.", "", "## 설정", "임베딩 차원은 768로 둔다.", "", "다른 문단.", "",
    "## 부록", "부록에서 임베딩 차원을 다시 적는다.", "", "임베딩 차원 표기는 같다.", ""].join("\n");
  const withContract = (mutate: (c: Record<string, any>) => void): void => {
    const c = JSON.parse(fs.readFileSync(CONTRACT, "utf8"));
    mutate(c);
    const alt = path.join(root, "alt-contract.json");
    fs.writeFileSync(alt, JSON.stringify(c));
    initWiki(root, alt, { apply: true, now: NOW });
    syncWiki(root, { apply: true, now: NOW });
  };
  test("결과마다 문서 총 줄 수, 구간마다 소속 절(제목·시작·끝)", () => {
    put(LONG_REL, LONG);
    synced();
    const hit = queryWiki(root, ["임베딩 차원"]).results.find((x) => x.path === LONG_REL)!;
    assert.equal(hit.lines_total, LONG.split("\n").length);
    const tree = treeOf(root, LONG_REL);
    for (const sp of hit.spans) {
      assert.ok(sp.section.start <= sp.start && sp.end <= sp.section.end, JSON.stringify(sp));
      const flat = (ns: typeof tree): typeof tree => ns.flatMap((n) => [n, ...flat(n.children)]);
      assert.ok(flat(tree).some((n) => n.title === sp.section.heading && n.start === sp.section.start && n.end === sp.section.end));
    }
  });
  test("match_lines: 구간 밖에서 질의어가 나온 줄을 인용 가능한 ref(path:N-N)로, 줄 순서대로 최대 match_lines_max개", () => {
    put(LONG_REL, LONG);
    withContract((c) => { c.search.spans_per_result = 1; c.search.match_lines_max = 10; });
    const hit = queryWiki(root, ["임베딩 차원"]).results.find((x) => x.path === LONG_REL)!;
    const inSpan = (n: number): boolean => hit.spans.some((sp) => sp.start <= n && n <= sp.end);
    assert.ok(hit.match_lines.length > 0);
    const lines = hit.match_lines.map((ref) => {
      const m = /^(.+):(\d+)-(\d+)$/.exec(ref)!;
      assert.equal(m[1], LONG_REL);
      assert.equal(m[2], m[3], "한 줄도 시작-끝 형식");
      return Number(m[2]);
    });
    assert.deepEqual(lines, [...lines].sort((a, b) => a - b));
    for (const [i, n] of lines.entries()) {
      assert.equal(inSpan(n), false);
      assert.match(LONG.split("\n")[n - 1], /임베딩|차원/);
      assert.equal(readRef(root, hit.match_lines[i]).text, LONG.split("\n")[n - 1], "ref 그대로 read 가능");
    }
  });
  test("match_lines_max는 개수를 자르고, 0이면 빈 목록이다(knob 거동)", () => {
    put(LONG_REL, LONG);
    withContract((c) => { c.search.spans_per_result = 1; c.search.match_lines_max = 1; });
    assert.equal(queryWiki(root, ["임베딩 차원"]).results.find((x) => x.path === LONG_REL)!.match_lines.length, 1);
    fs.rmSync(path.join(root, "__llm-wiki"), { recursive: true });
    withContract((c) => { c.search.spans_per_result = 1; c.search.match_lines_max = 0; });
    assert.deepEqual(queryWiki(root, ["임베딩 차원"]).results.find((x) => x.path === LONG_REL)!.match_lines, []);
  });
});

describe("P2 관련·이후 문서 칸(related)", () => {
  const OLD = "docs/plan/plan_26100107_설정.md";
  const NEW = "docs/devlog/devlog_26100209_설정교체.md";
  const REQ = "docs/request/request_26100108_검토.md";
  beforeEach(() => {
    put(OLD, "# 설정\n`persist_dir` 값은 data/faiss 로 둔다.\n");
    put(NEW, "# 교체\npersist_dir 는 쓰이지 않아 index_cache 로 대체했다.\n");
    put(REQ, "# 검토\nplan_26100107 을 검토해 달라.\n");
  });
  test("결과 구간의 식별자를 다룬 이후 문서와 피참조 문서를 이유와 함께 알려 준다", () => {
    synced();
    const r = queryWiki(root, ["persist_dir data faiss 둔다"], 1);
    assert.equal(r.results[0].path, OLD);
    const by = new Map(r.related.map((x) => [x.path, x]));
    assert.equal(by.get(NEW)?.reason, "later_same_identifier");
    assert.deepEqual(by.get(NEW)?.shared, ["persist_dir"]);
    assert.equal(by.get(NEW)?.date, "26100209");
    assert.equal(by.get(REQ)?.reason, "referred_by");
    assert.equal(by.get(NEW)?.via, OLD);
  });
  test("related_max는 칸 크기를 정하고(0이면 빈 칸), 결과 순위는 바꾸지 않는다(knob 거동)", () => {
    const run = (n: number) => {
      const c = JSON.parse(fs.readFileSync(CONTRACT, "utf8"));
      c.search.related_max = n;
      const alt = path.join(root, `alt-${n}.json`);
      fs.writeFileSync(alt, JSON.stringify(c));
      fs.rmSync(path.join(root, "__llm-wiki"), { recursive: true, force: true });
      initWiki(root, alt, { apply: true, now: NOW });
      syncWiki(root, { apply: true, now: NOW });
      return queryWiki(root, ["persist_dir data faiss 둔다"], 1);
    };
    const off = run(0);
    const one = run(1);
    const five = run(5);
    assert.deepEqual(off.related, []);
    assert.equal(one.related.length, 1);
    assert.ok(five.related.length >= 2);
    assert.deepEqual(off.results.map((x) => x.path), five.results.map((x) => x.path));
  });
});

describe("query --with-text", () => {
  test("플래그가 없으면 span 키는 기존 그대로(text 없음)", () => {
    synced();
    for (const r of queryWiki(root, ["임베딩 차원"]).results) {
      for (const s of r.spans) assert.deepEqual(Object.keys(s).sort(), ["end", "heading_path", "ref", "section", "start"]);
    }
  });
  test("켜면 각 span에 read와 같은 원문 text가 붙고, 구간은 span_max_lines 이하다", () => {
    synced();
    const r = queryWiki(root, ["임베딩 차원", "output_dimensionality"], undefined, { withText: true });
    assert.ok(r.results.length > 0);
    for (const hit of r.results) {
      for (const s of hit.spans) {
        assert.equal(s.text, readRef(root, s.ref).text);
        assert.ok(s.end - s.start + 1 <= 40); // fixture span_max_lines
      }
    }
  });
});

describe("glossary.json 질의 확장", () => {
  const GLOSSARY = "__llm-wiki/glossary.json";
  const glossary = (auto: boolean, manual: string[][]): void =>
    put(GLOSSARY, JSON.stringify({ schema_version: 1, auto_extract: auto, manual }));
  const paths = (r: ReturnType<typeof queryWiki>): string[] => r.results.map((x) => x.path);
  beforeEach(() => {
    put("docs/plan/plan_26100103_분석기.md", "# 분석\n형태소 분석기는 쓰지 않는다.\n");
    put("docs/plan/plan_26100104_정의.md", "# 정의\n토크나이저(tokenizer)는 음절 bigram이다.\n");
    put("docs/plan/plan_26100105_메모.md", "# 메모\n토크나이저 교체를 검토했다.\n");
  });
  test("파일이 없으면 확장하지 않고 출력 키도 그대로다", () => {
    synced();
    fs.rmSync(path.join(root, GLOSSARY));
    const r = queryWiki(root, ["morphological analyzer"]);
    assert.equal("expanded_terms" in r, false);
    assert.equal(paths(r).includes("docs/plan/plan_26100103_분석기.md"), false);
  });
  test("수동 묶음으로 다른 표기의 문서를 찾고 expanded_terms를 보고한다", () => {
    synced();
    glossary(false, [["형태소 분석기", "morphological analyzer"]]);
    const r = queryWiki(root, ["morphological analyzer"]);
    assert.deepEqual(r.expanded_terms, ["형태소 분석기"]);
    assert.ok(paths(r).includes("docs/plan/plan_26100103_분석기.md"));
  });
  test("auto_extract는 말뭉치의 괄호 병기 쌍으로 확장한다(끄면 확장 없음)", () => {
    synced();
    glossary(false, []);
    assert.equal(paths(queryWiki(root, ["tokenizer"])).includes("docs/plan/plan_26100105_메모.md"), false);
    glossary(true, []);
    const r = queryWiki(root, ["tokenizer"]);
    assert.deepEqual(r.expanded_terms, ["토크나이저"]);
    assert.ok(paths(r).includes("docs/plan/plan_26100105_메모.md"));
  });
  test("형식이 틀린 glossary.json은 질의를 거부한다(fail-fast)", () => {
    synced();
    put(GLOSSARY, "{broken");
    assert.throws(() => queryWiki(root, ["멀티턴"]), /glossary/);
  });
});

describe("check·status", () => {
  test("동기화 직후 OKF 위반 0·누락/고아/stale 0", () => {
    synced();
    const r = checkWiki(root);
    assert.deepEqual(r.issues, []);
    assert.equal(r.ok, true);
    assert.equal(r.counts.needs_review, 1);
  });
  test("누락·stale·고아를 각각 보고한다", () => {
    synced();
    put("docs/plan/plan_26100104_신규.md", "# 신규\n");
    put(PLAN_REL, PLAN + "\n변경\n");
    fs.rmSync(path.join(root, DEVLOG_REL));
    const codes = checkWiki(root).issues.map((i) => `${i.code} ${i.path}`).sort();
    assert.deepEqual(codes, [
      `card.missing docs/plan/plan_26100104_신규.md`,
      `card.orphan ${DEVLOG_REL}`,
      `card.stale ${PLAN_REL}`,
    ]);
  });
  test("손상 카드는 card.invalid로 보고하고 검사를 계속한다", () => {
    synced();
    put(card(PLAN_REL), read(card(PLAN_REL)).replace(/^needs_review: false$/m, "needs_review: maybe"));
    put("docs/plan/plan_26100104_신규.md", "# 신규\n");
    const codes = checkWiki(root).issues.map((i) => i.code).sort();
    assert.ok(codes.includes("card.invalid"));
    assert.ok(codes.includes("card.missing"));
  });
  test("카드 디렉터리의 규칙 밖 파일은 card.unrecognized", () => {
    synced();
    put("__llm-wiki/cards/docs/mine.md", "---\ntype: note\n---\n# 내 메모\n");
    assert.ok(checkWiki(root).issues.some((i) => i.code === "card.unrecognized"));
  });
  test("stale_after 만료 카드는 checkWiki가 okf.stale_after_expired로 보고한다", () => {
    synced();
    put(card(PLAN_REL), read(card(PLAN_REL)).replace(/^---\n/, "---\nstale_after: 2026-10-15\n"));
    assert.deepEqual(checkWiki(root, { now: "2026-10-14T23:59:59Z" }).issues, []);
    const expired = checkWiki(root, { now: "2026-10-15T00:00:00Z" });
    assert.equal(expired.ok, false);
    assert.ok(expired.issues.some((i) => i.code === "okf.stale_after_expired" && i.path === card(PLAN_REL)));
  });
  test("status는 카드·원문 수를 요약한다", () => {
    synced();
    const s = statusWiki(root);
    assert.equal(s.sources, 3);
    assert.equal(s.cards, 3);
  });
});

describe("remove", () => {
  test("기본은 계획만(쓰기 0), 적용은 소유·미변경 생성물과 캐시만 지우고 계약·수정 카드·사용자 파일·원문 보존", () => {
    synced();
    queryWiki(root, ["멀티턴"]);
    fs.appendFileSync(path.join(root, card(PLAN_REL)), "\n사용자 메모\n");
    put("__llm-wiki/cards/notes/mine.md", "내 파일\n");
    const before = snapshot("docs");
    const wiki = snapshot("__llm-wiki");
    const plan = removeWiki(root, { apply: false });
    assert.equal(plan.applied, false);
    assert.ok(plan.preserved.includes(card(PLAN_REL)));
    assert.deepEqual(snapshot("__llm-wiki"), wiki);
    removeWiki(root, { apply: true });
    assert.ok(exists("__llm-wiki/contract.json"));
    assert.ok(exists(card(PLAN_REL)));
    assert.ok(exists("__llm-wiki/cards/notes/mine.md"));
    assert.equal(exists(card(DEVLOG_REL)), false);
    assert.equal(exists("__llm-wiki/.cache"), false);
    assert.deepEqual(snapshot("docs"), before);
  });
  for (const [name, forged] of [["원문 경로", PLAN_REL], ["루트 밖 경로", "../outside.md"], ["위키 안이지만 해시 아님", "__llm-wiki/x.md"]] as const) {
    test(`receipt 위조(${name})는 입력 계약 거부 — 원문 불변`, () => {
      synced();
      const receipt = JSON.parse(read("__llm-wiki/receipt.json"));
      receipt.files[forged] = forged === "__llm-wiki/x.md" ? "not-a-hash" : "0".repeat(64);
      put("__llm-wiki/receipt.json", JSON.stringify(receipt));
      const before = snapshot("docs");
      assert.throws(() => removeWiki(root, { apply: true }), /receipt/);
      assert.deepEqual(snapshot("docs"), before);
    });
  }
  test("cache_dir에 하위 디렉터리가 있어도 제거가 멈추지 않는다", () => {
    synced();
    queryWiki(root, ["멀티턴"]);
    fs.mkdirSync(path.join(root, "__llm-wiki/.cache/sub"));
    removeWiki(root, { apply: true });
    assert.equal(exists(card(DEVLOG_REL)), false);
  });
});

describe("소유권 이동·제거 후 재동기화", () => {
  for (const mode of ["accept", "relocate"] as const) {
    test(`사람이 고친 고아 카드는 보존 이동(${mode}) 후에도 remove가 지우지 않는다`, () => {
      synced();
      fs.appendFileSync(path.join(root, card(DEVLOG_REL)), "\n사람이 쓴 메모\n");
      const neu = "docs/devlog/devlog_26100103_세션.md";
      if (mode === "accept") fs.rmSync(path.join(root, DEVLOG_REL));
      else fs.renameSync(path.join(root, DEVLOG_REL), path.join(root, neu));
      syncWiki(root, mode === "accept"
        ? { apply: true, now: LATER, acceptRemoved: [DEVLOG_REL] }
        : { apply: true, now: LATER, relocate: [[DEVLOG_REL, neu]] });
      const archived = `__llm-wiki/archive/${DEVLOG_REL}.card.md`;
      assert.ok(removeWiki(root, { apply: false }).preserved.includes(archived));
      removeWiki(root, { apply: true });
      assert.match(read(archived), /사람이 쓴 메모/);
    });
  }
  test("미수정 고아 카드의 보존본은 계속 소유물로 남아 remove가 지운다", () => {
    synced();
    fs.rmSync(path.join(root, DEVLOG_REL));
    syncWiki(root, { apply: true, now: LATER, acceptRemoved: [DEVLOG_REL] });
    removeWiki(root, { apply: true });
    assert.equal(exists(`__llm-wiki/archive/${DEVLOG_REL}.card.md`), false);
  });
  test("remove 뒤 sync --apply로 위키를 다시 채울 수 있다(사람 수정 카드는 protected)", () => {
    synced();
    fs.appendFileSync(path.join(root, card(PLAN_REL)), "\n사용자 메모\n");
    removeWiki(root, { apply: true });
    const r = syncWiki(root, { apply: true, now: LATER });
    assert.ok(r.protected.includes(card(PLAN_REL)));
    assert.ok(r.created.includes(DEVLOG_REL));
    assert.ok(exists("__llm-wiki/index.md") && exists("__llm-wiki/log.md"));
    assert.match(read("__llm-wiki/.gitignore"), /^\.cache\/$/m); // 캐시가 git에 드러나지 않게 재생성
    assert.ok(Object.hasOwn(JSON.parse(read("__llm-wiki/receipt.json")).files, "__llm-wiki/.gitignore"));
    assert.deepEqual(checkWiki(root).issues, []);
  });
  test("receipt 없음은 계획(dry-run)에서도 거부한다", () => {
    synced();
    fs.rmSync(path.join(root, "__llm-wiki/receipt.json"));
    assert.throws(() => syncWiki(root, { apply: false, now: LATER }), /receipt/);
    assert.throws(() => removeWiki(root, { apply: false }), /receipt/);
  });
});

describe("cli", () => {
  const run = (...args: string[]) => execFileSync(process.execPath, [CLI, ...args, "--root", root], { encoding: "utf8" });
  const runRaw = (...args: string[]) => spawnSync(process.execPath, [CLI, ...args, "--root", root], { encoding: "utf8" });
  test("JSON을 stdout으로, 오류는 exit≠0", () => {
    run("init", "--contract", CONTRACT, "--apply");
    run("sync", "--apply");
    const out = JSON.parse(run("query", "--terms", "멀티턴", "--terms", "multi-turn"));
    assert.ok(out.results.length > 0);
    assert.notEqual(runRaw("read", "nope.md:1-2").status, 0);
  });
  test("query --with-text는 span text를 출력하고, 없으면 text 키가 없다", () => {
    run("init", "--contract", CONTRACT, "--apply");
    run("sync", "--apply");
    const plain = JSON.parse(run("query", "--terms", "멀티턴"));
    assert.equal("text" in plain.results[0].spans[0], false);
    const withText = JSON.parse(run("query", "--terms", "멀티턴", "--with-text"));
    assert.equal(typeof withText.results[0].spans[0].text, "string");
  });
  test("sync는 --apply 없이 쓰지 않는다", () => {
    run("init", "--contract", CONTRACT, "--apply");
    run("sync");
    assert.equal(exists("__llm-wiki/cards"), false);
  });
  test("check는 문제가 있으면 JSON을 내고 exit 1", () => {
    run("init", "--contract", CONTRACT, "--apply");
    const r = runRaw("check");
    assert.equal(r.status, 1);
    assert.equal(JSON.parse(r.stdout).ok, false);
  });
  test("입력 계약 거부: 알 수 없는 명령·프로토타입 키·--relocate 형식·--limit", () => {
    run("init", "--contract", CONTRACT, "--apply");
    for (const args of [["nope"], ["toString"], ["constructor"], ["sync", "--relocate", "a"], ["query", "--terms", "x1", "--limit", "0"], ["query", "--terms", "x1", "--limit", "abc"]]) {
      assert.notEqual(runRaw(...args).status, 0, args.join(" "));
    }
  });
});

describe("icm-contract 구조 검사 및 guide 명령", () => {
  const GUIDE_REL = "docs/plan/doc_gen_guide.md";
  const setupContract = (mutate: (c: Record<string, any>) => void): void => {
    const c = JSON.parse(fs.readFileSync(CONTRACT, "utf8"));
    c.excluded_roots = [...(c.excluded_roots ?? []), GUIDE_REL];
    mutate(c);
    const alt = path.join(root, "icm-contract.json");
    fs.writeFileSync(alt, JSON.stringify(c));
    initWiki(root, alt, { apply: true, now: NOW });
  };

  test("sync: required_frontmatter(별칭 매칭·누락·공백)와 required_headings(코드 펜스 # 무시)를 needs_review로 표면화하고 원문 불변", () => {
    put(GUIDE_REL, "# 계획 작성 가이드\n");
    // PLAN은 별칭 `plan`(=related_plan)과 `title`, 헤딩 `배경`·`결정`을 모두 충족
    // 누락 문서는 공백 `owner`와 코드 펜스 안의 `## 결정`만 있어 둘 다 누락으로 잡혀야 한다
    const BAD_PLAN = "docs/plan/plan_26100109_누락.md";
    put(BAD_PLAN, [
      "---",
      "title: 누락 테스트",
      "owner: \"   \"",
      "---",
      "# 누락 테스트",
      "",
      "## 배경",
      "```md",
      "## 결정",
      "```",
      "",
    ].join("\n"));

    setupContract((c) => {
      c.authority_rules = [
        {
          pattern: "docs/plan/**",
          document_type: "plan",
          authority_rank: 50,
          role: "intent",
          guide: GUIDE_REL,
          required_frontmatter: ["title", "related_plan", "owner"],
          required_headings: ["배경", "결정"],
        },
        { pattern: "docs/devlog/**", document_type: "devlog", authority_rank: 60, role: "result-evidence" },
      ];
    });
    // PLAN에도 owner를 추가해 완전 충족 케이스로 만든다
    put(PLAN_REL, PLAN.replace("created: 2026-10-01", "created: 2026-10-01\nowner: ash"));
    const beforeDocs = snapshot("docs");

    const r = syncWiki(root, { apply: true, now: NOW });
    assert.deepEqual(snapshot("docs"), beforeDocs);
    assert.ok(!r.needs_review.includes(PLAN_REL), "별칭 포함 필수 frontmatter·헤딩 충족 문서는 needs_review 아님");
    assert.ok(r.needs_review.includes(BAD_PLAN));

    const badCard = read(card(BAD_PLAN));
    assert.match(badCard, /^needs_review: true$/m);
    assert.match(badCard, /필수 frontmatter 누락: related_plan, owner/);
    assert.match(badCard, /필수 헤딩 누락: 결정/);
  });

  test("check: structure.missing_frontmatter·missing_headings·guide_missing(미존재·심링크) 검출 및 exit 1, 충족 시 ok: true", () => {
    put(GUIDE_REL, "# 가이드\n");
    put(PLAN_REL, PLAN.replace("created: 2026-10-01", "created: 2026-10-01\nowner: ash"));
    setupContract((c) => {
      c.authority_rules = [
        {
          pattern: "docs/plan/**",
          document_type: "plan",
          authority_rank: 50,
          role: "intent",
          guide: GUIDE_REL,
          required_frontmatter: ["title", "related_plan", "owner"],
          required_headings: ["배경", "결정"],
        },
        { pattern: "docs/devlog/**", document_type: "devlog", authority_rank: 60, role: "result-evidence" },
      ];
    });
    syncWiki(root, { apply: true, now: NOW });
    const okRes = checkWiki(root);
    assert.equal(okRes.ok, true);
    assert.deepEqual(okRes.issues, []);

    // 1) 가이드 미존재 + 원문 필수 항목 누락 → structure.* 이슈 3종 및 CLI exit 1
    fs.rmSync(path.join(root, GUIDE_REL));
    put("docs/plan/plan_26100110_미달.md", "---\ntitle: 미달\n---\n# 미달\n");
    syncWiki(root, { apply: true, now: LATER });
    const failRes = checkWiki(root);
    assert.equal(failRes.ok, false);
    const codes = failRes.issues.map((i) => `${i.code}:${i.path}`);
    assert.ok(codes.includes(`structure.guide_missing:${GUIDE_REL}`));
    assert.ok(codes.includes("structure.missing_frontmatter:docs/plan/plan_26100110_미달.md"));
    assert.ok(codes.includes("structure.missing_headings:docs/plan/plan_26100110_미달.md"));
    const cliFail = spawnSync(process.execPath, [CLI, "check", "--root", root], { encoding: "utf8" });
    assert.equal(cliFail.status, 1);
    assert.equal(JSON.parse(cliFail.stdout).ok, false);

    // 2) source_roots 밖 가이드가 심링크여도 structure.guide_missing으로 거부
    const symGuide = "guides/plan_guide.md";
    put("guides/real_guide.md", "# 진짜\n");
    fs.symlinkSync(path.join(root, "guides/real_guide.md"), path.join(root, symGuide));
    const cSym = JSON.parse(read("__llm-wiki/contract.json"));
    cSym.authority_rules[0].guide = symGuide;
    put("__llm-wiki/contract.json", JSON.stringify(cSym));
    const symRes = checkWiki(root);
    assert.ok(symRes.issues.some((i) => i.code === "structure.guide_missing" && i.path === symGuide && i.detail.includes("심볼릭링크")));
  });

  test("guide: 전체 조회·특정 문서유형 조회·없는 유형 오류·CLI 실행 및 쓰기 0(읽기 전용)", () => {
    put(GUIDE_REL, "# 계획 가이드\n");
    setupContract((c) => {
      c.authority_rules = [
        {
          pattern: "docs/plan/**",
          document_type: "plan",
          authority_rank: 50,
          role: "intent",
          guide: GUIDE_REL,
          required_frontmatter: ["title", "related_plan"],
          required_headings: ["배경", "결정"],
        },
        {
          pattern: "docs/devlog/**",
          document_type: "devlog",
          authority_rank: 60,
          role: "result-evidence",
          guide: "docs/devlog/missing_guide.md",
        },
      ];
    });
    const docsBefore = snapshot("docs");
    const wikiBefore = snapshot("__llm-wiki");

    const all = guideWiki(root);
    assert.equal(all.rules.length, 2);
    assert.equal(all.rules[0]!.document_type, "plan");
    assert.equal(all.rules[0]!.guide, GUIDE_REL);
    assert.equal(all.rules[0]!.guide_exists, true);
    assert.deepEqual(all.rules[0]!.required_frontmatter, ["title", "related_plan"]);
    assert.deepEqual(all.rules[0]!.required_headings, ["배경", "결정"]);
    assert.equal(all.rules[1]!.guide_exists, false);

    const one = guideWiki(root, "plan");
    assert.equal(one.rules.length, 1);
    assert.equal(one.rules[0]!.document_type, "plan");

    assert.throws(() => guideWiki(root, "unknown_type"), /unknown_type.*plan.*devlog/);

    const cliAll = JSON.parse(execFileSync(process.execPath, [CLI, "guide", "--root", root], { encoding: "utf8" }));
    assert.equal(cliAll.rules.length, 2);
    const cliPlan = JSON.parse(execFileSync(process.execPath, [CLI, "guide", "plan", "--root", root], { encoding: "utf8" }));
    assert.equal(cliPlan.rules.length, 1);
    assert.equal(cliPlan.rules[0].guide, GUIDE_REL);
    assert.notEqual(spawnSync(process.execPath, [CLI, "guide", "nope", "--root", root], { encoding: "utf8" }).status, 0);

    // 쓰기 0 (원문·위키 모두 불변)
    assert.deepEqual(snapshot("docs"), docsBefore);
    assert.deepEqual(snapshot("__llm-wiki"), wikiBefore);
  });
});

describe("hindsight 무서버 검색 강화(RRF·필터·deprecated·시간)", () => {
  const withSearchContract = (mutate: (c: Record<string, any>) => void): void => {
    const c = JSON.parse(fs.readFileSync(CONTRACT, "utf8"));
    mutate(c);
    const alt = path.join(root, "hindsight-contract.json");
    fs.writeFileSync(alt, JSON.stringify(c));
    fs.rmSync(path.join(root, "__llm-wiki"), { recursive: true, force: true });
    initWiki(root, alt, { apply: true, now: NOW });
    syncWiki(root, { apply: true, now: NOW });
  };

  test("--type(단수·복수·쉼표)·--role·--status 필터가 동작하고 색인 캐시를 재사용한다", () => {
    const reqRel = "docs/request/request_26100105_필터요청.md";
    const stablePlan = "docs/plan/plan_26100106_안정계획.md";
    const draftDevlog = "docs/devlog/devlog_26100107_초안기록.md";
    put(reqRel, "---\ntitle: 필터요청\nstatus: stable\n---\n# 필터요청\n공통키워드 alpha_tok\n");
    put(stablePlan, "---\ntitle: 안정계획\nstatus: stable\n---\n# 안정계획\n공통키워드 alpha_tok\n");
    put(draftDevlog, "---\ntitle: 초안기록\nstatus: draft\n---\n# 초안기록\n공통키워드 alpha_tok\n");
    synced();

    const first = queryWiki(root, ["alpha_tok"]);
    assert.equal(first.results.length, 3);

    const onlyPlan = queryWiki(root, ["alpha_tok"], undefined, { types: ["plan"] });
    assert.deepEqual(onlyPlan.results.map((r) => r.path), [stablePlan]);
    assert.equal(onlyPlan.index_rebuilt, 0, "필터 질의는 전체 색인 캐시를 재사용한다");

    const multiTypes = queryWiki(root, ["alpha_tok"], undefined, { types: ["plan, devlog"] });
    assert.deepEqual(multiTypes.results.map((r) => r.path).sort(), [draftDevlog, stablePlan].sort());

    const byRole = queryWiki(root, ["alpha_tok"], undefined, { roles: ["result-evidence"] });
    assert.deepEqual(byRole.results.map((r) => r.path), [draftDevlog]);

    const byStatus = queryWiki(root, ["alpha_tok"], undefined, { statuses: ["draft"] });
    assert.deepEqual(byStatus.results.map((r) => r.path), [draftDevlog]);

    const cliOut = JSON.parse(execFileSync(
      process.execPath,
      [CLI, "query", "--root", root, "--terms", "alpha_tok", "--type", "plan", "--type", "request", "--status", "stable"],
      { encoding: "utf8" },
    ));
    assert.deepEqual(cliOut.results.map((r: { path: string }) => r.path).sort(), [stablePlan, reqRel].sort());
  });

  test("deprecated 문서는 기본 제외되고 deprecated_excluded(superseded_by 포함)로 안내되며 --include-deprecated·--status deprecated로 포함된다", () => {
    const depRel = "docs/plan/plan_26100110_구설계.md";
    const curRel = "docs/plan/plan_26100112_신설계.md";
    put(depRel, "---\ntitle: 구설계\nstatus: deprecated\nsuperseded_by: docs/plan/plan_26100112_신설계.md\n---\n# 구설계\n`legacy_token` 과 `shared_cfg` 설명\n");
    put(curRel, "---\ntitle: 신설계\nstatus: stable\n---\n# 신설계\n`shared_cfg` 최신 설명\n");
    synced();

    const def = queryWiki(root, ["legacy_token"]);
    assert.deepEqual(def.results, []);
    assert.deepEqual(def.deprecated_excluded, [{ path: depRel, superseded_by: curRel }]);

    // related에서도 기본 deprecated 제외
    const curOnly = queryWiki(root, ["shared_cfg"]);
    assert.deepEqual(curOnly.results.map((r) => r.path), [curRel]);
    assert.equal(curOnly.related.some((r) => r.path === depRel), false);

    // --include-deprecated (RRF 1-hop으로 후속 신설계 문서도 함께 확장될 수 있으므로 1위 결과를 검증)
    const inc = queryWiki(root, ["legacy_token"], undefined, { includeDeprecated: true });
    assert.ok(inc.results.length >= 1);
    assert.equal(inc.results[0]!.path, depRel);
    assert.equal(inc.results[0]!.status, "deprecated");
    assert.equal(inc.results[0]!.superseded_by, curRel);
    assert.equal("deprecated_excluded" in inc, false);

    // --status deprecated
    const byStat = queryWiki(root, ["legacy_token"], undefined, { statuses: ["deprecated"] });
    assert.equal(byStat.results.length, 1);
    assert.equal(byStat.results[0]!.path, depRel);

    // CLI --include-deprecated
    const cliInc = JSON.parse(execFileSync(
      process.execPath,
      [CLI, "query", "--root", root, "--terms", "legacy_token", "--include-deprecated"],
      { encoding: "utf8" },
    ));
    assert.equal(cliInc.results[0].status, "deprecated");
    assert.equal(cliInc.results[0].superseded_by, curRel);
  });

  test("--since·--until 기간 필터는 경계를 포함하고, since > until을 거부하며, 타임스탬프 없는 문서를 제외한다", () => {
    const oct1 = "docs/plan/plan_26100100_초기.md";
    const oct5 = "docs/plan/plan_26100500_중간.md";
    const oct10 = "docs/plan/plan_26101000_후기.md";
    const undated = "docs/notes/undated.md";
    put(oct1, "---\ntitle: 초기\ncreated: 2026-10-01\n---\n# 초기\n시간필터대상\n");
    put(oct5, "---\ntitle: 중간\ncreated: 2026-10-05\n---\n# 중간\n시간필터대상\n");
    put(oct10, "---\ntitle: 후기\nupdated: 2026-10-10T12:00:00Z\n---\n# 후기\n시간필터대상\n");
    put(undated, "# 날짜없음\n시간필터대상\n");
    synced();

    const windowed = queryWiki(root, ["시간필터대상"], undefined, { since: "2026-10-01", until: "2026-10-05" });
    assert.deepEqual(windowed.results.map((r) => r.path).sort(), [oct1, oct5].sort());

    const after = queryWiki(root, ["시간필터대상"], undefined, { since: "2026-10-10" });
    assert.deepEqual(after.results.map((r) => r.path), [oct10]);

    assert.throws(() => queryWiki(root, ["시간필터대상"], undefined, { since: "2026-10-10", until: "2026-10-01" }), /--since/);
    assert.throws(() => queryWiki(root, ["시간필터대상"], undefined, { since: "2026-02-30" }), /유효하지 않은/);
  });

  test("RRF 1-hop 확장으로 task_id·related_plan 연결 문서가 포함되고, rrf_enabled: false면 BM25 단독으로 회귀한다", () => {
    const seedPlan = "docs/plan/plan_26100101_코어설계.md";
    const linkedTask = "docs/devlog/devlog_26100102_태스크연결.md";
    const linkedRef = "docs/devlog/devlog_26100103_참조연결.md";
    put(seedPlan, "---\ntitle: 코어설계\ntask_id: task-777\n---\n# 코어설계\n고유토큰 quantum_cache_v9 적용\n");
    put(linkedTask, "---\ntitle: 태스크연결\ntask_id: task-777\n---\n# 태스크연결\n직접 일치 단어가 없는 후속 실행 기록\n");
    put(linkedRef, "---\ntitle: 참조연결\nrelated_plan: plan_26100101\n---\n# 참조연결\n직접 일치 단어가 없는 참조 문서\n");
    synced();

    const rrfOn = queryWiki(root, ["quantum_cache_v9"]);
    const onPaths = rrfOn.results.map((r) => r.path);
    assert.equal(onPaths[0], seedPlan);
    assert.ok(onPaths.includes(linkedTask), "task_id 1-hop 이웃이 RRF 결과에 포함된다");
    assert.ok(onPaths.includes(linkedRef), "related_plan 1-hop 이웃이 RRF 결과에 포함된다");

    withSearchContract((c) => { c.search.rrf_enabled = false; });
    const rrfOff = queryWiki(root, ["quantum_cache_v9"]);
    assert.deepEqual(rrfOff.results.map((r) => r.path), [seedPlan]);
  });

  test("sync 전(카드 없음)에도 원문 frontmatter 폴백으로 status·deprecated 필터가 동작한다", () => {
    const depRel = "docs/plan/plan_26100120_미동기화구문서.md";
    put(depRel, "---\ntitle: 미동기화구문서\nstatus: deprecated\nsuperseded_by: docs/plan/new.md\n---\n# 미동기화\nunsynced_tok\n");
    init();
    const res = queryWiki(root, ["unsynced_tok"]);
    assert.deepEqual(res.results, []);
    assert.deepEqual(res.deprecated_excluded, [{ path: depRel, superseded_by: "docs/plan/new.md" }]);
  });

  test("카드 최상위(card.extra)에 status: deprecated·superseded_by를 추가하면 원문 status보다 우선해 제외·조회된다", () => {
    const depRel = "docs/plan/plan_26100121_카드폐기.md";
    const curRel = "docs/plan/plan_26100122_후속문서.md";
    put(depRel, "---\ntitle: 카드폐기\nstatus: stable\n---\n# 카드폐기\n`card_extra_dep_tok` 설명\n");
    put(curRel, "---\ntitle: 후속문서\nstatus: stable\n---\n# 후속문서\n최신 대체 설명\n");
    synced();

    const cardRelPath = card(depRel);
    const updatedCard = read(cardRelPath).replace(
      /\n---\n/,
      `\nstatus: deprecated\nsuperseded_by: ${curRel}\n---\n`,
    );
    put(cardRelPath, updatedCard);

    const def = queryWiki(root, ["card_extra_dep_tok"]);
    assert.deepEqual(def.results, []);
    assert.deepEqual(def.deprecated_excluded, [{ path: depRel, superseded_by: curRel }]);

    const byStat = queryWiki(root, ["card_extra_dep_tok"], undefined, { statuses: ["deprecated"] });
    assert.equal(byStat.results.length, 1);
    assert.equal(byStat.results[0]!.path, depRel);
    assert.equal(byStat.results[0]!.status, "deprecated");
    assert.equal(byStat.results[0]!.superseded_by, curRel);

    const inc = queryWiki(root, ["card_extra_dep_tok"], undefined, { includeDeprecated: true });
    assert.ok(inc.results.length >= 1);
    assert.equal(inc.results[0]!.path, depRel);
    assert.equal(inc.results[0]!.status, "deprecated");
    assert.equal(inc.results[0]!.superseded_by, curRel);
    assert.equal("deprecated_excluded" in inc, false);
  });
});
