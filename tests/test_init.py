# init --answers: 응답 검증(스키마 손 검증기·질문 사이 조건) → 계획 → 적용. 충돌 시 쓰기 0건, 혼합·재적용 멱등,
# 상위 동명 스킬 보고, 링크 실패 시 사본, 선택지 변형을 핀한다.
import copy
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "src"))

from commands import check_wiki, sync_wiki  # noqa: E402
from init import init_from_answers  # noqa: E402
from jscompat import decode_utf8, stringify  # noqa: E402
from schema_check import schema_errors  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

CLI = SKILL / "src" / "cli.py"
INIT_ASSETS = SKILL / "assets" / "init"
NOW = "2026-12-13T00:00:00Z"
SCHEMA = json.loads((INIT_ASSETS / "answers.schema.json").read_text(encoding="utf-8"))
RECOMMENDED = json.loads((INIT_ASSETS / "recommended.answers.json").read_text(encoding="utf-8"))
MAX_RULE_LINES = 60
GIT_UNAVAILABLE = ("git을 실행할 수 없다(git init 불가) — git을 설치하거나 프로젝트 루트에서 git init을 직접 실행한 뒤 "
                   "같은 응답으로 다시 계획한다")
GIT_LINK = (".git이 git 저장소가 아닌 곳을 가리키는 심볼릭 링크다(링크 대상에 git init하지 않는다) — "
            "링크를 고치거나 지운 뒤 같은 응답으로 다시 계획한다")
GIT_HEAD_UNREADABLE = (".git/HEAD를 따라갈 수 없다(순환 링크·권한 등, 기존 .git에 git init하지 않는다) — "
                       ".git을 고치거나 지운 뒤 같은 응답으로 다시 계획한다")
GIT_REMOVED = "git init이 만든 .git을 지웠다(이번 실행 전에는 없었다)"
GIT_KEPT = "이번 실행 전부터 있던 .git은 그대로 두었다 — git init이 그 안의 일부를 바꿨을 수 있으니 확인한 뒤 다시 계획한다"
ASIDE_LEFT = "적용은 끝났지만 옮겨 둔 옛 자리를 지우지 못했다: "
# git init이 .git을 만든 뒤 실패하게 하는 환경(잘못된 기본 브랜치 이름)
BAD_BRANCH_ENV = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "init.defaultBranch", "GIT_CONFIG_VALUE_0": "bad..name"}
# root(euid 0)는 읽기 전용 권한을 무시하므로 권한으로 실패를 만드는 테스트를 건너뛴다
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
# PY 설치본의 버전 표지(TS의 package.json 자리): SKILL.md metadata.version + src/cli.py
OLD_SKILL_MD = '---\nname: wiki-desk\nmetadata:\n  version: "0.0.1"\n---\n'
UNKNOWN_VERSION_SKILL_MD = "---\nname: wiki-desk\n---\n"


def io_error(_target: str, _link: str) -> None:
    """비-fallback 시스템 오류로 링크 쓰기를 실패시키는 주입 함수(root에서도 실패한다)"""
    raise OSError(errno.EIO, "i/o error")


def answers_with(over: dict | None = None, extra: dict | None = None) -> dict:
    """추천 응답에 질문별 덮어쓰기를 더한 응답"""
    return {**copy.deepcopy(RECOMMENDED), **(extra or {}),
            "answers": {**copy.deepcopy(RECOMMENDED["answers"]), **(over or {})}}


class _InitCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wd-init-")
        self.root = os.path.join(self.tmp, "demo-project")
        os.mkdir(self.root)
        self.answer_seq = 0

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fresh(self) -> None:
        """반복 테스트의 한 회차마다 새 프로젝트(TS의 beforeEach/afterEach 한 쌍)"""
        self.tearDown()
        self.setUp()

    def write_answers(self, a: dict) -> str:
        file = os.path.join(self.tmp, f"answers-{self.answer_seq}.json")
        self.answer_seq += 1
        with open(file, "wb") as f:
            f.write(stringify(a, 2).encode("utf-8"))
        return file

    def plan(self, a: dict, **extra) -> dict:
        return init_from_answers(self.root, self.write_answers(a), **{"apply": False, "now": NOW, **extra})

    def apply(self, a: dict, **extra) -> dict:
        return init_from_answers(self.root, self.write_answers(a), **{"apply": True, "now": NOW, **extra})

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", str(CLI), *args, "--root", self.root], capture_output=True)

    def put(self, rel: str, data: str) -> None:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8"))

    def read(self, rel: str) -> str:
        with open(os.path.join(self.root, rel), "rb") as f:
            return decode_utf8(f.read())

    def exists(self, rel: str) -> bool:
        try:
            os.lstat(os.path.join(self.root, rel))
        except FileNotFoundError:
            return False
        return True

    def snapshot(self, dir_: str | None = None) -> dict[str, object]:
        """트리 전체(심링크는 대상 문자열, 파일은 바이트) — 쓰기 0건·멱등 확인용"""
        base = dir_ if dir_ is not None else self.root
        out: dict[str, object] = {}

        def walk(rel: str) -> None:
            for name in sorted(os.listdir(os.path.join(base, rel) if rel else base)):
                child = name if rel == "" else f"{rel}/{name}"
                abs_ = os.path.join(base, child)
                if os.path.islink(abs_):
                    out[child] = f"link:{os.readlink(abs_)}"
                elif os.path.isdir(abs_):
                    out[child] = "dir"
                    walk(child)
                else:
                    with open(abs_, "rb") as f:
                        out[child] = f.read()

        walk("")
        return out


class AnswerSchemaTest(_InitCase):
    """응답 스키마(손 검증기)"""

    def test_recommended_passes(self):
        """추천 응답은 통과한다"""
        self.assertEqual(schema_errors(RECOMMENDED, SCHEMA), [])

    def test_rejects_schema_violations(self):
        """필수 누락·enum 밖·추가 키·if/then·minItems·uniqueItems·conflicts 값을 거부한다"""
        def bad(a: object) -> str:
            return "\n".join(schema_errors(a, SCHEMA))

        missing = answers_with()
        del missing["answers"]["charter"]
        self.assertRegex(bad(missing), r"\$\.answers: 필수 키 charter")
        self.assertRegex(bad(answers_with({"root": {"choice": 5}})), r"\$\.answers\.root\.choice: 허용 값")
        self.assertRegex(bad({**answers_with(), "extra": 1}), r"\$: 허용하지 않는 키 extra")
        self.assertRegex(bad(answers_with({"skill_layout": {"choice": 2}})), r"\$\.answers\.skill_layout: 필수 키 hosts")
        self.assertRegex(bad(answers_with({"skill_layout": {"choice": 2, "hosts": []}})), r"hosts: 항목이 1개 이상")
        self.assertRegex(bad(answers_with({"skill_layout": {"choice": 2, "hosts": ["claude", "claude"]}})), r"hosts: 중복 항목")
        self.assertRegex(bad(answers_with({}, {"conflicts": {"AGENTS.md": "replace"}})), r"\$\.conflicts\.AGENTS\.md: 허용 값")
        self.assertRegex(bad(answers_with({"wiki_ingest": {"choice": 4, "rules": [{"folder": "x", "ingest": True}]}})),
                         r"rules\[0\]: 필수 키 authority_rank")
        self.assertRegex(bad(answers_with({"wiki_ingest": {"choice": 4, "rules": [
            {"folder": "x", "ingest": True, "authority_rank": 101, "document_type": "x", "role": "x"}]}})),
            r"authority_rank: 100 이하")

    def test_unsupported_keyword_not_ignored(self):
        """지원하지 않는 스키마 키워드는 조용히 넘기지 않는다"""
        with self.assertRaisesRegex(WikiDeskError, "지원하지 않는 키워드 oneOf"):
            schema_errors({}, {"type": "object", "oneOf": []})


class CrossQuestionTest(_InitCase):
    """질문 사이 조건"""

    def test_docs_root_3_requires_others_3(self):
        """③=3인데 ④·⑤·⑦이 3이 아니면 거부"""
        with self.assertRaisesRegex(WikiDeskError, r"answers\.doc_folders: docs_root가 3"):
            self.plan(answers_with({"docs_root": {"choice": 3}}))

    def test_custom_folder_needs_ingest_rule(self):
        """④ 직접 입력 폴더의 입고 규칙이 없으면 거부"""
        with self.assertRaisesRegex(WikiDeskError, "직접 입력 폴더 notes"):
            self.plan(answers_with({"doc_folders": {"choice": 4, "folders": ["plan", "notes"]}}))

    def test_filename_pattern_needs_named_groups(self):
        """⑤=4 정규식에 named group이 빠지면 거부"""
        with self.assertRaisesRegex(WikiDeskError, "named group 필요: yymmddhh"):
            self.plan(answers_with({"filename_rule": {"choice": 4, "pattern": "^(?<prefix>x)(?<title>.+)\\.md$"}}))

    def test_merge_only_for_three_files(self):
        """merge는 .gitignore·AGENTS.md·CLAUDE.md에만"""
        with self.assertRaisesRegex(WikiDeskError, "merge는"):
            self.plan(answers_with({}, {"conflicts": {"rules/docs.md": "merge"}}))

    def test_cli_answers_and_contract_exclusive(self):
        """CLI: --answers와 --contract를 함께 쓰면 거부, 둘 다 없어도 거부"""
        both = self.cli("init", "--answers", self.write_answers(answers_with()), "--contract", "x.json")
        self.assertNotEqual(both.returncode, 0)
        self.assertRegex(decode_utf8(both.stderr), "함께 쓸 수 없다")
        none = self.cli("init")
        self.assertNotEqual(none.returncode, 0)
        self.assertRegex(decode_utf8(none.stderr), "--contract 또는 --answers 필요")


class RecommendedApplyTest(_InitCase):
    """추천 응답 적용"""

    def test_empty_project_plan_then_apply(self):
        """빈 프로젝트: 계획(충돌 0) → 적용 → 헌장·폴더·링크·계약·git"""
        p = self.plan(RECOMMENDED)
        self.assertEqual(p["conflicts"], [])
        self.assertIsNone(p["blocked"])
        self.assertIs(p["git_init"], True)
        self.assertGreater(p["writes"], 0)
        done = self.apply(RECOMMENDED)
        self.assertIs(done["applied"], True)
        self.assertEqual(self.read("CLAUDE.md"), "@AGENTS.md\n")
        for f in ["interview", "plan", "devlog", "checklist", "report", "request", "response"]:
            self.assertTrue(self.exists(f"docs/{f}/example.md"), f)
        for rel in ["AGENTS.md", "rules/workflow.md", "rules/docs.md", ".gitignore"]:
            self.assertNotRegex(self.read(rel), r"\{\{", rel)
        for rel in ["rules/workflow.md", "rules/docs.md"]:
            self.assertLessEqual(len(self.read(rel).split("\n")) - 1, MAX_RULE_LINES, rel)
        self.assertRegex(self.read("AGENTS.md"), r"python3 skills/wiki-desk/src/cli\.py query")
        self.assertRegex(self.read("rules/workflow.md"), r"`docs/request/`")  # 교환 문서 절
        self.assertEqual(self.read(".gitignore"), "# wiki-desk init\ndocs/*/*\n!docs/*/example.md\n/__llm-wiki/\n# /wiki-desk init\n")
        for link in done["link"]:
            self.assertEqual(link["mode"], "symlink")
            self.assertEqual(os.path.realpath(os.path.join(self.root, link["path"]), strict=True),
                             os.path.realpath(os.path.join(self.root, "skills/wiki-desk"), strict=True))
        self.assertTrue(self.exists("skills/wiki-desk/src/cli.py"))
        self.assertTrue(self.exists(".git"))
        contract = json.loads(self.read("__llm-wiki/contract.json"))
        self.assertEqual(contract["project_name"], "demo-project")
        self.assertEqual([[r["pattern"], r["authority_rank"]] for r in contract["authority_rules"]],
                         [["docs/devlog/**", 100], ["docs/checklist/**", 85], ["docs/plan/**", 55], ["docs/interview/**", 45]])
        self.assertEqual(contract["excluded_roots"],
                         ["docs/checklist/example.md", "docs/devlog/example.md", "docs/interview/example.md", "docs/plan/example.md"])

    def test_reapply_same_answers_writes_nothing(self):
        """같은 응답 재적용: 계획 writes 0, 트리 바이트 불변"""
        self.apply(RECOMMENDED)
        before = self.snapshot()
        again = self.plan(RECOMMENDED)
        self.assertEqual(again["writes"], 0)
        self.assertTrue(all(x["action"] == "unchanged" for x in [*again["create"], *again["link"]]))
        self.assertEqual(again["contract"]["action"], "unchanged")
        self.apply(RECOMMENDED)
        self.assertEqual(self.snapshot(), before)

    def test_ingest_four_workflow_folders_with_ranks(self):
        """입고: 작업 절차 4개만 카드가 되고 권위가 표대로"""
        self.apply(RECOMMENDED)
        for f in ["interview", "plan", "devlog", "checklist", "report", "request", "response"]:
            self.put(f"docs/{f}/{f}_26121310_시험.md", f"# {f} 시험\n\n본문.\n")
        s = sync_wiki(self.root, apply=True, now=NOW, accept_removed=[], relocate=[])
        self.assertEqual(len(s["created"]), 4)
        c = check_wiki(self.root)
        self.assertIs(c["ok"], True)
        self.assertEqual(c["counts"]["needs_review"], 0)

        def rank(f: str) -> str:
            return re.search(r"authority_rank: ([0-9]+)", self.read(f"__llm-wiki/cards/docs/{f}/{f}_26121310_시험.md.card.md")).group(1)

        self.assertEqual([rank(f) for f in ["devlog", "checklist", "plan", "interview"]], ["100", "85", "55", "45"])


class ConflictTest(_InitCase):
    """충돌"""

    def test_existing_agents_blocks_apply(self):
        """기존 AGENTS.md가 다르면 --apply exit 1, conflicts 보고, 쓰기 0건(.git·링크 포함)"""
        self.put("AGENTS.md", "# 내 헌장\n")
        before = self.snapshot()
        r = self.cli("init", "--answers", self.write_answers(RECOMMENDED), "--apply")
        self.assertEqual(r.returncode, 1)
        out = json.loads(decode_utf8(r.stdout))
        self.assertEqual(out["blocked"], "conflicts")
        self.assertIs(out["applied"], False)
        self.assertEqual([[c["path"], c["resolution"]] for c in out["conflicts"]], [["AGENTS.md", None]])
        self.assertEqual(out["conflicts"][0]["allowed"], ["overwrite", "merge", "keep", "abort"])
        self.assertEqual(self.snapshot(), before)

    def test_abort_writes_nothing(self):
        """abort: 쓰기 0건"""
        self.put("rules/docs.md", "내 규칙\n")
        before = self.snapshot()
        p = self.apply(answers_with({}, {"conflicts": {"rules/docs.md": "abort"}}))
        self.assertEqual(p["blocked"], "abort")
        self.assertIs(p["applied"], False)
        self.assertEqual(self.snapshot(), before)

    def test_keep_and_overwrite_then_zero(self):
        """keep·overwrite: 처리대로 쓰고 다시 계획하면 0건"""
        self.put("rules/docs.md", "내 규칙\n")
        self.put("docs/plan/example.md", "옛 예시\n")
        a = answers_with({}, {"conflicts": {"rules/docs.md": "keep", "docs/plan/example.md": "overwrite"}})
        done = self.apply(a)
        self.assertIs(done["applied"], True)
        self.assertEqual(self.read("rules/docs.md"), "내 규칙\n")
        self.assertRegex(self.read("docs/plan/example.md"), r"^# plan\n")
        self.assertEqual(self.plan(a)["writes"], 0)

    def test_resolution_outside_allowed_rejected(self):
        """처리 방식이 허용 목록 밖이면 거부(위키 폴더에 overwrite)"""
        self.put("__llm-wiki/contract.json", "{}\n")
        p = self.plan(RECOMMENDED)
        self.assertEqual([[c["path"], c["allowed"]] for c in p["conflicts"]], [["__llm-wiki", ["keep", "abort"]]])
        with self.assertRaisesRegex(WikiDeskError, "overwrite는 이 충돌에 쓸 수 없다"):
            self.plan(answers_with({}, {"conflicts": {"__llm-wiki": "overwrite"}}))

    def test_canonical_other_version_overwrite(self):
        """정본 자리의 다른 버전 스킬: overwrite면 그 폴더 하나를 실행 중인 스킬로 교체, 다시 계획하면 0건"""
        self.put("skills/wiki-desk/SKILL.md", OLD_SKILL_MD)
        self.put("skills/wiki-desk/src/cli.py", "")
        self.put("skills/wiki-desk/old-only.txt", "옛 파일\n")
        self.put("keep-me.txt", "그대로\n")
        self.assertEqual([[c["path"], c["allowed"]] for c in self.plan(RECOMMENDED)["conflicts"]],
                         [["skills/wiki-desk", ["overwrite", "keep", "abort"]]])
        a = answers_with({}, {"conflicts": {"skills/wiki-desk": "overwrite"}})
        done = self.apply(a)
        self.assertEqual(next(x for x in done["create"] if x["kind"] == "skill")["action"], "overwrite")
        self.assertEqual(self.read("skills/wiki-desk/SKILL.md"), (SKILL / "SKILL.md").read_bytes().decode("utf-8"))
        self.assertIs(self.exists("skills/wiki-desk/old-only.txt"), False)
        self.assertTrue(self.exists("skills/wiki-desk/src/cli.py"))
        self.assertEqual(self.read("keep-me.txt"), "그대로\n")
        self.assertEqual(self.plan(a)["writes"], 0)

    def test_link_place_other_version_overwrite(self):
        """링크 자리의 다른 버전 스킬 폴더: overwrite면 그 폴더를 정본 링크로 교체"""
        self.put(".claude/skills/wiki-desk/SKILL.md", OLD_SKILL_MD)
        self.put(".claude/skills/wiki-desk/src/cli.py", "")
        self.assertEqual([[c["path"], c["allowed"]] for c in self.plan(RECOMMENDED)["conflicts"]],
                         [[".claude/skills/wiki-desk", ["overwrite", "keep", "abort"]]])
        a = answers_with({}, {"conflicts": {".claude/skills/wiki-desk": "overwrite"}})
        self.apply(a)
        self.assertEqual(os.readlink(os.path.join(self.root, ".claude/skills/wiki-desk")), os.path.join("..", "..", "skills", "wiki-desk"))
        self.assertEqual(self.plan(a)["writes"], 0)

    def test_running_skill_place_refuses_overwrite(self):
        """교체하면 실행 중인 스킬 폴더가 지워지는 자리는 overwrite를 받지 않는다"""
        running = os.path.join(self.root, ".claude/skills/wiki-desk")
        shutil.copytree(SKILL, running, ignore=shutil.ignore_patterns("__pycache__"))
        with open(os.path.join(running, "SKILL.md"), "wb") as f:
            f.write(UNKNOWN_VERSION_SKILL_MD.encode("utf-8"))  # 버전 불명: 같은 버전으로 볼 수 없다

        def run_cli(a: dict) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, "-B", os.path.join(running, "src/cli.py"), "init", "--answers",
                                   self.write_answers(a), "--root", self.root], capture_output=True)

        r = run_cli(RECOMMENDED)
        self.assertEqual(r.returncode, 0, decode_utf8(r.stderr))
        out = json.loads(decode_utf8(r.stdout))
        self.assertEqual([[c["path"], c["allowed"]] for c in out["conflicts"]], [[".claude/skills/wiki-desk", ["keep", "abort"]]])
        over = run_cli(answers_with({}, {"conflicts": {".claude/skills/wiki-desk": "overwrite"}}))
        self.assertNotEqual(over.returncode, 0)
        self.assertRegex(decode_utf8(over.stderr), "overwrite는 이 충돌에 쓸 수 없다")
        self.assertTrue(os.path.exists(os.path.join(running, "src/cli.py")))


class MergeTest(_InitCase):
    """혼합(merge)"""

    def test_merge_three_files_idempotent(self):
        """.gitignore·AGENTS.md·CLAUDE.md: 기존 내용 보존 + 블록 하나, 재적용 변경 0"""
        self.put(".gitignore", "node_modules/\n/__llm-wiki/\n")
        self.put("AGENTS.md", "# 내 헌장\n\n내 규칙.\n")
        self.put("CLAUDE.md", "# 클로드 메모\n")
        a = answers_with({}, {"conflicts": {".gitignore": "merge", "AGENTS.md": "merge", "CLAUDE.md": "merge"}})
        first = self.plan(a)
        self.assertEqual(next(c for c in first["conflicts"] if c["path"] == "CLAUDE.md")["reason"], "CLAUDE.md가 @AGENTS.md만이 아니다")
        self.apply(a)
        self.assertEqual(self.read(".gitignore"), "node_modules/\n/__llm-wiki/\n\n# wiki-desk init\ndocs/*/*\n!docs/*/example.md\n# /wiki-desk init\n")
        agents = self.read("AGENTS.md")
        self.assertTrue(agents.startswith("# 내 헌장\n\n내 규칙.\n\n<!-- wiki-desk init -->\n"))
        self.assertEqual(len(agents.split("<!-- wiki-desk init -->")), 2)
        self.assertRegex(agents, r"python3 skills/wiki-desk/src/cli\.py query")
        self.assertEqual(self.read("CLAUDE.md"), "# 클로드 메모\n\n<!-- wiki-desk init -->\n@AGENTS.md\n<!-- /wiki-desk init -->\n")
        before = self.snapshot()
        again = self.plan(a)
        self.assertEqual(again["writes"], 0)
        self.apply(a)
        self.assertEqual(self.snapshot(), before)

    def test_marked_block_replaced_only(self):
        """AGENTS.md 표식 블록이 한 쌍이면 그 블록만 바꾸고 바깥 사용자 줄은 남긴다, 재적용 0건"""
        self.put("AGENTS.md", "# 내 헌장\n\n<!-- wiki-desk init -->\n옛 블록\n<!-- /wiki-desk init -->\n\n아래 사용자 줄\n")
        a = answers_with({}, {"conflicts": {"AGENTS.md": "merge"}})
        self.apply(a)
        agents = self.read("AGENTS.md")
        self.assertTrue(agents.startswith("# 내 헌장\n\n<!-- wiki-desk init -->\n"))
        self.assertTrue(agents.endswith("<!-- /wiki-desk init -->\n\n아래 사용자 줄\n"))
        self.assertNotRegex(agents, "옛 블록")
        before = self.snapshot()
        self.assertEqual(self.plan(a)["writes"], 0)
        self.apply(a)
        self.assertEqual(self.snapshot(), before)

    def test_marker_mismatch_stays_open_conflict(self):
        """AGENTS.md 표식 짝 불일치(${name}): merge를 골라도 쓰지 않고 미정 충돌로 다시 묻는다"""
        cases = [
            ("시작 표식만", "# Mine\n\n<!-- wiki-desk init -->\nUSER RULE 1\nUSER RULE 2\n"),
            ("끝 표식만", "# Mine\nUSER RULE 1\n<!-- /wiki-desk init -->\nUSER RULE 2\n"),
            ("여러 쌍", "<!-- wiki-desk init -->\nUSER RULE 1\n<!-- /wiki-desk init -->\n<!-- wiki-desk init -->\nUSER RULE 2\n<!-- /wiki-desk init -->\n"),
            ("본문에 인용된 표식", "# Mine\n표식은 `<!-- wiki-desk init -->`와 `<!-- /wiki-desk init -->`다.\nUSER RULE 1\n"),
            ("끝이 시작보다 앞", "<!-- /wiki-desk init -->\nUSER RULE 1\n<!-- wiki-desk init -->\n"),
        ]
        for name, body in cases:
            with self.subTest(name=name):
                self.fresh()
                self.put("AGENTS.md", body)
                before = self.snapshot()
                a = answers_with({}, {"conflicts": {"AGENTS.md": "merge"}})
                for _ in range(2):
                    p = self.apply(a)
                    self.assertIs(p["applied"], False)
                    self.assertEqual(p["blocked"], "conflicts")
                    c = next(x for x in p["conflicts"] if x["path"] == "AGENTS.md")
                    self.assertIsNone(c["resolution"])
                    self.assertEqual(c["allowed"], ["overwrite", "keep", "abort"])
                    self.assertRegex(c["reason"], "표식 짝 불일치")
                    self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.read("AGENTS.md"), body)

    def test_claude_with_ref_line_unchanged(self):
        """CLAUDE.md에 @AGENTS.md 줄이 이미 있으면 merge는 그대로 둔다"""
        self.put("CLAUDE.md", "@AGENTS.md\n\n추가 메모\n")
        a = answers_with({}, {"conflicts": {"CLAUDE.md": "merge"}})
        p = self.plan(a)
        self.assertEqual(next(x for x in p["create"] if x["path"] == "CLAUDE.md")["action"], "unchanged")


class LayoutEnvTest(_InitCase):
    """배치·환경"""

    def test_reports_parent_same_name_skills(self):
        """상위 폴더의 같은 이름 스킬을 절대경로로 보고한다"""
        for rel in [".agents/skills/wiki-desk/SKILL.md", ".claude/skills/wiki-desk/SKILL.md"]:
            os.makedirs(os.path.dirname(os.path.join(self.tmp, rel)), exist_ok=True)
            with open(os.path.join(self.tmp, rel), "wb") as f:
                f.write(b"DECOY\n")
        p = self.plan(RECOMMENDED)
        decoys = [os.path.join(self.tmp, ".agents/skills/wiki-desk"), os.path.join(self.tmp, ".claude/skills/wiki-desk")]
        self.assertEqual([x for x in p["parent_skills"] if x.startswith(self.tmp)], decoys)
        self.assertTrue(all(any(w.endswith(d) for w in p["warnings"]) for d in decoys))

    def test_copy_when_symlink_denied(self):
        """링크를 만들 수 없으면 같은 버전 사본(mode copy), 재계획은 unchanged"""
        def deny(_target: str, _link: str) -> None:
            raise OSError(errno.EPERM, "operation not permitted")

        done = self.apply(RECOMMENDED, symlink=deny)
        for link in done["link"]:
            self.assertEqual(link["mode"], "copy")
            self.assertTrue(os.path.isdir(os.path.join(self.root, link["path"])) and not os.path.islink(os.path.join(self.root, link["path"])))
            self.assertEqual(self.read(f"{link['path']}/SKILL.md"), self.read("skills/wiki-desk/SKILL.md"))
        again = self.plan(RECOMMENDED)
        self.assertTrue(all(link["action"] == "unchanged" and link["mode"] == "copy" for link in again["link"]))

    def test_foreign_link_conflict_overwrite(self):
        """다른 곳을 가리키는 링크는 충돌(overwrite 허용), overwrite면 정본 링크로 바꾼다"""
        os.makedirs(os.path.join(self.root, ".claude/skills"))
        os.symlink("../../elsewhere", os.path.join(self.root, ".claude/skills/wiki-desk"))
        self.assertEqual([c["path"] for c in self.plan(RECOMMENDED)["conflicts"]], [".claude/skills/wiki-desk"])
        self.apply(answers_with({}, {"conflicts": {".claude/skills/wiki-desk": "overwrite"}}))
        self.assertEqual(os.readlink(os.path.join(self.root, ".claude/skills/wiki-desk")), os.path.join("..", "..", "skills", "wiki-desk"))

    def test_own_git_repo_and_root_choice_2(self):
        """자체 git 저장소(HEAD 있는 .git·.git 파일)면 git init 하지 않는다, 빈 .git은 저장소가 아니다, ①=2는 경고만"""
        git_dir = os.path.join(self.root, ".git")
        os.mkdir(git_dir)
        self.assertIs(self.plan(RECOMMENDED)["git_init"], True)
        with open(os.path.join(git_dir, "HEAD"), "wb") as f:
            f.write(b"ref: refs/heads/main\n")
        self.assertIs(self.plan(RECOMMENDED)["git_init"], False)
        shutil.rmtree(git_dir)
        with open(git_dir, "wb") as f:
            f.write(b"gitdir: ../elsewhere/.git\n")
        self.assertIs(self.plan(RECOMMENDED)["git_init"], False)
        os.remove(git_dir)
        p = self.plan(answers_with({"root": {"choice": 2}}))
        self.assertIs(p["git_init"], False)
        self.assertIn("자체 git 저장소가 아니다(git init을 하지 않았다)", p["warnings"])

    def test_git_missing_blocks_plan(self):
        """git이 없으면 계획이 blocked(git-init)·경고, --apply는 쓰기 0건·CLI exit 1"""
        empty = tempfile.mkdtemp(prefix="no-git-", dir=self.tmp)
        saved = os.environ["PATH"]
        os.environ["PATH"] = empty
        try:
            p = self.plan(RECOMMENDED)
            self.assertIs(p["git_init"], True)
            self.assertEqual(p["blocked"], "git-init")
            self.assertIn(GIT_UNAVAILABLE, p["warnings"])
            done = self.apply(RECOMMENDED)
            self.assertEqual(done["blocked"], "git-init")
            self.assertIs(done["applied"], False)
            self.assertEqual(os.listdir(self.root), [])
            self.assertEqual(self.cli("init", "--answers", self.write_answers(RECOMMENDED), "--apply").returncode, 1)
            self.assertEqual(os.listdir(self.root), [])
        finally:
            os.environ["PATH"] = saved
        self.assertIsNone(self.plan(answers_with({"root": {"choice": 2}}))["blocked"])

    @unittest.skipIf(IS_ROOT, "root는 읽기 전용 권한을 무시한다")
    def test_git_init_failure_writes_nothing(self):
        """git init이 실패하면(읽기 전용 빈 .git) 쓰기 0건, blocked(git-init)·사유 경고·CLI exit 1"""
        git_dir = os.path.join(self.root, ".git")
        os.mkdir(git_dir)
        os.chmod(git_dir, 0o555)
        try:
            p = self.plan(RECOMMENDED)
            self.assertIs(p["git_init"], True)
            self.assertIsNone(p["blocked"])
            before = self.snapshot()
            done = self.apply(RECOMMENDED)
            self.assertEqual(done["blocked"], "git-init")
            self.assertIs(done["applied"], False)
            self.assertTrue(any(w.startswith("git init 실패(exit ") and "다른 쓰기는 하지 않았다" in w for w in done["warnings"]),
                            "\n".join(done["warnings"]))
            self.assertIn(GIT_KEPT, done["warnings"])
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.cli("init", "--answers", self.write_answers(RECOMMENDED), "--apply").returncode, 1)
            self.assertEqual(self.snapshot(), before)
        finally:
            os.chmod(git_dir, 0o755)

    @unittest.skipIf(IS_ROOT, "root는 읽기 전용 권한을 무시한다")
    def test_write_failure_rolls_back_everything(self):
        """적용 중 쓰기가 실패하면(읽기 전용 .agents) 쓴 것을 모두 되돌린다: 혼합·교체·git init 포함, blocked(apply-failed)·CLI exit 1"""
        self.put("skills/wiki-desk/SKILL.md", OLD_SKILL_MD)
        self.put("skills/wiki-desk/src/cli.py", "")
        self.put("skills/wiki-desk/old-only.txt", "옛 파일\n")
        self.put(".gitignore", "node_modules\n")
        agents = os.path.join(self.root, ".agents")
        os.mkdir(agents)
        os.chmod(agents, 0o555)
        try:
            a = answers_with({}, {"conflicts": {"skills/wiki-desk": "overwrite", ".gitignore": "merge"}})
            p = self.plan(a)
            self.assertIsNone(p["blocked"])
            self.assertIs(p["git_init"], True)
            before = self.snapshot()
            done = self.apply(a)
            self.assertEqual(done["blocked"], "apply-failed")
            self.assertIs(done["applied"], False)
            self.assertTrue(any(w.startswith("적용 실패(.agents/skills/wiki-desk: EACCES) — 이번 적용에서 쓴 것을 모두 되돌렸다")
                                for w in done["warnings"]), "\n".join(done["warnings"]))
            self.assertTrue(all(link["mode"] is None for link in done["link"]))
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.cli("init", "--answers", self.write_answers(a), "--apply").returncode, 1)
            self.assertEqual(self.snapshot(), before)
        finally:
            os.chmod(agents, 0o755)


class ApplyFailureScopeTest(_InitCase):
    """적용 실패의 범위"""

    def setUp(self):
        super().setUp()
        self.saved_env = {k: os.environ.get(k) for k in BAD_BRANCH_ENV}

    def tearDown(self):
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def bad_branch(self) -> None:
        """환경 변수를 더한다(git 자식 프로세스가 물려받고 tearDown이 되돌린다)"""
        os.environ.update(BAD_BRANCH_ENV)

    def test_git_init_failure_removes_new_git(self):
        """git init이 .git을 만든 뒤 실패하면 그 .git을 지우고 다른 쓰기 없음, blocked(git-init)·CLI exit 1"""
        self.bad_branch()
        done = self.apply(RECOMMENDED)
        self.assertEqual(done["blocked"], "git-init")
        self.assertIs(done["applied"], False)
        self.assertTrue(any(w.startswith("git init 실패(exit ") and "다른 쓰기는 하지 않았다" in w for w in done["warnings"]),
                        "\n".join(done["warnings"]))
        self.assertIn(GIT_REMOVED, done["warnings"])
        self.assertEqual(os.listdir(self.root), [])
        r = self.cli("init", "--answers", self.write_answers(RECOMMENDED), "--apply")
        self.assertEqual(r.returncode, 1)
        self.assertIn(GIT_REMOVED, json.loads(r.stdout)["warnings"])
        self.assertEqual(os.listdir(self.root), [])

    def test_git_init_failure_keeps_existing_git(self):
        """이번 실행 전부터 있던 HEAD 없는 .git에서 git init이 실패하면 .git을 그대로 두고 그 사실을 알린다"""
        self.put(".git/config", "[user]\n\tname = keepme\n")
        self.bad_branch()
        done = self.apply(RECOMMENDED)
        self.assertEqual(done["blocked"], "git-init")
        self.assertIn(GIT_KEPT, done["warnings"])
        self.assertNotIn(GIT_REMOVED, done["warnings"])
        self.assertEqual(os.listdir(self.root), [".git"])
        self.assertRegex(self.read(".git/config"), r"name = keepme")

    def test_rollback_inside_empty_git(self):
        """기존 빈 .git에서 적용이 실패하면 .git 안에 새로 생긴 항목까지 모두 되돌린다(apply-failed)"""
        os.mkdir(os.path.join(self.root, ".git"))
        before = self.snapshot()
        done = self.apply(RECOMMENDED, symlink=io_error)
        self.assertEqual(done["blocked"], "apply-failed")
        self.assertTrue(any(w.startswith("적용 실패(.agents/skills/wiki-desk: EIO) — 이번 적용에서 쓴 것을 모두 되돌렸다")
                            for w in done["warnings"]), "\n".join(done["warnings"]))
        self.assertEqual(self.snapshot(), before)

    def test_rollback_reports_existing_git_changes(self):
        """기존 비어 있지 않은 HEAD 없는 .git에서 적용이 실패하면 되돌리지 못한 .git 안의 변경을 알린다"""
        self.put(".git/config", "[user]\n\tname = keepme\n")
        self.put("README.md", "원래\n")
        done = self.apply(RECOMMENDED, symlink=io_error)
        self.assertEqual(done["blocked"], "apply-failed")
        warning = next((w for w in done["warnings"] if w.startswith("적용 실패(.agents/skills/wiki-desk: EIO) — ")), None)
        self.assertIsNotNone(warning, "\n".join(done["warnings"]))
        self.assertNotIn("모두 되돌렸다", warning)
        self.assertIn("이번 실행 전부터 있던 .git 안의 기존 항목(config·hooks 등)을 git init이 바꾼 것은 되돌리지 않았다", warning)
        self.assertEqual(sorted(os.listdir(self.root)), [".git", "README.md"])
        self.assertEqual(os.listdir(os.path.join(self.root, ".git")), ["config"])
        self.assertRegex(self.read(".git/config"), r"name = keepme")

    def test_symlinked_git_is_followed(self):
        """심볼릭 링크 .git은 따라가 판정한다: 저장소면 git init 없음, 저장소가 아니면 blocked(git-init)·링크 대상 그대로"""
        real = os.path.join(self.tmp, "real")
        os.mkdir(real)
        self.assertEqual(subprocess.run(["git", "init", "-q", real]).returncode, 0)
        os.symlink(os.path.join(real, ".git"), os.path.join(self.root, ".git"))
        repo = self.plan(RECOMMENDED)
        self.assertIs(repo["git_init"], False)
        self.assertIsNone(repo["blocked"])
        os.unlink(os.path.join(self.root, ".git"))
        bare = os.path.join(self.tmp, "not-a-repo")
        os.mkdir(bare)
        os.symlink(bare, os.path.join(self.root, ".git"))
        p = self.plan(RECOMMENDED)
        self.assertIs(p["git_init"], False)
        self.assertEqual(p["blocked"], "git-init")
        self.assertIn(GIT_LINK, p["warnings"])
        before = self.snapshot()
        done = self.apply(RECOMMENDED)
        self.assertEqual(done["blocked"], "git-init")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(os.listdir(bare), [])
        self.assertIsNone(self.plan(answers_with({"root": {"choice": 2}}))["blocked"])

    def test_unfollowable_git_link_is_not_repo(self):
        """따라갈 수 없는 링크 .git(순환 ELOOP·중간 경로가 파일 ENOTDIR)은 저장소가 아니다: blocked(git-init)·GIT_LINK, root=2는 진행"""
        plain = os.path.join(self.tmp, "plain-file")
        with open(plain, "w", encoding="utf-8") as f:
            f.write("x\n")
        for target in (".git", os.path.join(plain, "sub")):
            with self.subTest(target=target):
                os.symlink(target, os.path.join(self.root, ".git"))
                p = self.plan(RECOMMENDED)
                self.assertIs(p["git_init"], False)
                self.assertEqual(p["blocked"], "git-init")
                self.assertIn(GIT_LINK, p["warnings"])
                other = self.plan(answers_with({"root": {"choice": 2}}))
                self.assertIsNone(other["blocked"])
                self.assertIn("자체 git 저장소가 아니다(git init을 하지 않았다)", other["warnings"])
                os.unlink(os.path.join(self.root, ".git"))

    @unittest.skipIf(IS_ROOT, "root는 읽기 전용 권한을 무시한다")
    def test_unreadable_git_link_is_not_repo(self):
        """읽을 수 없는 곳을 가리키는 링크 .git(EACCES)은 저장소가 아니다: blocked(git-init)·GIT_LINK"""
        locked = os.path.join(self.tmp, "locked")
        os.makedirs(os.path.join(locked, "inner"))
        os.symlink(os.path.join(locked, "inner"), os.path.join(self.root, ".git"))
        os.chmod(locked, 0o000)
        try:
            p = self.plan(RECOMMENDED)
            self.assertIs(p["git_init"], False)
            self.assertEqual(p["blocked"], "git-init")
            self.assertIn(GIT_LINK, p["warnings"])
        finally:
            os.chmod(locked, 0o755)

    def test_unfollowable_git_head_is_not_repo(self):
        """실제 .git 안의 HEAD를 따라갈 수 없으면(순환 ELOOP) 저장소가 아니다: blocked(git-init)·GIT_HEAD_UNREADABLE, root=2는 진행"""
        os.mkdir(os.path.join(self.root, ".git"))
        os.symlink("HEAD", os.path.join(self.root, ".git", "HEAD"))
        p = self.plan(RECOMMENDED)
        self.assertIs(p["git_init"], False)
        self.assertEqual(p["blocked"], "git-init")
        self.assertIn(GIT_HEAD_UNREADABLE, p["warnings"])
        other = self.plan(answers_with({"root": {"choice": 2}}))
        self.assertIsNone(other["blocked"])
        self.assertIn("자체 git 저장소가 아니다(git init을 하지 않았다)", other["warnings"])

    def test_dangling_git_head_is_not_repo(self):
        """실제 .git 안의 HEAD가 끊긴 링크면(lstat엔 있고 따라가면 없음) 저장소가 아니다: blocked(git-init)·GIT_HEAD_UNREADABLE, root=2는 진행"""
        os.mkdir(os.path.join(self.root, ".git"))
        os.symlink("nowhere", os.path.join(self.root, ".git", "HEAD"))
        p = self.plan(RECOMMENDED)
        self.assertIs(p["git_init"], False)
        self.assertEqual(p["blocked"], "git-init")
        self.assertIn(GIT_HEAD_UNREADABLE, p["warnings"])
        other = self.plan(answers_with({"root": {"choice": 2}}))
        self.assertIsNone(other["blocked"])
        self.assertIn("자체 git 저장소가 아니다(git init을 하지 않았다)", other["warnings"])

    def test_refs_git_head_link_is_repo(self):
        """실제 .git 안의 HEAD가 refs/로 시작하는 링크면 대상 ref가 없어도(unborn·packed-refs) git처럼 저장소다: git init 없음·blocked 없음, root=2도 경고 없음"""
        os.mkdir(os.path.join(self.root, ".git"))
        os.symlink("refs/heads/main", os.path.join(self.root, ".git", "HEAD"))
        p = self.plan(RECOMMENDED)
        self.assertIs(p["git_init"], False)
        self.assertIsNone(p["blocked"])
        self.assertNotIn(GIT_HEAD_UNREADABLE, p["warnings"])
        other = self.plan(answers_with({"root": {"choice": 2}}))
        self.assertIsNone(other["blocked"])
        self.assertNotIn("자체 git 저장소가 아니다(git init을 하지 않았다)", other["warnings"])

    @unittest.skipIf(IS_ROOT, "root는 읽기 전용 권한을 무시한다")
    def test_aside_cleanup_failure_still_applied(self):
        """적용이 끝난 뒤 옮겨 둔 옛 스킬을 지우지 못하면 applied·남은 경로 경고·CLI exit 0"""
        self.put("skills/wiki-desk/SKILL.md", OLD_SKILL_MD)
        self.put("skills/wiki-desk/src/cli.py", "")
        self.put("skills/wiki-desk/locked/f", "x\n")
        skills = os.path.join(self.root, "skills")
        os.chmod(os.path.join(skills, "wiki-desk", "locked"), 0o555)
        try:
            r = self.cli("init", "--answers", self.write_answers(answers_with({}, {"conflicts": {"skills/wiki-desk": "overwrite"}})),
                         "--apply")
            self.assertEqual(r.returncode, 0, decode_utf8(r.stderr))
            done = json.loads(r.stdout)
            self.assertIs(done["applied"], True)
            self.assertIsNone(done["blocked"])
            left = [n for n in os.listdir(skills) if n.startswith(".wiki-desk-aside-")]
            self.assertEqual(len(left), 1)
            self.assertTrue(any(w.startswith(f"{ASIDE_LEFT}{os.path.join(skills, left[0])} (EACCES)") for w in done["warnings"]),
                            "\n".join(done["warnings"]))
            self.assertEqual(self.read("skills/wiki-desk/SKILL.md"), (SKILL / "SKILL.md").read_text(encoding="utf-8"))
        finally:
            for name in os.listdir(skills):
                locked = os.path.join(skills, name, "locked")
                if os.path.isdir(locked):
                    os.chmod(locked, 0o755)


class ChoiceVariantTest(_InitCase):
    """선택지 변형"""

    def test_doc_folders_2(self):
        """④=2: 작업 절차 4개, 교환 문서 절 없음"""
        self.apply(answers_with({"doc_folders": {"choice": 2}}))
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, "docs"))), ["checklist", "devlog", "interview", "plan"])
        self.assertNotRegex(self.read("rules/workflow.md"), "request")
        self.assertRegex(self.read("rules/workflow.md"), r"않는다\.\n\n## 수행 원칙")

    def test_doc_folders_4_custom(self):
        """④=4 직접 입력 폴더: _custom 예시, ⑦=1 rules로 입고·권위"""
        a = answers_with({
            "doc_folders": {"choice": 4, "folders": ["plan", "devlog", "notes"]},
            "wiki_ingest": {"choice": 1, "rules": [{"folder": "notes", "ingest": True, "authority_rank": 30, "document_type": "note", "role": "memo"}]},
        })
        p = self.apply(a)
        self.assertEqual(self.read("docs/notes/example.md").split("\n")[0], "# notes")
        self.assertEqual(p["contract"]["source_roots"], ["docs/devlog", "docs/plan", "docs/notes"])
        self.assertRegex(self.read("rules/docs.md"), r"`docs/notes/` 30")

    def test_filename_rule_3(self):
        """⑤=3: 아무 파일명이나 needs_review 없이 입고"""
        self.apply(answers_with({"filename_rule": {"choice": 3}}))
        self.put("docs/plan/아무이름.md", "# 계획\n")
        sync_wiki(self.root, apply=True, now=NOW, accept_removed=[], relocate=[])
        c = check_wiki(self.root)
        self.assertIs(c["ok"], True)
        self.assertEqual(c["counts"]["needs_review"], 0)
        self.assertRegex(self.read("rules/docs.md"), "정한 규칙이 없다")

    def test_wiki_ingest_2(self):
        """⑦=2: 문서 루트 전체, authority_rules 없음, example.md 제외"""
        p = self.apply(answers_with({"wiki_ingest": {"choice": 2}}))
        self.assertEqual(p["contract"]["source_roots"], ["docs"])
        self.assertEqual(p["contract"]["authority_rules"], [])
        contract = json.loads(self.read("__llm-wiki/contract.json"))
        self.assertEqual(len(contract["excluded_roots"]), 7)

    def test_wiki_ingest_3(self):
        """⑦=3: 계약·위키 없음"""
        p = self.apply(answers_with({"wiki_ingest": {"choice": 3}}))
        self.assertIsNone(p["contract"])
        self.assertIs(self.exists("__llm-wiki"), False)

    def test_charter_2_single_agents(self):
        """⑧=2: AGENTS.md 단일 헌장(제목 내림·문서 안 앵커), rules/ 없음"""
        self.apply(answers_with({"charter": {"choice": 2}}))
        self.assertIs(self.exists("rules"), False)
        agents = self.read("AGENTS.md")
        self.assertEqual(len([line for line in agents.split("\n") if line.startswith("# ")]), 1)
        self.assertRegex(agents, re.compile(r"^## 작업수행규칙$", re.M))
        self.assertRegex(agents, re.compile(r"^### 작업 절차$", re.M))
        self.assertRegex(agents, re.compile(r"^## 문서발행규칙$", re.M))
        self.assertRegex(agents, r"\]\(#문서발행규칙\)")
        self.assertRegex(agents, r"\]\(#작업수행규칙\)")
        self.assertNotRegex(agents, r"\]\((?:rules/)?(?:workflow|docs)\.md\)")
        self.assertRegex(agents, re.compile(r"^## 프로젝트 지식 조회", re.M))
        self.assertRegex(agents, re.compile(r"^interview → plan → devlog → checklist$", re.M))  # 코드 펜스 안은 그대로
        self.assertEqual(self.read("CLAUDE.md"), "@AGENTS.md\n")

    def test_apply_2_excluded_questions_deferred(self):
        """⑨=2: 뺀 질문의 항목은 만들지 않고 deferred에 보고"""
        p = self.apply(answers_with({"apply": {"choice": 2, "exclude": ["charter", "root"]}}))
        self.assertIs(self.exists("AGENTS.md"), False)
        self.assertIs(self.exists(".git"), False)
        self.assertTrue(self.exists("docs/plan/example.md"))
        self.assertEqual(sorted(d["question"] for d in p["deferred"]), ["charter", "root"])

    def test_apply_2_no_source_root_blocked(self):
        """⑨=2 ${name}: 위키 원문 루트가 생기지 않으면 blocked(source-roots), 쓰기 0건, CLI exit 1"""
        cases = [
            ("④를 빼고 ⑦=1", {"apply": {"choice": 2, "exclude": ["doc_folders"]}}),
            ("③·④를 빼고 ⑦=2", {"apply": {"choice": 2, "exclude": ["docs_root", "doc_folders"]}, "wiki_ingest": {"choice": 2}}),
            ("④를 빼고 ⑦=4 rules", {
                "apply": {"choice": 2, "exclude": ["doc_folders"]},
                "wiki_ingest": {"choice": 4, "rules": [{"folder": "plan", "ingest": True, "authority_rank": 50, "document_type": "plan", "role": "plan"}]},
            }),
        ]
        for name, over in cases:
            with self.subTest(name=name):
                self.fresh()
                a = answers_with(over)
                p = self.apply(a)
                self.assertEqual(p["blocked"], "source-roots")
                self.assertIs(p["applied"], False)
                self.assertIsNone(p["contract"])
                self.assertTrue(any(re.search("위키 원문 루트가 생기지 않는다: docs", w) for w in p["warnings"]), "\n".join(p["warnings"]))
                self.assertEqual(os.listdir(self.root), [])
                self.assertEqual(self.cli("init", "--answers", self.write_answers(a), "--apply").returncode, 1)
                self.assertEqual(os.listdir(self.root), [])

    def test_apply_2_existing_ingest_folder_only(self):
        """⑨=2 ④를 빼도 이미 있는 입고 폴더가 있으면 그 폴더만 원문 루트, 적용 뒤 check ok"""
        self.put("docs/plan/plan_26121310_시험.md", "# plan 시험\n\n본문.\n")
        a = answers_with({"apply": {"choice": 2, "exclude": ["doc_folders"]}})
        p = self.apply(a)
        self.assertIsNone(p["blocked"])
        self.assertEqual(p["contract"]["source_roots"], ["docs/plan"])
        self.assertIs(self.exists("docs/devlog"), False)
        sync_wiki(self.root, apply=True, now=NOW, accept_removed=[], relocate=[])
        self.assertIs(check_wiki(self.root)["ok"], True)
        self.assertEqual(self.plan(a)["writes"], 0)

    def test_apply_3_refuses_apply(self):
        """⑨=3: --apply 거절(apply-choice), 쓰기 0건, CLI exit 1"""
        p = self.apply(answers_with({"apply": {"choice": 3}}))
        self.assertEqual(p["blocked"], "apply-choice")
        self.assertIs(p["applied"], False)
        self.assertEqual(os.listdir(self.root), [])
        self.assertEqual(self.cli("init", "--answers", self.write_answers(answers_with({"apply": {"choice": 3}})), "--apply").returncode, 1)
        self.assertEqual(self.cli("init", "--answers", self.write_answers(answers_with({"apply": {"choice": 3}}))).returncode, 0)

    def test_skill_layout_3_and_2(self):
        """②=3: 정본만, 링크 없음 / ②=2 codex·agy: .agents 링크 하나"""
        p = self.apply(answers_with({"skill_layout": {"choice": 3}}))
        self.assertEqual(p["link"], [])
        self.assertIs(self.exists(".claude"), False)
        two = self.plan(answers_with({"skill_layout": {"choice": 2, "hosts": ["codex", "agy"]}}))
        self.assertEqual([link["path"] for link in two["link"]], [".agents/skills/wiki-desk"])

    def test_initial_commit_recorded_only(self):
        """끝(초기 커밋): CLI는 커밋하지 않고 계획에 기록만"""
        p = self.apply(RECOMMENDED)
        self.assertEqual(p["initial_commit"], {"choice": 1, "performed_by": "agent"})
        log = subprocess.run(["git", "-C", self.root, "rev-parse", "--verify", "HEAD"], capture_output=True)
        self.assertNotEqual(log.returncode, 0)


if __name__ == "__main__":
    unittest.main()
