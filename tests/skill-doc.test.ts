// 안내 문서 회귀 핀: 호스트 중립 명령·안내 연결·버전 일치·초기화 안내·설치 가드·수신자 고지
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { SEARCH_V32_KEYS } from "../src/contract.ts";

const read = (rel: string): string => fs.readFileSync(path.join(import.meta.dirname, "..", rel), "utf8");
const HOST_PATHS = [".claude/skills/wiki-desk", ".agents/skills/wiki-desk"];
const GUIDES = ["references/hosts.md", "references/upgrade.md", "references/init.md"];

/** 마크다운의 ```bash 블록 본문들 */
const bashBlocks = (md: string): string[] => [...md.matchAll(/```bash\n([\s\S]*?)```/g)].map((m) => m[1]);

test("SKILL.md 명령 블록은 호스트 경로 대신 <skill-dir>를 쓰고, 호스트 표에 두 경로가 모두 있다", () => {
  const skill = read("SKILL.md");
  const blocks = bashBlocks(skill);
  assert.ok(blocks.length > 0);
  for (const b of blocks) {
    for (const p of HOST_PATHS) assert.ok(!b.includes(p), `명령 블록에 호스트 경로 ${p}`);
    assert.match(b, /node <skill-dir>\/src\/cli\.ts /);
  }
  for (const p of HOST_PATHS) assert.ok(skill.includes(p), `호스트 표에 ${p} 없음`);
});

test("SKILL.md는 호스트·업그레이드·초기화 안내로 연결되고 그 파일들이 있다", () => {
  const skill = read("SKILL.md");
  for (const g of GUIDES) {
    assert.ok(skill.includes(`(${g})`), `SKILL.md 링크 없음: ${g}`);
    assert.ok(fs.existsSync(path.join(import.meta.dirname, "..", g)), `파일 없음: ${g}`);
  }
});

test("SKILL.md metadata.version = package.json version", () => {
  const pkg = JSON.parse(read("package.json")) as { version: string };
  assert.match(read("SKILL.md"), new RegExp(`\\n  version: "${pkg.version.replaceAll(".", "\\.")}"\\n`));
});

test("업그레이드 안내의 누락 키 예시 값 = 계약 검증기의 안내 예시 값", () => {
  assert.match(read("references/upgrade.md"), new RegExp(`"match_lines_max": ${SEARCH_V32_KEYS.match_lines_max.example} `));
});

type Question = { id: string; number: string; title: string; prompt: string; choices: { text: string }[] };
type Questions = { order: string[]; questions: Question[]; conflict_actions: { id: string; allowed_paths?: string[] }[] };

test("init.md의 질문·선택지 문구는 questions.json과 같고 ①→끝 순서로 나온다", () => {
  const q = JSON.parse(read("assets/init/questions.json")) as Questions;
  const doc = read("references/init.md");
  let last = -1;
  for (const id of q.order) {
    const item = q.questions.find((x) => x.id === id);
    assert.ok(item !== undefined, `questions.json에 ${id} 없음`);
    const at = doc.indexOf(`### ${item.number} ${item.title}`, last + 1);
    assert.ok(at > last, `${id} 질문 제목이 없거나 순서가 어긋남: ${item.number} ${item.title}`);
    last = at;
    for (const s of [item.prompt, ...item.choices.map((c) => c.text)]) assert.ok(doc.includes(s), `${id} 문구 없음: ${s}`);
  }
  const merge = q.conflict_actions.find((a) => a.id === "merge");
  for (const p of merge?.allowed_paths ?? []) assert.ok(doc.includes(`\`${p}\``), `혼합 허용 경로 없음: ${p}`);
});

test("선택형 권고 문서는 없어졌고 안내 문서가 그것을 가리키지 않는다", () => {
  assert.ok(!fs.existsSync(path.join(import.meta.dirname, "..", "references/recommendations.md")));
  for (const rel of ["SKILL.md", "references/installation.md", "references/charter.md", "references/hosts.md", "references/init.md"]) {
    assert.ok(!read(rel).includes("recommendations.md"), `${rel}이 recommendations.md를 가리킴`);
  }
});

test("hosts.md의 설치 블록은 하나이고, 정본·링크 자리에 기존 스킬이 있으면 중단한 뒤 정본과 링크를 만든다", () => {
  const hosts = read("references/hosts.md");
  const blocks = bashBlocks(hosts).filter((b) => b.includes("git -C \"$SOURCE\" archive"));
  assert.equal(blocks.length, 1, "설치 블록은 하나여야 한다");
  const b = blocks[0];
  assert.ok(b.includes('CANON="$PROJECT/skills/wiki-desk"'));
  assert.match(b, /if \[ -e "\$CANON" \] \|\| \[ -L "\$CANON" \]; then[\s\S]*?exit 1/);
  assert.match(b, /if \[ -e "\$PROJECT\/\$L" \] \|\| \[ -L "\$PROJECT\/\$L" \]; then[\s\S]*?exit 1/);
  const firstWrite = b.indexOf('mkdir -p "$CANON"');
  assert.ok(firstWrite > 0 && b.indexOf("exit 1") < firstWrite, "가드가 첫 쓰기(mkdir -p)보다 먼저 와야 한다");
  assert.ok(b.indexOf("exit 1") < b.indexOf('git -C "$SOURCE" archive'), "가드가 archive보다 먼저 와야 한다");
  assert.ok(b.includes("ln -s ../../skills/wiki-desk"));
  for (const p of HOST_PATHS) assert.ok(b.includes(p), `설치 블록에 ${p} 없음`);
  assert.match(hosts, /agy/);
});

test("hosts.md 설치 블록은 첫 쓰기 전에 자체 git 루트를 확인하고 git init을 추천만 하며 상위 같은 이름 스킬을 보고한다", () => {
  const hosts = read("references/hosts.md");
  const b = bashBlocks(hosts).find((x) => x.includes("git -C \"$SOURCE\" archive"));
  assert.ok(b !== undefined, "설치 블록 없음");
  const check = b.indexOf('if [ -f "$PROJECT/.git" ] || [ -e "$PROJECT/.git/HEAD" ]; then');
  assert.ok(check > b.lastIndexOf("exit 1"), "점검은 가드 뒤에 와야 한다");
  assert.ok(check < b.indexOf('mkdir -p "$CANON"'), "점검은 첫 쓰기(mkdir -p)보다 먼저 와야 한다");
  for (const s of ["확인:", "권장:", "보고:", "로컬 git init을 권장", "강제 아님", 'git -C "$PROJECT" rev-parse --show-toplevel', 'D=$(dirname "$PROJECT")', 'if [ "$D" = / ]; then break; fi']) {
    assert.ok(b.includes(s), `설치 블록에 '${s}' 없음`);
  }
  assert.ok(b.includes(`for S in ${HOST_PATHS[1]} ${HOST_PATHS[0]}; do`), "상위 점검 경로에 두 호스트 경로가 없음");
  assert.doesNotMatch(b, /^\s*git(?:\s+-C\s+\S+)?\s+init\b/m, "설치 블록이 git init을 실행함");
  assert.ok(hosts.includes("--skip-git-repo-check"), "hosts.md에 Codex의 --skip-git-repo-check 안내 없음");
});

test("hosts.md 설치 블록의 점검 부분은 상대 경로 PROJECT(., proj, 없는 폴더)에서도 절대 경로로 바꿔 끝난다", () => {
  const b = bashBlocks(read("references/hosts.md")).find((x) => x.includes("git -C \"$SOURCE\" archive"))!;
  const checks = b.slice(0, b.indexOf('  mkdir -p "$CANON"')) + "  printf 'PROJECT=%s\\n' \"$PROJECT\"\n)\n";
  const cwd = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "wd-block-")));
  try {
    fs.mkdirSync(path.join(cwd, "proj"));
    for (const [rel, abs] of [[".", cwd], ["proj", path.join(cwd, "proj")], ["new/sub", path.join(cwd, "new/sub")]] as const) {
      const script = checks.replace('PROJECT="/absolute/path/to/project"', `PROJECT="${rel}"`);
      assert.ok(script.includes(`PROJECT="${rel}"`));
      const r = spawnSync("bash", ["-c", script], { cwd, encoding: "utf8", timeout: 10_000 });
      assert.equal(r.status, 0, `${rel}: status ${r.status} signal ${r.signal} ${r.stderr}`);
      assert.match(r.stdout, /^권장: /m, rel);
      assert.ok(r.stdout.includes(`PROJECT=${abs}\n`), `${rel}: ${r.stdout}`);
    }
  } finally {
    fs.rmSync(cwd, { recursive: true, force: true });
  }
});

test("README 설치 여정 1의 설치 블록은 hosts.md 정본 블록과 같다", () => {
  const install = (md: string): string[] => bashBlocks(md).filter((b) => b.includes("git -C \"$SOURCE\" archive"));
  const canon = install(read("references/hosts.md"));
  const copy = install(read("README.md"));
  assert.equal(canon.length, 1);
  assert.equal(copy.length, 1, "README 설치 블록은 하나여야 한다");
  assert.equal(copy[0], canon[0], "README 설치 블록 사본이 hosts.md와 다르다");
});

test("README는 헌장 개정·폴더 신설 제안 문서의 위험을 배포 수신자에게 고지한다", () => {
  const readme = read("README.md");
  const m = readme.match(/\n## 배포 수신자 고지[^\n]*\n([\s\S]*?)\n## /);
  assert.ok(m !== null, "README 고지 절 없음");
  const notice = m[1];
  for (const s of ["references/init.md", "references/charter.md", "건드리지 않", "승인", "git diff", "강제하지 않"]) {
    assert.ok(notice.includes(s), `고지 절에 '${s}' 없음`);
  }
  assert.ok(!readme.includes("recommendations.md"), "README가 지워진 recommendations.md를 가리킴");
  // 고지는 버전 줄 바로 다음 절이어야 한다(가장 먼저 읽히도록)
  assert.ok(readme.indexOf("## 배포 수신자 고지") < readme.indexOf("## 브랜치 안내"), "고지 절이 브랜치 안내보다 뒤에 있음");
});

test("업그레이드 백업은 스킬 탐색 경로 밖에 둔다(같은 이름 스킬 중복 발견 방지)", () => {
  for (const rel of ["references/upgrade.md", "README.md"]) {
    const doc = read(rel);
    assert.ok(!/<skill-dir>\.bak|…bak-/.test(doc), `${rel}: 백업을 스킬 폴더 옆(탐색 경로 안)에 두라는 안내`);
  }
  assert.match(read("references/upgrade.md"), /탐색 경로 밖/);
});
