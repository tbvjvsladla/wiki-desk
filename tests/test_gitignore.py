import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from commands import check_wiki, init_wiki, query_wiki, read_ref, status_wiki, sync_wiki, tree_of  # noqa: E402
from contract import list_sources, validate_contract  # noqa: E402
from jscompat import decode_utf8, stringify  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "contract" / "valid.json"
CLI = SRC / "cli.py"
NOW = "2026-10-21T09:00:00Z"


def _raw() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class GitignoreTest(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="wiki-gitignore-"))
        self.git("init", "--quiet")
        self.put("docs/devlog_26102109_정식.md", "# 정식\n정식 근거 허용문서입니다.\n")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, rel: str, text: str) -> None:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(text.encode("utf-8"))

    def git(self, *args: str) -> str:
        r = subprocess.run(["git", "-C", self.root, *args], stdin=subprocess.DEVNULL, capture_output=True, check=True)
        return decode_utf8(r.stdout)

    def contract(self) -> dict:
        return validate_contract({**_raw(), "respect_gitignore": True})

    def run_cli(self, *args: str, path_env: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": path_env}
        return subprocess.run([sys.executable, "-B", str(CLI), *args], capture_output=True, env=env)

    def test_git_semantics_for_nested_spaces_negation_tracked(self):
        """중첩·공백 경로·negation·추적 중인 ignored 원문을 Git 의미대로 제외한다"""
        self.put("docs/tracked.md", "추적 뒤 제외\n")
        self.git("add", "docs/tracked.md")
        self.put(".gitignore", 'docs/배포 증거/\ndocs/tracked.md\ndocs/quote"file.md\n')
        self.put('docs/quote"file.md', "입고금지\n")
        self.put("docs/배포 증거/입력.md", "입고금지\n")
        os.symlink("/does/not/exist", os.path.join(self.root, "docs/배포 증거/broken.md"))
        self.put("docs/nested/.gitignore", "*\n!keep.md\n!.gitignore\n")
        self.put("docs/nested/keep.md", "허용\n")
        self.put("docs/nested/drop.md", "금지\n")
        self.assertEqual(list_sources(self.root, self.contract()), ["docs/devlog_26102109_정식.md", "docs/nested/keep.md"])

    def test_ignored_root_not_opened_and_local_excludes(self):
        """ignored source_root를 열지 않고 로컬 Git excludes도 적용한다"""
        self.put(".gitignore", "docs/\n")
        self.assertEqual(list_sources(self.root, self.contract()), [])
        self.put(".gitignore", "")
        self.put(".git/info/exclude", "docs/local.md\n")
        self.put("docs/local.md", "금지\n")
        self.put("local-excludes", "docs/global.md\n")
        self.git("config", "core.excludesFile", os.path.join(self.root, "local-excludes"))
        self.put("docs/global.md", "금지\n")
        self.assertEqual(list_sources(self.root, self.contract()), ["docs/devlog_26102109_정식.md"])

    def test_same_ignore_boundary_for_all_commands(self):
        """입고·질의·read·tree·check·status가 동일한 ignore 경계를 쓴다"""
        self.put(".gitignore", "docs/private/\n")
        self.put("docs/private/금지.md", "# 비공개\n비공개고유표현입니다.\n")
        c = self.contract()
        self.put("contract.json", stringify(c))
        init_wiki(self.root, os.path.join(self.root, "contract.json"), apply=True, now=NOW)
        sync_wiki(self.root, apply=True, now=NOW)
        self.assertEqual(status_wiki(self.root)["sources"], 1)
        self.assertIs(check_wiki(self.root)["ok"], True)
        self.assertEqual(len(query_wiki(self.root, ["비공개고유표현"])["results"]), 0)
        with self.assertRaisesRegex(WikiDeskError, "원문 범위 밖"):
            read_ref(self.root, "docs/private/금지.md:1-2")
        with self.assertRaisesRegex(WikiDeskError, "원문 범위 밖"):
            tree_of(self.root, "docs/private/금지.md")
        self.assertFalse(os.path.exists(os.path.join(self.root, "__llm-wiki/cards/docs/private")))

    def test_policy_change_keeps_sources_and_reports_orphans(self):
        """정책 변경 후 원문은 남겨두고 조회에서 제외하며 기존 카드는 고아로 보고한다"""
        self.put("contract.json", stringify(self.contract()))
        init_wiki(self.root, os.path.join(self.root, "contract.json"), apply=True, now=NOW)
        sync_wiki(self.root, apply=True, now=NOW)
        self.put(".gitignore", "docs/\n")
        self.assertEqual(status_wiki(self.root)["sources"], 0)
        self.assertEqual(len(query_wiki(self.root, ["허용문서"])["results"]), 0)
        self.assertIs(check_wiki(self.root)["ok"], False)
        self.assertTrue(os.path.exists(os.path.join(self.root, "docs/devlog_26102109_정식.md")))

    def test_no_worktree_or_bad_setting_not_bypassed(self):
        """Git 작업트리 부재와 잘못된 설정은 우회하지 않는다"""
        with self.assertRaisesRegex(WikiDeskError, "respect_gitignore"):
            validate_contract({**self.contract(), "respect_gitignore": "yes"})
        shutil.rmtree(os.path.join(self.root, ".git"))
        with self.assertRaisesRegex(WikiDeskError, "Git 작업트리"):
            list_sources(self.root, self.contract())

    def test_cli_fails_without_git_executable(self):
        """Git 실행 파일이 없으면 CLI가 비정상 종료한다"""
        self.put("contract.json", stringify(self.contract()))
        init_wiki(self.root, os.path.join(self.root, "contract.json"), apply=True, now=NOW)
        result = self.run_cli("status", "--root", self.root, path_env="/no-executable-directory")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(decode_utf8(result.stderr), "Git 작업트리")

    def test_absent_or_false_keeps_scope_without_worktree(self):
        """옵션 부재·false는 기존 원문 범위를 유지하고 Git 작업트리를 요구하지 않는다"""
        shutil.rmtree(os.path.join(self.root, ".git"))
        self.put(".gitignore", "docs/private/\n")
        self.put("docs/private/일반.md", "기존 정책상 포함되는 원문\n")
        raw = _raw()
        expected = ["docs/devlog_26102109_정식.md", "docs/private/일반.md"]
        self.assertEqual(list_sources(self.root, validate_contract(raw)), expected)
        self.assertEqual(list_sources(self.root, validate_contract({**raw, "respect_gitignore": False})), expected)

    def test_git_ignore_and_excluded_roots_together(self):
        """Git ignore와 계약 excluded_roots를 함께 적용한다"""
        self.put(".gitignore", "docs/git-private/\n")
        self.put("docs/git-private/금지.md", "Git으로 제외\n")
        self.put("docs/contract-private/금지.md", "계약으로 제외\n")
        c = validate_contract({**self.contract(), "excluded_roots": ["docs/contract-private"]})
        self.assertEqual(list_sources(self.root, c), ["docs/devlog_26102109_정식.md"])

    def test_check_ignore_failure_propagates(self):
        """Git 저장소 확인 뒤 check-ignore 실패도 정책 우회 없이 전파한다"""
        driver = "fake-bin/git"
        self.put(driver, f"#!{sys.executable}\nimport sys\nif \"rev-parse\" in sys.argv:\n    print(\"true\")\n"
                         "else:\n    print(\"forced check-ignore failure\", file=sys.stderr)\n    sys.exit(2)\n")
        os.chmod(os.path.join(self.root, driver), 0o755)
        self.put("contract.json", stringify(self.contract()))
        init_wiki(self.root, os.path.join(self.root, "contract.json"), apply=True, now=NOW)
        result = self.run_cli("status", "--root", self.root, path_env=os.path.join(self.root, "fake-bin"))
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(decode_utf8(result.stderr), r"Git ignore 확인 실패\(exit 2\): forced check-ignore failure")


if __name__ == "__main__":
    unittest.main()
