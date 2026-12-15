// init --answers: 응답 검증(스키마 손 검증기·질문 사이 조건) → 계획 → 적용. 충돌 시 쓰기 0건, 혼합·재적용 멱등,
// 상위 동명 스킬 보고, 링크 실패 시 사본, 선택지 변형을 핀한다.
import { test, describe, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { initFromAnswers } from "../src/init.ts";
import type { InitPlan } from "../src/init.ts";
import { schemaErrors } from "../src/schema-check.ts";
import { syncWiki, checkWiki } from "../src/commands.ts";

const SKILL = path.join(import.meta.dirname, "..");
const CLI = path.join(SKILL, "src", "cli.ts");
const INIT_ASSETS = path.join(SKILL, "assets", "init");
const NOW = "2026-12-13T00:00:00Z";
const SCHEMA = JSON.parse(fs.readFileSync(path.join(INIT_ASSETS, "answers.schema.json"), "utf8")) as Record<string, unknown>;
const RECOMMENDED = JSON.parse(fs.readFileSync(path.join(INIT_ASSETS, "recommended.answers.json"), "utf8")) as Answers;
const MAX_RULE_LINES = 60;
const GIT_UNAVAILABLE = "git을 실행할 수 없다(git init 불가) — git을 설치하거나 프로젝트 루트에서 git init을 직접 실행한 뒤 같은 응답으로 다시 계획한다";
const GIT_LINK = ".git이 git 저장소가 아닌 곳을 가리키는 심볼릭 링크다(링크 대상에 git init하지 않는다) — 링크를 고치거나 지운 뒤 같은 응답으로 다시 계획한다";
const GIT_HEAD_UNREADABLE = ".git/HEAD를 따라갈 수 없다(순환 링크·권한 등, 기존 .git에 git init하지 않는다) — .git을 고치거나 지운 뒤 같은 응답으로 다시 계획한다";
const GIT_REMOVED = "git init이 만든 .git을 지웠다(이번 실행 전에는 없었다)";
const GIT_KEPT = "이번 실행 전부터 있던 .git은 그대로 두었다 — git init이 그 안의 일부를 바꿨을 수 있으니 확인한 뒤 다시 계획한다";
const ASIDE_LEFT = "적용은 끝났지만 옮겨 둔 옛 자리를 지우지 못했다: ";
/** git init이 .git을 만든 뒤 실패하게 하는 환경(잘못된 기본 브랜치 이름) */
const BAD_BRANCH_ENV = { GIT_CONFIG_COUNT: "1", GIT_CONFIG_KEY_0: "init.defaultBranch", GIT_CONFIG_VALUE_0: "bad..name" };
/** root(euid 0)는 읽기 전용 권한을 무시하므로 권한으로 실패를 만드는 테스트를 건너뛴다 */
const IS_ROOT = process.geteuid?.() === 0;

type Answers = { schema_version: number; project_name?: string; answers: Record<string, Record<string, unknown>>; conflicts?: Record<string, string> };

let tmp = "";
let root = "";
beforeEach(() => {
  tmp = fs.mkdtempSync(path.join(os.tmpdir(), "wd-init-"));
  root = path.join(tmp, "demo-project");
  fs.mkdirSync(root);
});
afterEach(() => fs.rmSync(tmp, { recursive: true, force: true }));

/** 추천 응답에 질문별 덮어쓰기를 더한 응답 */
const answersWith = (over: Record<string, Record<string, unknown>> = {}, extra: Partial<Answers> = {}): Answers => ({
  ...structuredClone(RECOMMENDED), ...extra, answers: { ...structuredClone(RECOMMENDED.answers), ...over },
});
let answerSeq = 0;
const writeAnswers = (a: Answers): string => {
  const file = path.join(tmp, `answers-${answerSeq++}.json`);
  fs.writeFileSync(file, JSON.stringify(a, null, 2));
  return file;
};
const plan = (a: Answers, extra: Partial<Parameters<typeof initFromAnswers>[2]> = {}): InitPlan =>
  initFromAnswers(root, writeAnswers(a), { apply: false, now: NOW, ...extra });
const apply = (a: Answers, extra: Partial<Parameters<typeof initFromAnswers>[2]> = {}): InitPlan =>
  initFromAnswers(root, writeAnswers(a), { apply: true, now: NOW, ...extra });
const cli = (...args: string[]) => spawnSync(process.execPath, [CLI, ...args, "--root", root], { encoding: "utf8" });
/** 환경 변수를 더한 채 fn을 실행한다(git 자식 프로세스가 물려받는다) */
function withEnv<T>(env: Record<string, string>, fn: () => T): T {
  const saved = Object.fromEntries(Object.keys(env).map((k) => [k, process.env[k]]));
  Object.assign(process.env, env);
  try {
    return fn();
  } finally {
    for (const [k, v] of Object.entries(saved)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
  }
}
/** 비-fallback 시스템 오류로 링크 쓰기를 실패시키는 주입 함수(root에서도 실패한다) */
const ioError = (): never => { throw Object.assign(new Error("i/o error"), { code: "EIO", errno: -5 }); };

const put = (rel: string, data: string): void => {
  fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
  fs.writeFileSync(path.join(root, rel), data);
};
const read = (rel: string): string => fs.readFileSync(path.join(root, rel), "utf8");
const exists = (rel: string): boolean => fs.lstatSync(path.join(root, rel), { throwIfNoEntry: false }) !== undefined;

/** 트리 전체(심링크는 대상 문자열, 파일은 바이트) — 쓰기 0건·멱등 확인용 */
function snapshot(dir: string = root): Record<string, string> {
  const out: Record<string, string> = {};
  const walk = (rel: string): void => {
    for (const e of fs.readdirSync(path.join(dir, rel), { withFileTypes: true })) {
      const child = rel === "" ? e.name : `${rel}/${e.name}`;
      const abs = path.join(dir, child);
      if (e.isSymbolicLink()) out[child] = `link:${fs.readlinkSync(abs)}`;
      else if (e.isDirectory()) { out[child] = "dir"; walk(child); }
      else out[child] = fs.readFileSync(abs).toString("base64");
    }
  };
  walk("");
  return out;
}

describe("응답 스키마(손 검증기)", () => {
  test("추천 응답은 통과한다", () => assert.deepEqual(schemaErrors(RECOMMENDED, SCHEMA), []));

  test("필수 누락·enum 밖·추가 키·if/then·minItems·uniqueItems·conflicts 값을 거부한다", () => {
    const bad = (a: unknown): string[] => schemaErrors(a, SCHEMA);
    const missing = answersWith();
    delete (missing.answers as Record<string, unknown>)["charter"];
    assert.match(bad(missing).join("\n"), /\$\.answers: 필수 키 charter/);
    assert.match(bad(answersWith({ root: { choice: 5 } })).join("\n"), /\$\.answers\.root\.choice: 허용 값/);
    assert.match(bad({ ...answersWith(), extra: 1 }).join("\n"), /\$: 허용하지 않는 키 extra/);
    assert.match(bad(answersWith({ skill_layout: { choice: 2 } })).join("\n"), /\$\.answers\.skill_layout: 필수 키 hosts/);
    assert.match(bad(answersWith({ skill_layout: { choice: 2, hosts: [] } })).join("\n"), /hosts: 항목이 1개 이상/);
    assert.match(bad(answersWith({ skill_layout: { choice: 2, hosts: ["claude", "claude"] } })).join("\n"), /hosts: 중복 항목/);
    assert.match(bad(answersWith({}, { conflicts: { "AGENTS.md": "replace" } })).join("\n"), /\$\.conflicts\.AGENTS\.md: 허용 값/);
    assert.match(bad(answersWith({ wiki_ingest: { choice: 4, rules: [{ folder: "x", ingest: true }] } })).join("\n"), /rules\[0\]: 필수 키 authority_rank/);
    assert.match(bad(answersWith({ wiki_ingest: { choice: 4, rules: [{ folder: "x", ingest: true, authority_rank: 101, document_type: "x", role: "x" }] } })).join("\n"), /authority_rank: 100 이하/);
  });

  test("지원하지 않는 스키마 키워드는 조용히 넘기지 않는다", () => {
    assert.throws(() => schemaErrors({}, { type: "object", oneOf: [] }), /지원하지 않는 키워드 oneOf/);
  });
});

describe("질문 사이 조건", () => {
  test("③=3인데 ④·⑤·⑦이 3이 아니면 거부", () => {
    assert.throws(() => plan(answersWith({ docs_root: { choice: 3 } })), /answers\.doc_folders: docs_root가 3/);
  });
  test("④ 직접 입력 폴더의 입고 규칙이 없으면 거부", () => {
    assert.throws(() => plan(answersWith({ doc_folders: { choice: 4, folders: ["plan", "notes"] } })), /직접 입력 폴더 notes/);
  });
  test("⑤=4 정규식에 named group이 빠지면 거부", () => {
    assert.throws(() => plan(answersWith({ filename_rule: { choice: 4, pattern: "^(?<prefix>x)(?<title>.+)\\.md$" } })), /named group 필요: yymmddhh/);
  });
  test("merge는 .gitignore·AGENTS.md·CLAUDE.md에만", () => {
    assert.throws(() => plan(answersWith({}, { conflicts: { "rules/docs.md": "merge" } })), /merge는/);
  });
  test("CLI: --answers와 --contract를 함께 쓰면 거부, 둘 다 없어도 거부", () => {
    const both = cli("init", "--answers", writeAnswers(answersWith()), "--contract", "x.json");
    assert.notEqual(both.status, 0);
    assert.match(both.stderr, /함께 쓸 수 없다/);
    const none = cli("init");
    assert.notEqual(none.status, 0);
    assert.match(none.stderr, /--contract 또는 --answers 필요/);
  });
});

describe("추천 응답 적용", () => {
  test("빈 프로젝트: 계획(충돌 0) → 적용 → 헌장·폴더·링크·계약·git", () => {
    const p = plan(RECOMMENDED);
    assert.deepEqual(p.conflicts, []);
    assert.equal(p.blocked, null);
    assert.equal(p.git_init, true);
    assert.ok(p.writes > 0);
    const done = apply(RECOMMENDED);
    assert.equal(done.applied, true);
    assert.equal(read("CLAUDE.md"), "@AGENTS.md\n");
    for (const f of ["interview", "plan", "devlog", "checklist", "report", "request", "response"]) assert.ok(exists(`docs/${f}/example.md`), f);
    for (const rel of ["AGENTS.md", "rules/workflow.md", "rules/docs.md", ".gitignore"]) assert.doesNotMatch(read(rel), /\{\{/, rel);
    for (const rel of ["rules/workflow.md", "rules/docs.md"]) assert.ok(read(rel).split("\n").length - 1 <= MAX_RULE_LINES, rel);
    assert.match(read("AGENTS.md"), /node skills\/wiki-desk\/src\/cli\.ts query/);
    assert.match(read("rules/workflow.md"), /`docs\/request\/`/); // 교환 문서 절
    assert.equal(read(".gitignore"), "# wiki-desk init\ndocs/*/*\n!docs/*/example.md\n/__llm-wiki/\n# /wiki-desk init\n");
    for (const l of done.link) {
      assert.equal(l.mode, "symlink");
      assert.equal(fs.realpathSync(path.join(root, l.path)), fs.realpathSync(path.join(root, "skills/wiki-desk")));
    }
    assert.ok(exists("skills/wiki-desk/src/cli.ts"));
    assert.ok(exists(".git"));
    const contract = JSON.parse(read("__llm-wiki/contract.json")) as { project_name: string; authority_rules: { pattern: string; authority_rank: number }[]; excluded_roots: string[] };
    assert.equal(contract.project_name, "demo-project");
    assert.deepEqual(contract.authority_rules.map((r) => [r.pattern, r.authority_rank]),
      [["docs/devlog/**", 100], ["docs/checklist/**", 85], ["docs/plan/**", 55], ["docs/interview/**", 45]]);
    assert.deepEqual(contract.excluded_roots, ["docs/checklist/example.md", "docs/devlog/example.md", "docs/interview/example.md", "docs/plan/example.md"]);
  });

  test("같은 응답 재적용: 계획 writes 0, 트리 바이트 불변", () => {
    apply(RECOMMENDED);
    const before = snapshot();
    const again = plan(RECOMMENDED);
    assert.equal(again.writes, 0);
    assert.ok([...again.create, ...again.link].every((x) => x.action === "unchanged"));
    assert.equal(again.contract?.action, "unchanged");
    apply(RECOMMENDED);
    assert.deepEqual(snapshot(), before);
  });

  test("입고: 작업 절차 4개만 카드가 되고 권위가 표대로", () => {
    apply(RECOMMENDED);
    for (const f of ["interview", "plan", "devlog", "checklist", "report", "request", "response"]) put(`docs/${f}/${f}_26121310_시험.md`, `# ${f} 시험\n\n본문.\n`);
    const s = syncWiki(root, { apply: true, now: NOW, acceptRemoved: [], relocate: [] });
    assert.equal((s as { created: string[] }).created.length, 4);
    const c = checkWiki(root);
    assert.equal(c.ok, true);
    assert.equal(c.counts.needs_review, 0);
    const rank = (f: string): string => read(`__llm-wiki/cards/docs/${f}/${f}_26121310_시험.md.card.md`).match(/authority_rank: (\d+)/)![1]!;
    assert.deepEqual(["devlog", "checklist", "plan", "interview"].map(rank), ["100", "85", "55", "45"]);
  });
});

describe("충돌", () => {
  test("기존 AGENTS.md가 다르면 --apply exit 1, conflicts 보고, 쓰기 0건(.git·링크 포함)", () => {
    put("AGENTS.md", "# 내 헌장\n");
    const before = snapshot();
    const r = cli("init", "--answers", writeAnswers(RECOMMENDED), "--apply");
    assert.equal(r.status, 1);
    const out = JSON.parse(r.stdout) as InitPlan;
    assert.equal(out.blocked, "conflicts");
    assert.equal(out.applied, false);
    assert.deepEqual(out.conflicts.map((c) => [c.path, c.resolution]), [["AGENTS.md", null]]);
    assert.deepEqual(out.conflicts[0]!.allowed, ["overwrite", "merge", "keep", "abort"]);
    assert.deepEqual(snapshot(), before);
  });

  test("abort: 쓰기 0건", () => {
    put("rules/docs.md", "내 규칙\n");
    const before = snapshot();
    const p = apply(answersWith({}, { conflicts: { "rules/docs.md": "abort" } }));
    assert.equal(p.blocked, "abort");
    assert.equal(p.applied, false);
    assert.deepEqual(snapshot(), before);
  });

  test("keep·overwrite: 처리대로 쓰고 다시 계획하면 0건", () => {
    put("rules/docs.md", "내 규칙\n");
    put("docs/plan/example.md", "옛 예시\n");
    const a = answersWith({}, { conflicts: { "rules/docs.md": "keep", "docs/plan/example.md": "overwrite" } });
    const done = apply(a);
    assert.equal(done.applied, true);
    assert.equal(read("rules/docs.md"), "내 규칙\n");
    assert.match(read("docs/plan/example.md"), /^# plan\n/);
    assert.equal(plan(a).writes, 0);
  });

  test("처리 방식이 허용 목록 밖이면 거부(위키 폴더에 overwrite)", () => {
    put("__llm-wiki/contract.json", "{}\n");
    const p = plan(RECOMMENDED);
    assert.deepEqual(p.conflicts.map((c) => [c.path, c.allowed]), [["__llm-wiki", ["keep", "abort"]]]);
    assert.throws(() => plan(answersWith({}, { conflicts: { "__llm-wiki": "overwrite" } })), /overwrite는 이 충돌에 쓸 수 없다/);
  });

  test("정본 자리의 다른 버전 스킬: overwrite면 그 폴더 하나를 실행 중인 스킬로 교체, 다시 계획하면 0건", () => {
    put("skills/wiki-desk/package.json", JSON.stringify({ version: "0.0.1" }));
    put("skills/wiki-desk/old-only.txt", "옛 파일\n");
    put("keep-me.txt", "그대로\n");
    assert.deepEqual(plan(RECOMMENDED).conflicts.map((c) => [c.path, c.allowed]), [["skills/wiki-desk", ["overwrite", "keep", "abort"]]]);
    const a = answersWith({}, { conflicts: { "skills/wiki-desk": "overwrite" } });
    const done = apply(a);
    assert.equal(done.create.find((x) => x.kind === "skill")!.action, "overwrite");
    assert.equal(read("skills/wiki-desk/package.json"), fs.readFileSync(path.join(SKILL, "package.json"), "utf8"));
    assert.equal(exists("skills/wiki-desk/old-only.txt"), false);
    assert.ok(exists("skills/wiki-desk/src/cli.ts"));
    assert.equal(read("keep-me.txt"), "그대로\n");
    assert.equal(plan(a).writes, 0);
  });

  test("링크 자리의 다른 버전 스킬 폴더: overwrite면 그 폴더를 정본 링크로 교체", () => {
    put(".claude/skills/wiki-desk/package.json", JSON.stringify({ version: "0.0.1" }));
    assert.deepEqual(plan(RECOMMENDED).conflicts.map((c) => [c.path, c.allowed]), [[".claude/skills/wiki-desk", ["overwrite", "keep", "abort"]]]);
    const a = answersWith({}, { conflicts: { ".claude/skills/wiki-desk": "overwrite" } });
    apply(a);
    assert.equal(fs.readlinkSync(path.join(root, ".claude/skills/wiki-desk")), path.join("..", "..", "skills", "wiki-desk"));
    assert.equal(plan(a).writes, 0);
  });

  test("교체하면 실행 중인 스킬 폴더가 지워지는 자리는 overwrite를 받지 않는다", () => {
    const running = path.join(root, ".claude/skills/wiki-desk");
    fs.cpSync(SKILL, running, { recursive: true, filter: (src) => !src.includes(`${path.sep}node_modules`) });
    fs.writeFileSync(path.join(running, "package.json"), "{}\n"); // 버전 불명: 같은 버전으로 볼 수 없다
    const runCli = (a: Answers) => spawnSync(process.execPath, [path.join(running, "src/cli.ts"), "init", "--answers", writeAnswers(a), "--root", root], { encoding: "utf8" });
    const r = runCli(RECOMMENDED);
    assert.equal(r.status, 0, r.stderr);
    const out = JSON.parse(r.stdout) as InitPlan;
    assert.deepEqual(out.conflicts.map((c) => [c.path, c.allowed]), [[".claude/skills/wiki-desk", ["keep", "abort"]]]);
    const over = runCli(answersWith({}, { conflicts: { ".claude/skills/wiki-desk": "overwrite" } }));
    assert.notEqual(over.status, 0);
    assert.match(over.stderr, /overwrite는 이 충돌에 쓸 수 없다/);
    assert.ok(fs.existsSync(path.join(running, "src/cli.ts")));
  });
});

describe("혼합(merge)", () => {
  test(".gitignore·AGENTS.md·CLAUDE.md: 기존 내용 보존 + 블록 하나, 재적용 변경 0", () => {
    put(".gitignore", "node_modules/\n/__llm-wiki/\n");
    put("AGENTS.md", "# 내 헌장\n\n내 규칙.\n");
    put("CLAUDE.md", "# 클로드 메모\n");
    const a = answersWith({}, { conflicts: { ".gitignore": "merge", "AGENTS.md": "merge", "CLAUDE.md": "merge" } });
    const first = plan(a);
    assert.equal(first.conflicts.find((c) => c.path === "CLAUDE.md")!.reason, "CLAUDE.md가 @AGENTS.md만이 아니다");
    apply(a);
    assert.equal(read(".gitignore"), "node_modules/\n/__llm-wiki/\n\n# wiki-desk init\ndocs/*/*\n!docs/*/example.md\n# /wiki-desk init\n");
    const agents = read("AGENTS.md");
    assert.ok(agents.startsWith("# 내 헌장\n\n내 규칙.\n\n<!-- wiki-desk init -->\n"));
    assert.equal(agents.split("<!-- wiki-desk init -->").length, 2);
    assert.match(agents, /node skills\/wiki-desk\/src\/cli\.ts query/);
    assert.equal(read("CLAUDE.md"), "# 클로드 메모\n\n<!-- wiki-desk init -->\n@AGENTS.md\n<!-- /wiki-desk init -->\n");
    const before = snapshot();
    const again = plan(a);
    assert.equal(again.writes, 0);
    apply(a);
    assert.deepEqual(snapshot(), before);
  });

  test("AGENTS.md 표식 블록이 한 쌍이면 그 블록만 바꾸고 바깥 사용자 줄은 남긴다, 재적용 0건", () => {
    put("AGENTS.md", "# 내 헌장\n\n<!-- wiki-desk init -->\n옛 블록\n<!-- /wiki-desk init -->\n\n아래 사용자 줄\n");
    const a = answersWith({}, { conflicts: { "AGENTS.md": "merge" } });
    apply(a);
    const agents = read("AGENTS.md");
    assert.ok(agents.startsWith("# 내 헌장\n\n<!-- wiki-desk init -->\n"));
    assert.ok(agents.endsWith("<!-- /wiki-desk init -->\n\n아래 사용자 줄\n"));
    assert.doesNotMatch(agents, /옛 블록/);
    const before = snapshot();
    assert.equal(plan(a).writes, 0);
    apply(a);
    assert.deepEqual(snapshot(), before);
  });

  for (const [name, body] of [
    ["시작 표식만", "# Mine\n\n<!-- wiki-desk init -->\nUSER RULE 1\nUSER RULE 2\n"],
    ["끝 표식만", "# Mine\nUSER RULE 1\n<!-- /wiki-desk init -->\nUSER RULE 2\n"],
    ["여러 쌍", "<!-- wiki-desk init -->\nUSER RULE 1\n<!-- /wiki-desk init -->\n<!-- wiki-desk init -->\nUSER RULE 2\n<!-- /wiki-desk init -->\n"],
    ["본문에 인용된 표식", "# Mine\n표식은 `<!-- wiki-desk init -->`와 `<!-- /wiki-desk init -->`다.\nUSER RULE 1\n"],
    ["끝이 시작보다 앞", "<!-- /wiki-desk init -->\nUSER RULE 1\n<!-- wiki-desk init -->\n"],
  ] as const) {
    test(`AGENTS.md 표식 짝 불일치(${name}): merge를 골라도 쓰지 않고 미정 충돌로 다시 묻는다`, () => {
      put("AGENTS.md", body);
      const before = snapshot();
      const a = answersWith({}, { conflicts: { "AGENTS.md": "merge" } });
      for (let i = 0; i < 2; i += 1) {
        const p = apply(a);
        assert.equal(p.applied, false);
        assert.equal(p.blocked, "conflicts");
        const c = p.conflicts.find((x) => x.path === "AGENTS.md")!;
        assert.equal(c.resolution, null);
        assert.deepEqual(c.allowed, ["overwrite", "keep", "abort"]);
        assert.match(c.reason, /표식 짝 불일치/);
        assert.deepEqual(snapshot(), before);
      }
      assert.equal(read("AGENTS.md"), body);
    });
  }

  test("CLAUDE.md에 @AGENTS.md 줄이 이미 있으면 merge는 그대로 둔다", () => {
    put("CLAUDE.md", "@AGENTS.md\n\n추가 메모\n");
    const a = answersWith({}, { conflicts: { "CLAUDE.md": "merge" } });
    const p = plan(a);
    assert.equal(p.create.find((x) => x.path === "CLAUDE.md")!.action, "unchanged");
  });
});

describe("배치·환경", () => {
  test("상위 폴더의 같은 이름 스킬을 절대경로로 보고한다", () => {
    for (const rel of [".agents/skills/wiki-desk/SKILL.md", ".claude/skills/wiki-desk/SKILL.md"]) {
      fs.mkdirSync(path.dirname(path.join(tmp, rel)), { recursive: true });
      fs.writeFileSync(path.join(tmp, rel), "DECOY\n");
    }
    const p = plan(RECOMMENDED);
    const decoys = [path.join(tmp, ".agents/skills/wiki-desk"), path.join(tmp, ".claude/skills/wiki-desk")];
    assert.deepEqual(p.parent_skills.filter((x) => x.startsWith(tmp)), decoys);
    assert.ok(decoys.every((d) => p.warnings.some((w) => w.endsWith(d))));
  });

  test("링크를 만들 수 없으면 같은 버전 사본(mode copy), 재계획은 unchanged", () => {
    const deny = (): never => { throw Object.assign(new Error("operation not permitted"), { code: "EPERM" }); };
    const done = apply(RECOMMENDED, { symlink: deny });
    for (const l of done.link) {
      assert.equal(l.mode, "copy");
      assert.ok(fs.lstatSync(path.join(root, l.path)).isDirectory());
      assert.equal(read(`${l.path}/package.json`), read("skills/wiki-desk/package.json"));
    }
    const again = plan(RECOMMENDED);
    assert.ok(again.link.every((l) => l.action === "unchanged" && l.mode === "copy"));
  });

  test("다른 곳을 가리키는 링크는 충돌(overwrite 허용), overwrite면 정본 링크로 바꾼다", () => {
    fs.mkdirSync(path.join(root, ".claude/skills"), { recursive: true });
    fs.symlinkSync("../../elsewhere", path.join(root, ".claude/skills/wiki-desk"));
    assert.deepEqual(plan(RECOMMENDED).conflicts.map((c) => c.path), [".claude/skills/wiki-desk"]);
    apply(answersWith({}, { conflicts: { ".claude/skills/wiki-desk": "overwrite" } }));
    assert.equal(fs.readlinkSync(path.join(root, ".claude/skills/wiki-desk")), path.join("..", "..", "skills", "wiki-desk"));
  });

  test("자체 git 저장소(HEAD 있는 .git·.git 파일)면 git init 하지 않는다, 빈 .git은 저장소가 아니다, ①=2는 경고만", () => {
    fs.mkdirSync(path.join(root, ".git"));
    assert.equal(plan(RECOMMENDED).git_init, true);
    fs.writeFileSync(path.join(root, ".git", "HEAD"), "ref: refs/heads/main\n");
    assert.equal(plan(RECOMMENDED).git_init, false);
    fs.rmSync(path.join(root, ".git"), { recursive: true });
    fs.writeFileSync(path.join(root, ".git"), "gitdir: ../elsewhere/.git\n");
    assert.equal(plan(RECOMMENDED).git_init, false);
    fs.rmSync(path.join(root, ".git"));
    const p = plan(answersWith({ root: { choice: 2 } }));
    assert.equal(p.git_init, false);
    assert.ok(p.warnings.includes("자체 git 저장소가 아니다(git init을 하지 않았다)"));
  });

  test("git이 없으면 계획이 blocked(git-init)·경고, --apply는 쓰기 0건·CLI exit 1", () => {
    const empty = fs.mkdtempSync(path.join(tmp, "no-git-"));
    const saved = process.env["PATH"];
    process.env["PATH"] = empty;
    try {
      const p = plan(RECOMMENDED);
      assert.equal(p.git_init, true);
      assert.equal(p.blocked, "git-init");
      assert.ok(p.warnings.includes(GIT_UNAVAILABLE), p.warnings.join("\n"));
      const done = apply(RECOMMENDED);
      assert.equal(done.blocked, "git-init");
      assert.equal(done.applied, false);
      assert.deepEqual(fs.readdirSync(root), []);
      assert.equal(cli("init", "--answers", writeAnswers(RECOMMENDED), "--apply").status, 1);
      assert.deepEqual(fs.readdirSync(root), []);
    } finally {
      process.env["PATH"] = saved;
    }
    assert.equal(plan(answersWith({ root: { choice: 2 } })).blocked, null);
  });

  test("git init이 실패하면(읽기 전용 빈 .git) 쓰기 0건, blocked(git-init)·사유 경고·CLI exit 1", { skip: IS_ROOT && "root는 읽기 전용 권한을 무시한다" }, () => {
    const gitDir = path.join(root, ".git");
    fs.mkdirSync(gitDir);
    fs.chmodSync(gitDir, 0o555);
    try {
      const p = plan(RECOMMENDED);
      assert.equal(p.git_init, true);
      assert.equal(p.blocked, null);
      const before = snapshot();
      const done = apply(RECOMMENDED);
      assert.equal(done.blocked, "git-init");
      assert.equal(done.applied, false);
      assert.ok(done.warnings.some((w) => w.startsWith("git init 실패(exit ") && w.includes("다른 쓰기는 하지 않았다")), done.warnings.join("\n"));
      assert.ok(done.warnings.includes(GIT_KEPT), done.warnings.join("\n"));
      assert.deepEqual(snapshot(), before);
      assert.equal(cli("init", "--answers", writeAnswers(RECOMMENDED), "--apply").status, 1);
      assert.deepEqual(snapshot(), before);
    } finally {
      fs.chmodSync(gitDir, 0o755);
    }
  });

  test("적용 중 쓰기가 실패하면(읽기 전용 .agents) 쓴 것을 모두 되돌린다: 혼합·교체·git init 포함, blocked(apply-failed)·CLI exit 1", { skip: IS_ROOT && "root는 읽기 전용 권한을 무시한다" }, () => {
    put("skills/wiki-desk/package.json", JSON.stringify({ version: "0.0.1" }));
    put("skills/wiki-desk/old-only.txt", "옛 파일\n");
    put(".gitignore", "node_modules\n");
    const agents = path.join(root, ".agents");
    fs.mkdirSync(agents);
    fs.chmodSync(agents, 0o555);
    try {
      const a = answersWith({}, { conflicts: { "skills/wiki-desk": "overwrite", ".gitignore": "merge" } });
      const p = plan(a);
      assert.equal(p.blocked, null);
      assert.equal(p.git_init, true);
      const before = snapshot();
      const done = apply(a);
      assert.equal(done.blocked, "apply-failed");
      assert.equal(done.applied, false);
      assert.ok(done.warnings.some((w) => w.startsWith("적용 실패(.agents/skills/wiki-desk: EACCES) — 이번 적용에서 쓴 것을 모두 되돌렸다")), done.warnings.join("\n"));
      assert.ok(done.link.every((l) => l.mode === null));
      assert.deepEqual(snapshot(), before);
      assert.equal(cli("init", "--answers", writeAnswers(a), "--apply").status, 1);
      assert.deepEqual(snapshot(), before);
    } finally {
      fs.chmodSync(agents, 0o755);
    }
  });
});

describe("적용 실패의 범위", () => {
  test("git init이 .git을 만든 뒤 실패하면 그 .git을 지우고 다른 쓰기 없음, blocked(git-init)·CLI exit 1", () => {
    withEnv(BAD_BRANCH_ENV, () => {
      const done = apply(RECOMMENDED);
      assert.equal(done.blocked, "git-init");
      assert.equal(done.applied, false);
      assert.ok(done.warnings.some((w) => w.startsWith("git init 실패(exit ") && w.includes("다른 쓰기는 하지 않았다")), done.warnings.join("\n"));
      assert.ok(done.warnings.includes(GIT_REMOVED), done.warnings.join("\n"));
      assert.deepEqual(fs.readdirSync(root), []);
      const r = cli("init", "--answers", writeAnswers(RECOMMENDED), "--apply");
      assert.equal(r.status, 1);
      assert.ok((JSON.parse(r.stdout) as InitPlan).warnings.includes(GIT_REMOVED));
      assert.deepEqual(fs.readdirSync(root), []);
    });
  });

  test("이번 실행 전부터 있던 HEAD 없는 .git에서 git init이 실패하면 .git을 그대로 두고 그 사실을 알린다", () => {
    put(".git/config", "[user]\n\tname = keepme\n");
    withEnv(BAD_BRANCH_ENV, () => {
      const done = apply(RECOMMENDED);
      assert.equal(done.blocked, "git-init");
      assert.ok(done.warnings.includes(GIT_KEPT), done.warnings.join("\n"));
      assert.ok(!done.warnings.includes(GIT_REMOVED));
    });
    assert.deepEqual(fs.readdirSync(root), [".git"]);
    assert.match(read(".git/config"), /name = keepme/);
  });

  test("기존 빈 .git에서 적용이 실패하면 .git 안에 새로 생긴 항목까지 모두 되돌린다(apply-failed)", () => {
    fs.mkdirSync(path.join(root, ".git"));
    const before = snapshot();
    const done = apply(RECOMMENDED, { symlink: ioError });
    assert.equal(done.blocked, "apply-failed");
    assert.ok(done.warnings.some((w) => w.startsWith("적용 실패(.agents/skills/wiki-desk: EIO) — 이번 적용에서 쓴 것을 모두 되돌렸다")), done.warnings.join("\n"));
    assert.deepEqual(snapshot(), before);
  });

  test("기존 비어 있지 않은 HEAD 없는 .git에서 적용이 실패하면 되돌리지 못한 .git 안의 변경을 알린다", () => {
    put(".git/config", "[user]\n\tname = keepme\n");
    put("README.md", "원래\n");
    const done = apply(RECOMMENDED, { symlink: ioError });
    assert.equal(done.blocked, "apply-failed");
    const warning = done.warnings.find((w) => w.startsWith("적용 실패(.agents/skills/wiki-desk: EIO) — "));
    assert.ok(warning !== undefined, done.warnings.join("\n"));
    assert.doesNotMatch(warning, /모두 되돌렸다/);
    assert.match(warning, /이번 실행 전부터 있던 \.git 안의 기존 항목\(config·hooks 등\)을 git init이 바꾼 것은 되돌리지 않았다/);
    assert.deepEqual(fs.readdirSync(root).sort(), [".git", "README.md"]);
    assert.deepEqual(fs.readdirSync(path.join(root, ".git")), ["config"]);
    assert.match(read(".git/config"), /name = keepme/);
  });

  test("심볼릭 링크 .git은 따라가 판정한다: 저장소면 git init 없음, 저장소가 아니면 blocked(git-init)·링크 대상 그대로", () => {
    const real = path.join(tmp, "real");
    fs.mkdirSync(real);
    assert.equal(spawnSync("git", ["init", "-q", real]).status, 0);
    fs.symlinkSync(path.join(real, ".git"), path.join(root, ".git"));
    const repo = plan(RECOMMENDED);
    assert.equal(repo.git_init, false);
    assert.equal(repo.blocked, null);
    fs.unlinkSync(path.join(root, ".git"));
    const bare = path.join(tmp, "not-a-repo");
    fs.mkdirSync(bare);
    fs.symlinkSync(bare, path.join(root, ".git"));
    const p = plan(RECOMMENDED);
    assert.equal(p.git_init, false);
    assert.equal(p.blocked, "git-init");
    assert.ok(p.warnings.includes(GIT_LINK), p.warnings.join("\n"));
    const before = snapshot();
    const done = apply(RECOMMENDED);
    assert.equal(done.blocked, "git-init");
    assert.deepEqual(snapshot(), before);
    assert.deepEqual(fs.readdirSync(bare), []);
    assert.equal(plan(answersWith({ root: { choice: 2 } })).blocked, null);
  });

  test("따라갈 수 없는 링크 .git(순환 ELOOP·중간 경로가 파일 ENOTDIR)은 저장소가 아니다: blocked(git-init)·GIT_LINK, root=2는 진행", () => {
    const file = path.join(tmp, "plain-file");
    fs.writeFileSync(file, "x\n");
    for (const target of [".git", path.join(file, "sub")]) {
      fs.symlinkSync(target, path.join(root, ".git"));
      const p = plan(RECOMMENDED);
      assert.equal(p.git_init, false, target);
      assert.equal(p.blocked, "git-init", target);
      assert.ok(p.warnings.includes(GIT_LINK), p.warnings.join("\n"));
      const other = plan(answersWith({ root: { choice: 2 } }));
      assert.equal(other.blocked, null, target);
      assert.ok(other.warnings.includes("자체 git 저장소가 아니다(git init을 하지 않았다)"), other.warnings.join("\n"));
      fs.unlinkSync(path.join(root, ".git"));
    }
  });

  test("읽을 수 없는 곳을 가리키는 링크 .git(EACCES)은 저장소가 아니다: blocked(git-init)·GIT_LINK", { skip: IS_ROOT && "root는 읽기 전용 권한을 무시한다" }, () => {
    const locked = path.join(tmp, "locked");
    fs.mkdirSync(path.join(locked, "inner"), { recursive: true });
    fs.symlinkSync(path.join(locked, "inner"), path.join(root, ".git"));
    fs.chmodSync(locked, 0o000);
    try {
      const p = plan(RECOMMENDED);
      assert.equal(p.git_init, false);
      assert.equal(p.blocked, "git-init");
      assert.ok(p.warnings.includes(GIT_LINK), p.warnings.join("\n"));
    } finally {
      fs.chmodSync(locked, 0o755);
    }
  });

  test("실제 .git 안의 HEAD를 따라갈 수 없으면(순환 ELOOP) 저장소가 아니다: blocked(git-init)·GIT_HEAD_UNREADABLE, root=2는 진행", () => {
    fs.mkdirSync(path.join(root, ".git"));
    fs.symlinkSync("HEAD", path.join(root, ".git", "HEAD"));
    const p = plan(RECOMMENDED);
    assert.equal(p.git_init, false);
    assert.equal(p.blocked, "git-init");
    assert.ok(p.warnings.includes(GIT_HEAD_UNREADABLE), p.warnings.join("\n"));
    const other = plan(answersWith({ root: { choice: 2 } }));
    assert.equal(other.blocked, null);
    assert.ok(other.warnings.includes("자체 git 저장소가 아니다(git init을 하지 않았다)"), other.warnings.join("\n"));
  });

  test("실제 .git 안의 HEAD가 끊긴 링크면(lstat엔 있고 따라가면 없음) 저장소가 아니다: blocked(git-init)·GIT_HEAD_UNREADABLE, root=2는 진행", () => {
    fs.mkdirSync(path.join(root, ".git"));
    fs.symlinkSync("nowhere", path.join(root, ".git", "HEAD"));
    const p = plan(RECOMMENDED);
    assert.equal(p.git_init, false);
    assert.equal(p.blocked, "git-init");
    assert.ok(p.warnings.includes(GIT_HEAD_UNREADABLE), p.warnings.join("\n"));
    const other = plan(answersWith({ root: { choice: 2 } }));
    assert.equal(other.blocked, null);
    assert.ok(other.warnings.includes("자체 git 저장소가 아니다(git init을 하지 않았다)"), other.warnings.join("\n"));
  });

  test("실제 .git 안의 HEAD가 refs/로 시작하는 링크면 대상 ref가 없어도(unborn·packed-refs) git처럼 저장소다: git init 없음·blocked 없음, root=2도 경고 없음", () => {
    fs.mkdirSync(path.join(root, ".git"));
    fs.symlinkSync("refs/heads/main", path.join(root, ".git", "HEAD"));
    const p = plan(RECOMMENDED);
    assert.equal(p.git_init, false);
    assert.equal(p.blocked, null);
    assert.ok(!p.warnings.includes(GIT_HEAD_UNREADABLE), p.warnings.join("\n"));
    const other = plan(answersWith({ root: { choice: 2 } }));
    assert.equal(other.blocked, null);
    assert.ok(!other.warnings.includes("자체 git 저장소가 아니다(git init을 하지 않았다)"), other.warnings.join("\n"));
  });

  test("적용이 끝난 뒤 옮겨 둔 옛 스킬을 지우지 못하면 applied·남은 경로 경고·CLI exit 0", { skip: IS_ROOT && "root는 읽기 전용 권한을 무시한다" }, () => {
    put("skills/wiki-desk/package.json", JSON.stringify({ version: "0.0.1" }));
    put("skills/wiki-desk/locked/f", "x\n");
    const locked = path.join(root, "skills/wiki-desk/locked");
    fs.chmodSync(locked, 0o555);
    const unlock = (): void => {
      for (const name of fs.readdirSync(path.join(root, "skills"))) {
        const dir = path.join(root, "skills", name, "locked");
        if (fs.existsSync(dir)) fs.chmodSync(dir, 0o755);
      }
    };
    try {
      const r = cli("init", "--answers", writeAnswers(answersWith({}, { conflicts: { "skills/wiki-desk": "overwrite" } })), "--apply");
      assert.equal(r.status, 0, r.stderr);
      const done = JSON.parse(r.stdout) as InitPlan;
      assert.equal(done.applied, true);
      assert.equal(done.blocked, null);
      const left = fs.readdirSync(path.join(root, "skills")).filter((n) => n.startsWith(".wiki-desk-aside-"));
      assert.equal(left.length, 1);
      assert.ok(done.warnings.some((w) => w.startsWith(`${ASIDE_LEFT}${path.join(root, "skills", left[0]!)} (EACCES)`)), done.warnings.join("\n"));
      assert.equal(read("skills/wiki-desk/package.json"), fs.readFileSync(path.join(SKILL, "package.json"), "utf8"));
    } finally {
      unlock();
    }
  });
});

describe("선택지 변형", () => {
  test("④=2: 작업 절차 4개, 교환 문서 절 없음", () => {
    apply(answersWith({ doc_folders: { choice: 2 } }));
    assert.deepEqual(fs.readdirSync(path.join(root, "docs")).sort(), ["checklist", "devlog", "interview", "plan"]);
    assert.doesNotMatch(read("rules/workflow.md"), /request/);
    assert.match(read("rules/workflow.md"), /않는다\.\n\n## 수행 원칙/);
  });

  test("④=4 직접 입력 폴더: _custom 예시, ⑦=1 rules로 입고·권위", () => {
    const a = answersWith({
      doc_folders: { choice: 4, folders: ["plan", "devlog", "notes"] },
      wiki_ingest: { choice: 1, rules: [{ folder: "notes", ingest: true, authority_rank: 30, document_type: "note", role: "memo" }] },
    });
    const p = apply(a);
    assert.equal(read("docs/notes/example.md").split("\n")[0], "# notes");
    assert.deepEqual(p.contract!.source_roots, ["docs/devlog", "docs/plan", "docs/notes"]);
    assert.match(read("rules/docs.md"), /`docs\/notes\/` 30/);
  });

  test("⑤=3: 아무 파일명이나 needs_review 없이 입고", () => {
    apply(answersWith({ filename_rule: { choice: 3 } }));
    put("docs/plan/아무이름.md", "# 계획\n");
    syncWiki(root, { apply: true, now: NOW, acceptRemoved: [], relocate: [] });
    const c = checkWiki(root);
    assert.equal(c.ok, true);
    assert.equal(c.counts.needs_review, 0);
    assert.match(read("rules/docs.md"), /정한 규칙이 없다/);
  });

  test("⑦=2: 문서 루트 전체, authority_rules 없음, example.md 제외", () => {
    const p = apply(answersWith({ wiki_ingest: { choice: 2 } }));
    assert.deepEqual(p.contract!.source_roots, ["docs"]);
    assert.deepEqual(p.contract!.authority_rules, []);
    const contract = JSON.parse(read("__llm-wiki/contract.json")) as { excluded_roots: string[] };
    assert.equal(contract.excluded_roots.length, 7);
  });

  test("⑦=3: 계약·위키 없음", () => {
    const p = apply(answersWith({ wiki_ingest: { choice: 3 } }));
    assert.equal(p.contract, null);
    assert.equal(exists("__llm-wiki"), false);
  });

  test("⑧=2: AGENTS.md 단일 헌장(제목 내림·문서 안 앵커), rules/ 없음", () => {
    apply(answersWith({ charter: { choice: 2 } }));
    assert.equal(exists("rules"), false);
    const agents = read("AGENTS.md");
    assert.equal(agents.split("\n").filter((l) => l.startsWith("# ")).length, 1);
    assert.match(agents, /^## 작업수행규칙$/m);
    assert.match(agents, /^### 작업 절차$/m);
    assert.match(agents, /^## 문서발행규칙$/m);
    assert.match(agents, /\]\(#문서발행규칙\)/);
    assert.match(agents, /\]\(#작업수행규칙\)/);
    assert.doesNotMatch(agents, /\]\((?:rules\/)?(?:workflow|docs)\.md\)/);
    assert.match(agents, /^## 프로젝트 지식 조회/m);
    assert.match(agents, /^interview → plan → devlog → checklist$/m); // 코드 펜스 안은 그대로
    assert.equal(read("CLAUDE.md"), "@AGENTS.md\n");
  });

  test("⑨=2: 뺀 질문의 항목은 만들지 않고 deferred에 보고", () => {
    const p = apply(answersWith({ apply: { choice: 2, exclude: ["charter", "root"] } }));
    assert.equal(exists("AGENTS.md"), false);
    assert.equal(exists(".git"), false);
    assert.ok(exists("docs/plan/example.md"));
    assert.deepEqual(p.deferred.map((d) => d.question).sort(), ["charter", "root"]);
  });

  for (const [name, over] of [
    ["④를 빼고 ⑦=1", { apply: { choice: 2, exclude: ["doc_folders"] } }],
    ["③·④를 빼고 ⑦=2", { apply: { choice: 2, exclude: ["docs_root", "doc_folders"] }, wiki_ingest: { choice: 2 } }],
    ["④를 빼고 ⑦=4 rules", {
      apply: { choice: 2, exclude: ["doc_folders"] },
      wiki_ingest: { choice: 4, rules: [{ folder: "plan", ingest: true, authority_rank: 50, document_type: "plan", role: "plan" }] },
    }],
  ] as const) {
    test(`⑨=2 ${name}: 위키 원문 루트가 생기지 않으면 blocked(source-roots), 쓰기 0건, CLI exit 1`, () => {
      const a = answersWith(over as Record<string, Record<string, unknown>>);
      const p = apply(a);
      assert.equal(p.blocked, "source-roots");
      assert.equal(p.applied, false);
      assert.equal(p.contract, null);
      assert.ok(p.warnings.some((w) => /위키 원문 루트가 생기지 않는다: docs/.test(w)), p.warnings.join("\n"));
      assert.deepEqual(fs.readdirSync(root), []);
      assert.equal(cli("init", "--answers", writeAnswers(a), "--apply").status, 1);
      assert.deepEqual(fs.readdirSync(root), []);
    });
  }

  test("⑨=2 ④를 빼도 이미 있는 입고 폴더가 있으면 그 폴더만 원문 루트, 적용 뒤 check ok", () => {
    put("docs/plan/plan_26121310_시험.md", "# plan 시험\n\n본문.\n");
    const a = answersWith({ apply: { choice: 2, exclude: ["doc_folders"] } });
    const p = apply(a);
    assert.equal(p.blocked, null);
    assert.deepEqual(p.contract!.source_roots, ["docs/plan"]);
    assert.equal(exists("docs/devlog"), false);
    syncWiki(root, { apply: true, now: NOW, acceptRemoved: [], relocate: [] });
    assert.equal(checkWiki(root).ok, true);
    assert.equal(plan(a).writes, 0);
  });

  test("⑨=3: --apply 거절(apply-choice), 쓰기 0건, CLI exit 1", () => {
    const p = apply(answersWith({ apply: { choice: 3 } }));
    assert.equal(p.blocked, "apply-choice");
    assert.equal(p.applied, false);
    assert.deepEqual(fs.readdirSync(root), []);
    assert.equal(cli("init", "--answers", writeAnswers(answersWith({ apply: { choice: 3 } })), "--apply").status, 1);
    assert.equal(cli("init", "--answers", writeAnswers(answersWith({ apply: { choice: 3 } }))).status, 0);
  });

  test("②=3: 정본만, 링크 없음 / ②=2 codex·agy: .agents 링크 하나", () => {
    const p = apply(answersWith({ skill_layout: { choice: 3 } }));
    assert.deepEqual(p.link, []);
    assert.equal(exists(".claude"), false);
    const two = plan(answersWith({ skill_layout: { choice: 2, hosts: ["codex", "agy"] } }));
    assert.deepEqual(two.link.map((l) => l.path), [".agents/skills/wiki-desk"]);
  });

  test("끝(초기 커밋): CLI는 커밋하지 않고 계획에 기록만", () => {
    const p = apply(RECOMMENDED);
    assert.deepEqual(p.initial_commit, { choice: 1, performed_by: "agent" });
    const log = spawnSync("git", ["-C", root, "rev-parse", "--verify", "HEAD"], { encoding: "utf8" });
    assert.notEqual(log.status, 0);
  });
});
