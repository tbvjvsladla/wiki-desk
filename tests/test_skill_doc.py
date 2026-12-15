# 안내 문서 회귀 핀: 호스트 중립 명령·안내 연결·버전 일치·초기화 안내·설치 가드
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "src"))

from contract import SEARCH_V32_KEYS  # noqa: E402
from init import _package_version  # noqa: E402
from jscompat import num_to_str  # noqa: E402

HOST_PATHS = [".claude/skills/wiki-desk", ".agents/skills/wiki-desk"]
GUIDES = ["references/hosts.md", "references/upgrade.md", "references/init.md"]
_BASH_BLOCK = re.compile(r"```bash\n([\s\S]*?)```")


def read(rel):
    return (SKILL_ROOT / rel).read_bytes().decode("utf-8")


def bash_blocks(md):
    """마크다운의 ```bash 블록 본문들"""
    return [m.group(1) for m in _BASH_BLOCK.finditer(md)]


class SkillDocTest(unittest.TestCase):
    def test_skill_md_command_blocks_use_skill_dir(self):
        """SKILL.md 명령 블록은 호스트 경로 대신 <skill-dir>를 쓰고, 호스트 표에 두 경로가 모두 있다"""
        skill = read("SKILL.md")
        blocks = bash_blocks(skill)
        self.assertTrue(len(blocks) > 0)
        for b in blocks:
            for p in HOST_PATHS:
                self.assertNotIn(p, b, f"명령 블록에 호스트 경로 {p}")
            self.assertRegex(b, r"python3 <skill-dir>/src/cli\.py ")
        for p in HOST_PATHS:
            self.assertIn(p, skill, f"호스트 표에 {p} 없음")

    def test_skill_md_links_guides(self):
        """SKILL.md는 호스트·업그레이드·초기화 안내로 연결되고 그 파일들이 있다"""
        skill = read("SKILL.md")
        for g in GUIDES:
            self.assertIn(f"({g})", skill, f"SKILL.md 링크 없음: {g}")
            self.assertTrue((SKILL_ROOT / g).exists(), f"파일 없음: {g}")

    def test_skill_md_version_matches_runtime_version(self):
        """SKILL.md metadata.version = package.json version
        PY에는 package.json이 없어 버전 출처가 SKILL.md 하나다(py-port §12). 그래서 metadata.version 줄의 꼴과,
        init이 실행 중인 스킬의 버전으로 읽는 값(_package_version)이 그 줄의 값과 같은지를 본다.
        """
        version = _package_version(str(SKILL_ROOT))
        self.assertIsInstance(version, str)
        self.assertRegex(read("SKILL.md"), "\n  version: \"" + version.replace(".", "\\.") + "\"\n")

    def test_upgrade_example_matches_validator(self):
        """업그레이드 안내의 누락 키 예시 값 = 계약 검증기의 안내 예시 값"""
        example = num_to_str(SEARCH_V32_KEYS["match_lines_max"]["example"])
        self.assertRegex(read("references/upgrade.md"), f"\"match_lines_max\": {example} ")

    def test_init_md_matches_questions_json(self):
        """init.md의 질문·선택지 문구는 questions.json과 같고 ①→끝 순서로 나온다"""
        q = json.loads(read("assets/init/questions.json"))
        doc = read("references/init.md")
        last = -1
        for qid in q["order"]:
            item = next((x for x in q["questions"] if x["id"] == qid), None)
            self.assertIsNotNone(item, f"questions.json에 {qid} 없음")
            at = doc.find(f"### {item['number']} {item['title']}", last + 1)
            self.assertTrue(at > last, f"{qid} 질문 제목이 없거나 순서가 어긋남: {item['number']} {item['title']}")
            last = at
            for s in [item["prompt"], *(c["text"] for c in item["choices"])]:
                self.assertIn(s, doc, f"{qid} 문구 없음: {s}")
        merge = next((a for a in q["conflict_actions"] if a["id"] == "merge"), None)
        allowed = merge.get("allowed_paths") if merge is not None else None
        for p in allowed if allowed is not None else []:
            self.assertIn(f"`{p}`", doc, f"혼합 허용 경로 없음: {p}")

    def test_recommendations_doc_removed(self):
        """선택형 권고 문서는 없어졌고 안내 문서가 그것을 가리키지 않는다"""
        self.assertFalse((SKILL_ROOT / "references/recommendations.md").exists())
        for rel in ["SKILL.md", "references/installation.md", "references/charter.md", "references/hosts.md", "references/init.md"]:
            self.assertNotIn("recommendations.md", read(rel), f"{rel}이 recommendations.md를 가리킴")

    def test_hosts_install_block_guards(self):
        """hosts.md의 설치 블록은 하나이고, 정본·링크 자리에 기존 스킬이 있으면 중단한 뒤 정본과 링크를 만든다"""
        hosts = read("references/hosts.md")
        blocks = [b for b in bash_blocks(hosts) if 'git -C "$SOURCE" archive' in b]
        self.assertEqual(len(blocks), 1, "설치 블록은 하나여야 한다")
        b = blocks[0]
        self.assertIn('CANON="$PROJECT/skills/wiki-desk"', b)
        self.assertRegex(b, r'if \[ -e "\$CANON" \] \|\| \[ -L "\$CANON" \]; then[\s\S]*?exit 1')
        self.assertRegex(b, r'if \[ -e "\$PROJECT/\$L" \] \|\| \[ -L "\$PROJECT/\$L" \]; then[\s\S]*?exit 1')
        first_write = b.find('mkdir -p "$CANON"')
        self.assertTrue(first_write > 0 and b.find("exit 1") < first_write, "가드가 첫 쓰기(mkdir -p)보다 먼저 와야 한다")
        self.assertTrue(b.find("exit 1") < b.find('git -C "$SOURCE" archive'), "가드가 archive보다 먼저 와야 한다")
        self.assertIn("ln -s ../../skills/wiki-desk", b)
        for p in HOST_PATHS:
            self.assertIn(p, b, f"설치 블록에 {p} 없음")
        self.assertRegex(hosts, "agy")

    def test_hosts_install_block_git_root_check(self):
        """hosts.md 설치 블록은 첫 쓰기 전에 자체 git 루트를 확인하고 git init을 추천만 하며 상위 같은 이름 스킬을 보고한다"""
        hosts = read("references/hosts.md")
        b = next((x for x in bash_blocks(hosts) if 'git -C "$SOURCE" archive' in x), None)
        self.assertIsNotNone(b, "설치 블록 없음")
        check = b.find('if [ -f "$PROJECT/.git" ] || [ -e "$PROJECT/.git/HEAD" ]; then')
        self.assertTrue(check > b.rfind("exit 1"), "점검은 가드 뒤에 와야 한다")
        self.assertTrue(check < b.find('mkdir -p "$CANON"'), "점검은 첫 쓰기(mkdir -p)보다 먼저 와야 한다")
        for s in ["확인:", "권장:", "보고:", "로컬 git init을 권장", "강제 아님", 'git -C "$PROJECT" rev-parse --show-toplevel', 'D=$(dirname "$PROJECT")', 'if [ "$D" = / ]; then break; fi']:
            self.assertIn(s, b, f"설치 블록에 '{s}' 없음")
        self.assertIn(f"for S in {HOST_PATHS[1]} {HOST_PATHS[0]}; do", b, "상위 점검 경로에 두 호스트 경로가 없음")
        self.assertNotRegex(b, re.compile(r"^\s*git(?:\s+-C\s+\S+)?\s+init\b", re.M), "설치 블록이 git init을 실행함")
        self.assertIn("--skip-git-repo-check", hosts, "hosts.md에 Codex의 --skip-git-repo-check 안내 없음")

    def test_hosts_install_block_relative_project_terminates(self):
        """hosts.md 설치 블록의 점검 부분은 상대 경로 PROJECT(., proj, 없는 폴더)에서도 절대 경로로 바꿔 끝난다"""
        b = next(x for x in bash_blocks(read("references/hosts.md")) if 'git -C "$SOURCE" archive' in x)
        checks = b[:b.index('  mkdir -p "$CANON"')] + "  printf 'PROJECT=%s\\n' \"$PROJECT\"\n)\n"
        with tempfile.TemporaryDirectory(prefix="wd-block-") as tmp:
            cwd = os.path.realpath(tmp)
            os.mkdir(os.path.join(cwd, "proj"))
            for rel, abs_ in [(".", cwd), ("proj", os.path.join(cwd, "proj")), ("new/sub", os.path.join(cwd, "new/sub"))]:
                script = checks.replace('PROJECT="/absolute/path/to/project"', f'PROJECT="{rel}"')
                self.assertIn(f'PROJECT="{rel}"', script)
                r = subprocess.run(["bash", "-c", script], cwd=cwd, capture_output=True, timeout=10)
                out = r.stdout.decode("utf-8")
                self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr.decode('utf-8')}")
                self.assertRegex(out, re.compile(r"^권장: ", re.M), rel)
                self.assertIn(f"PROJECT={abs_}\n", out, rel)

    def test_readme_install_block_matches_hosts(self):
        """README 설치 여정 1의 설치 블록은 hosts.md 정본 블록과 같다"""
        def install(md):
            return [b for b in bash_blocks(md) if 'git -C "$SOURCE" archive' in b]
        canon = install(read("references/hosts.md"))
        copy = install(read("README.md"))
        self.assertEqual(len(canon), 1)
        self.assertEqual(len(copy), 1, "README 설치 블록은 하나여야 한다")
        self.assertEqual(copy[0], canon[0], "README 설치 블록 사본이 hosts.md와 다르다")

    def test_readme_notice_warns_recipients(self):
        """README는 헌장 개정·폴더 신설 제안 문서의 위험을 배포 수신자에게 고지한다"""
        readme = read("README.md")
        m = re.search(r"\n## 배포 수신자 고지[^\n]*\n([\s\S]*?)\n## ", readme)
        self.assertIsNotNone(m, "README 고지 절 없음")
        notice = m.group(1)
        for s in ["references/init.md", "references/charter.md", "건드리지 않", "승인", "git diff", "강제하지 않"]:
            self.assertIn(s, notice, f"고지 절에 '{s}' 없음")
        self.assertNotIn("recommendations.md", readme, "README가 지워진 recommendations.md를 가리킴")
        # 고지는 버전 줄 바로 다음 절이어야 한다(가장 먼저 읽히도록)
        self.assertLess(readme.find("## 배포 수신자 고지"), readme.find("## 브랜치 안내"), "고지 절이 브랜치 안내보다 뒤에 있음")

    def test_upgrade_backup_outside_search_path(self):
        """업그레이드 백업은 스킬 탐색 경로 밖에 둔다(같은 이름 스킬 중복 발견 방지)"""
        for rel in ["references/upgrade.md", "README.md"]:
            doc = read(rel)
            self.assertIsNone(re.search(r"<skill-dir>\.bak|…bak-", doc), f"{rel}: 백업을 스킬 폴더 옆(탐색 경로 안)에 두라는 안내")
        self.assertRegex(read("references/upgrade.md"), "탐색 경로 밖")


if __name__ == "__main__":
    unittest.main()
