import { test, beforeEach, afterEach } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawnSync } from "node:child_process";
import { validateContract, listSources } from "../src/contract.ts";
import { initWiki, syncWiki, queryWiki, readRef, treeOf, checkWiki, statusWiki } from "../src/commands.ts";

let root: string;
const fixture = path.join(import.meta.dirname, "fixtures/contract/valid.json");
const now = "2026-10-21T09:00:00Z";
const put = (rel: string, text: string): void => {
  fs.mkdirSync(path.dirname(path.join(root, rel)), { recursive: true });
  fs.writeFileSync(path.join(root, rel), text);
};
const git = (...args: string[]): string => execFileSync("git", ["-C", root, ...args], { stdio: ["ignore", "pipe", "pipe"], encoding: "utf8" });
const contract = () => validateContract({ ...JSON.parse(fs.readFileSync(fixture, "utf8")), respect_gitignore: true });
beforeEach(() => {
  root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "wiki-gitignore-")));
  git("init", "--quiet");
  put("docs/devlog_26102109_정식.md", "# 정식\n정식 근거 허용문서입니다.\n");
});
afterEach(() => fs.rmSync(root, { recursive: true, force: true }));

test("중첩·공백 경로·negation·추적 중인 ignored 원문을 Git 의미대로 제외한다", () => {
  put("docs/tracked.md", "추적 뒤 제외\n");
  git("add", "docs/tracked.md");
  put(".gitignore", 'docs/배포 증거/\ndocs/tracked.md\ndocs/quote"file.md\n');
  put('docs/quote"file.md', "입고금지\n");
  put("docs/배포 증거/입력.md", "입고금지\n");
  fs.symlinkSync("/does/not/exist", path.join(root, "docs/배포 증거/broken.md"));
  put("docs/nested/.gitignore", "*\n!keep.md\n!.gitignore\n");
  put("docs/nested/keep.md", "허용\n");
  put("docs/nested/drop.md", "금지\n");
  assert.deepEqual(listSources(root, contract()), ["docs/devlog_26102109_정식.md", "docs/nested/keep.md"]);
});

test("ignored source_root를 열지 않고 로컬 Git excludes도 적용한다", () => {
  put(".gitignore", "docs/\n");
  assert.deepEqual(listSources(root, contract()), []);
  put(".gitignore", "");
  put(".git/info/exclude", "docs/local.md\n");
  put("docs/local.md", "금지\n");
  put("local-excludes", "docs/global.md\n");
  git("config", "core.excludesFile", path.join(root, "local-excludes"));
  put("docs/global.md", "금지\n");
  assert.deepEqual(listSources(root, contract()), ["docs/devlog_26102109_정식.md"]);
});

test("입고·질의·read·tree·check·status가 동일한 ignore 경계를 쓴다", () => {
  put(".gitignore", "docs/private/\n");
  put("docs/private/금지.md", "# 비공개\n비공개고유표현입니다.\n");
  const c = contract();
  put("contract.json", JSON.stringify(c));
  initWiki(root, path.join(root, "contract.json"), { apply: true, now });
  syncWiki(root, { apply: true, now });
  assert.equal(statusWiki(root).sources, 1);
  assert.equal(checkWiki(root).ok, true);
  assert.equal(queryWiki(root, ["비공개고유표현"]).results.length, 0);
  assert.throws(() => readRef(root, "docs/private/금지.md:1-2"), /원문 범위 밖/);
  assert.throws(() => treeOf(root, "docs/private/금지.md"), /원문 범위 밖/);
  assert.equal(fs.existsSync(path.join(root, "__llm-wiki/cards/docs/private")), false);
});

test("정책 변경 후 원문은 남겨두고 조회에서 제외하며 기존 카드는 고아로 보고한다", () => {
  put("contract.json", JSON.stringify(contract()));
  initWiki(root, path.join(root, "contract.json"), { apply: true, now });
  syncWiki(root, { apply: true, now });
  put(".gitignore", "docs/\n");
  assert.equal(statusWiki(root).sources, 0);
  assert.equal(queryWiki(root, ["허용문서"]).results.length, 0);
  assert.equal(checkWiki(root).ok, false);
  assert.equal(fs.existsSync(path.join(root, "docs/devlog_26102109_정식.md")), true);
});

test("Git 작업트리 부재와 잘못된 설정은 우회하지 않는다", () => {
  assert.throws(() => validateContract({ ...contract(), respect_gitignore: "yes" }), /respect_gitignore/);
  fs.rmSync(path.join(root, ".git"), { recursive: true });
  assert.throws(() => listSources(root, contract()), /Git 작업트리/);
});

test("Git 실행 파일이 없으면 CLI가 비정상 종료한다", () => {
  put("contract.json", JSON.stringify(contract()));
  initWiki(root, path.join(root, "contract.json"), { apply: true, now });
  const result = spawnSync(process.execPath, [path.join(import.meta.dirname, "../src/cli.ts"), "status", "--root", root], {
    env: { ...process.env, PATH: "/no-executable-directory" }, encoding: "utf8",
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Git 작업트리/);
});

test("옵션 부재·false는 기존 원문 범위를 유지하고 Git 작업트리를 요구하지 않는다", () => {
  fs.rmSync(path.join(root, ".git"), { recursive: true });
  put(".gitignore", "docs/private/\n");
  put("docs/private/일반.md", "기존 정책상 포함되는 원문\n");
  const raw = JSON.parse(fs.readFileSync(fixture, "utf8"));
  const expected = ["docs/devlog_26102109_정식.md", "docs/private/일반.md"];
  assert.deepEqual(listSources(root, validateContract(raw)), expected);
  assert.deepEqual(listSources(root, validateContract({ ...raw, respect_gitignore: false })), expected);
});

test("Git ignore와 계약 excluded_roots를 함께 적용한다", () => {
  put(".gitignore", "docs/git-private/\n");
  put("docs/git-private/금지.md", "Git으로 제외\n");
  put("docs/contract-private/금지.md", "계약으로 제외\n");
  const c = validateContract({ ...contract(), excluded_roots: ["docs/contract-private"] });
  assert.deepEqual(listSources(root, c), ["docs/devlog_26102109_정식.md"]);
});

test("Git 저장소 확인 뒤 check-ignore 실패도 정책 우회 없이 전파한다", () => {
  const driver = "fake-bin/git";
  put(driver, `#!${process.execPath}\nif (process.argv.includes("rev-parse")) { console.log("true"); } else { console.error("forced check-ignore failure"); process.exit(2); }\n`);
  fs.chmodSync(path.join(root, driver), 0o755);
  put("contract.json", JSON.stringify(contract()));
  initWiki(root, path.join(root, "contract.json"), { apply: true, now });
  const result = spawnSync(process.execPath, [path.join(import.meta.dirname, "../src/cli.ts"), "status", "--root", root], {
    env: { ...process.env, PATH: path.join(root, "fake-bin") }, encoding: "utf8",
  });
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, /Git ignore 확인 실패\(exit 2\): forced check-ignore failure/);
});
