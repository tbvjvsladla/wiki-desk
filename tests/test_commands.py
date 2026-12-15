# 통합 행동: init → sync → query/read/tree → check → remove. 원문 불변·--apply 규율·고아 차단·사용자 수정 보호를 핀한다.
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from commands import check_wiki, init_wiki, query_wiki, read_ref, remove_wiki, status_wiki, sync_wiki, tree_of  # noqa: E402
from jscompat import decode_utf8, stringify  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

HERE = Path(__file__).resolve().parent
CONTRACT = str(HERE / "fixtures" / "contract" / "valid.json")
CLI = str(HERE.parent / "src" / "cli.py")
NOW = "2026-10-14T00:00:00Z"
LATER = "2026-10-15T00:00:00Z"

PLAN_REL = "docs/plan/plan_26100101_멀티턴_전환.md"
DEVLOG_REL = "docs/devlog/devlog_26100102_세션.md"


def card(src: str) -> str:
    return f"__llm-wiki/cards/{src}.card.md"


PLAN = """---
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
"""
DEVLOG = """# 세션 기록

## 결과
임베딩 output_dimensionality 768 적용 완료.
"""
BADNAME = """---
title: "깨진" 제목
---
본문
"""


def _front(text: str, insert: str) -> str:
    """JS `text.replace(/^---\\n/, "---\\n" + insert)`: 문자열 맨 앞의 `---\\n` 뒤에 끼운다."""
    return re.sub(r"\A---\n", lambda _m: "---\n" + insert, text, count=1)


class CommandsCase(unittest.TestCase):
    root = ""

    def setUp(self):
        self._fresh()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _fresh(self):
        """beforeEach: 새 임시 루트에 원문 셋을 둔다(반복 테스트의 각 사례도 새 루트에서 시작한다)."""
        if self.root:
            shutil.rmtree(self.root, ignore_errors=True)
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="wiki-desk-cmd-"))
        self.put(PLAN_REL, PLAN)
        self.put(DEVLOG_REL, DEVLOG)
        self.put("docs/misc/notes.md", BADNAME)

    def path(self, rel: str) -> str:
        return os.path.join(self.root, rel)

    def put(self, rel: str, data: str | bytes) -> None:
        p = self.path(rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)

    def append(self, rel: str, data: str) -> None:
        with open(self.path(rel), "ab") as f:
            f.write(data.encode("utf-8"))

    def read(self, rel: str) -> str:
        with open(self.path(rel), "rb") as f:
            return decode_utf8(f.read())

    def exists(self, rel: str) -> bool:
        return os.path.exists(self.path(rel))

    def snapshot(self, directory: str) -> dict[str, bytes]:
        out: dict[str, bytes] = {}

        def walk(d: str) -> None:
            for e in os.scandir(self.path(d)):
                rel = f"{d}/{e.name}"
                if e.is_dir():
                    walk(rel)
                else:
                    with open(e.path, "rb") as f:
                        out[rel] = f.read()

        if self.exists(directory):
            walk(directory)
        return out

    def init(self) -> None:
        init_wiki(self.root, CONTRACT, apply=True, now=NOW)

    def synced(self) -> None:
        self.init()
        sync_wiki(self.root, apply=True, now=NOW)

    def contract(self) -> dict:
        with open(CONTRACT, "rb") as f:
            return json.loads(decode_utf8(f.read()))

    def write_contract(self, name: str, c: dict) -> str:
        alt = self.path(name)
        with open(alt, "wb") as f:
            f.write(stringify(c).encode("utf-8"))
        return alt


class InitTest(CommandsCase):
    def test_plan_only_writes_nothing(self):
        """기본은 계획만 출력하고 아무것도 쓰지 않는다"""
        r = init_wiki(self.root, CONTRACT, apply=False, now=NOW)
        self.assertIs(r["applied"], False)
        self.assertIn("__llm-wiki/contract.json", r["writes"])
        self.assertFalse(self.exists("__llm-wiki"))

    def test_apply_creates_contract_receipt_gitignore_index_log(self):
        """--apply는 계약·receipt·캐시 제외 .gitignore·index·log를 만든다"""
        self.init()
        self.assertEqual(json.loads(self.read("__llm-wiki/contract.json")), self.contract())
        self.assertRegex(self.read("__llm-wiki/.gitignore"), re.compile(r"^\.cache/$", re.M))
        self.assertTrue(self.exists("__llm-wiki/receipt.json"), "receipt는 추적 대상(캐시 밖)")
        self.assertTrue(self.exists("__llm-wiki/index.md") and self.exists("__llm-wiki/log.md"))

    def test_apply_creates_default_glossary_owned_by_receipt(self):
        """--apply는 기본 glossary.json(auto_extract 켬)을 만들고 receipt에 소유를 기록한다"""
        self.init()
        self.assertEqual(json.loads(self.read("__llm-wiki/glossary.json")), {"schema_version": 1, "auto_extract": True, "manual": []})
        self.assertIn("__llm-wiki/glossary.json", json.loads(self.read("__llm-wiki/receipt.json"))["files"])

    def test_rejects_existing_wiki(self):
        """기존 위키가 있으면 거부한다(덮어쓰기 없음)"""
        self.init()
        with self.assertRaisesRegex(WikiDeskError, "이미 존재"):
            init_wiki(self.root, CONTRACT, apply=True, now=NOW)

    def test_rejects_other_literal_wiki(self):
        """다른 리터럴의 위키(__llm_wiki)가 있어도 거부한다"""
        self.put("__llm_wiki/contract.json", "{}")
        with self.assertRaisesRegex(WikiDeskError, "이미 존재"):
            init_wiki(self.root, CONTRACT, apply=True, now=NOW)
        self.assertFalse(self.exists("__llm-wiki"))


class SyncTest(CommandsCase):
    def test_plan_writes_nothing_apply_one_card_per_source(self):
        """계획은 쓰기 0, 적용은 원문당 카드 1개를 만들고 원문은 불변"""
        self.init()
        before = self.snapshot("docs")
        wiki_before = self.snapshot("__llm-wiki")
        plan = sync_wiki(self.root, apply=False, now=NOW)
        self.assertIs(plan["applied"], False)
        self.assertEqual(len(plan["created"]), 3)
        self.assertEqual(self.snapshot("__llm-wiki"), wiki_before)
        r = sync_wiki(self.root, apply=True, now=NOW)
        self.assertIs(r["applied"], True)
        self.assertEqual(self.snapshot("docs"), before)
        c = self.read(card(PLAN_REL))
        self.assertRegex(c, re.compile(r"^type: plan$", re.M))
        self.assertRegex(c, re.compile(r"^resource: docs/plan/plan_26100101_멀티턴_전환\.md$", re.M))
        self.assertRegex(c, re.compile(r"^description: null$", re.M))  # 원문에 description 없음 → 생성하지 않는다

    def test_rerun_without_change_is_fixed_point(self):
        """변경 없는 재실행은 고정점(쓰기 0, generated.at 유지)"""
        self.synced()
        wiki = self.snapshot("__llm-wiki")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(len(r["created"]) + len(r["updated"]) + len(r["archived"]), 0)
        self.assertEqual(self.snapshot("__llm-wiki"), wiki)

    def test_bad_filename_and_frontmatter_need_review(self):
        """파일명 규칙 위반·frontmatter 파싱 불가는 needs_review로 표면화"""
        self.init()
        r = sync_wiki(self.root, apply=True, now=NOW)
        self.assertEqual(r["needs_review"], ["docs/misc/notes.md"])
        c = self.read(card("docs/misc/notes.md"))
        self.assertRegex(c, re.compile(r"^needs_review: true$", re.M))
        self.assertRegex(c, "파일명 규칙 위반")
        self.assertRegex(c, "frontmatter 파싱 불가")

    def test_unclosed_frontmatter_needs_review(self):
        """frontmatter 닫힘 누락은 명령을 멈추지 않고 needs_review"""
        self.put("docs/plan/plan_26100105_닫힘없음.md", "---\ntitle: x\n본문\n")
        self.init()
        r = sync_wiki(self.root, apply=True, now=NOW)
        self.assertIn("docs/plan/plan_26100105_닫힘없음.md", r["needs_review"])
        self.assertRegex(self.read(card("docs/plan/plan_26100105_닫힘없음.md")), "닫힘")

    def test_non_utf8_source_needs_review_hash_on_raw_bytes(self):
        """UTF-8이 아닌 원문은 needs_review, 해시는 원 바이트 기준이라 check·query·sync가 일치"""
        self.put("docs/plan/plan_26100106_인코딩.md", bytes([0x23, 0x20, 0xB0, 0xA1, 0x0A]))  # "# " + CP949 '가'
        self.init()
        r = sync_wiki(self.root, apply=True, now=NOW)
        self.assertIn("docs/plan/plan_26100106_인코딩.md", r["needs_review"])
        self.assertRegex(self.read(card("docs/plan/plan_26100106_인코딩.md")), "UTF-8")
        self.assertEqual(len(sync_wiki(self.root, apply=True, now=LATER)["updated"]), 0)
        self.assertEqual(check_wiki(self.root)["issues"], [])
        self.assertEqual(query_wiki(self.root, ["멀티턴"])["stale"], [])

    def test_changed_source_updates_only_its_card_and_logs(self):
        """원문이 바뀌면 해당 카드만 갱신하고 log에 기록한다"""
        self.synced()
        self.put(DEVLOG_REL, DEVLOG + "\n추가 줄\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["updated"], [DEVLOG_REL])
        self.assertRegex(self.read("__llm-wiki/log.md"), re.compile(r"^## 2026-10-15$", re.M))

    def test_reserved_source_names_use_concept_card_names(self):
        """예약 파일명 원문(index.md·log.md)도 카드는 concept 이름을 쓴다 — check 통과"""
        self.put("docs/index.md", "---\ntitle: 홈\n---\n# 홈\n")
        self.put("docs/sub/log.md", "# 기록\n")
        self.synced()
        self.assertTrue(self.exists(card("docs/index.md")) and self.exists(card("docs/sub/log.md")))
        self.assertEqual(check_wiki(self.root)["issues"], [])

    def test_uppercase_and_other_suffix_idempotent(self):
        """대문자·다른 접미사 원문도 멱등(재생성 반복 없음)"""
        c = self.contract()
        c["source_suffixes"] = [".md", ".txt"]
        alt = self.write_contract("alt-contract.json", c)
        self.put("docs/UP.MD", "# 대문자\n")
        self.put("docs/note.txt", "메모\n")
        init_wiki(self.root, alt, apply=True, now=NOW)
        sync_wiki(self.root, apply=True, now=NOW)
        again = sync_wiki(self.root, apply=False, now=LATER)
        self.assertEqual(len(again["created"]) + len(again["updated"]), 0)
        os.remove(self.path("docs/note.txt"))
        self.assertEqual(sync_wiki(self.root, apply=False, now=LATER)["orphans_blocked"], ["docs/note.txt"])


class UserEditProtectionTest(CommandsCase):
    def test_human_edited_card_is_protected(self):
        """사람이 고친 카드(본문 메모·verified 키)는 덮어쓰지 않고 protected로 보고"""
        self.synced()
        edited = _front(self.read(card(PLAN_REL)), "verified:\n  by: \"human:ash\"\n  at: \"2026-10-14T09:00:00+09:00\"\n") + "\n사용자 메모\n"
        self.put(card(PLAN_REL), edited)
        self.put(PLAN_REL, PLAN + "\n원문 변경\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["protected"], [card(PLAN_REL)])
        self.assertEqual(self.read(card(PLAN_REL)), edited)
        self.assertNotIn(PLAN_REL, r["updated"])

    def test_added_human_key_updates_and_is_kept(self):
        """도구 형식 그대로 사람 키(reviewed_by)만 추가한 카드는 원문 변경 시 갱신되고 키는 보존, remove는 지우지 않는다"""
        self.synced()
        with_key = _front(self.read(card(PLAN_REL)), "reviewed_by: kim\n")
        self.put(card(PLAN_REL), with_key)
        self.put(PLAN_REL, PLAN + "\n원문 변경\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["protected"], [])
        self.assertEqual(r["updated"], [PLAN_REL])
        after = self.read(card(PLAN_REL))
        self.assertRegex(after, re.compile(r"^reviewed_by: kim$", re.M))
        self.assertEqual(check_wiki(self.root)["issues"], [])  # stale 해소
        self.assertEqual(len(sync_wiki(self.root, apply=True, now=LATER)["writes"]), 0)  # 고정점
        # 원문이 그대로면 사람 키를 더한 것만으로 재기록하지 않는다(키 위치가 달라도)
        top = _front(self.read(card(DEVLOG_REL)), "verified_by: \"human:kim\"\n")
        self.put(card(DEVLOG_REL), top)
        self.assertEqual(len(sync_wiki(self.root, apply=True, now=LATER)["updated"]), 0)
        self.assertEqual(self.read(card(DEVLOG_REL)), top)
        remove_wiki(self.root, apply=True)
        self.assertRegex(self.read(card(PLAN_REL)), re.compile(r"^reviewed_by: kim$", re.M))

    def test_verified_card_reports_reverify(self):
        """사람 확인(verified)이 있는 카드는 원문이 바뀌어도 확인을 새 내용에 옮기지 않는다 — reverify로 보고"""
        self.synced()
        attested = _front(self.read(card(PLAN_REL)), "verified:\n  by: human:ash\n  at: \"2026-10-14T09:00:00+09:00\"\n")
        self.put(card(PLAN_REL), attested)
        self.put(PLAN_REL, PLAN + "\n결정 뒤집힘\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["reverify"], [PLAN_REL])
        self.assertNotIn(PLAN_REL, r["updated"])
        self.assertEqual(self.read(card(PLAN_REL)), attested)
        self.assertTrue(any(i["code"] == "card.stale" and i["path"] == PLAN_REL for i in check_wiki(self.root)["issues"]))

    def test_unrewritable_human_key_is_protected(self):
        """사람 키가 도구 형식으로 다시 쓸 수 없는 모양이면 보호(${name})"""
        for name, line in [
            ("따옴표가 섞인 plain 값 뒤 주석", "reviewer: kim's check # 근거: 3절 표 대조 완료 '중요'"),
            ("인치 표기 뒤 주석", "screen: 27\" monitor # 메모: 표는 \"부록 B\" 참조"),
            ("도구 형식과 다른 따옴표", "reviewed_by: \"kim\""),
            ("카드 본문 제목과 같은 주석 줄", "# 멀티턴 기본값 전환 계획\nreviewed_by: kim"),
        ]:
            with self.subTest(name=name):
                self._fresh()
                self.synced()
                edited = self.read(card(PLAN_REL)).replace("\n---\n", f"\n{line}\n---\n", 1)
                self.put(card(PLAN_REL), edited)
                self.put(PLAN_REL, PLAN + "\n원문 변경\n")
                r = sync_wiki(self.root, apply=True, now=LATER)
                self.assertIn(card(PLAN_REL), r["protected"])
                self.assertEqual(self.read(card(PLAN_REL)), edited)

    def test_human_key_plus_tool_key_edit_is_protected(self):
        """사람 키를 더하면서 도구 키(description)도 고친 카드는 보호(원문 변경 ${sourceChanged})"""
        for source_changed in (False, True):
            with self.subTest(sourceChanged=source_changed):
                self._fresh()
                self.synced()
                # 도구 출력 형식 그대로(따옴표 없이) 고쳐야 무손실 검사를 통과해 pureSha 가드까지 도달한다
                edited = re.sub(r"^description: null$", lambda _m: "description: 사람 설명", self.read(card(PLAN_REL)), count=1, flags=re.M)
                edited = _front(edited, "reviewed_by: kim\n")
                self.put(card(PLAN_REL), edited)
                if source_changed:
                    self.put(PLAN_REL, PLAN + "\n원문 변경\n")
                r = sync_wiki(self.root, apply=True, now=LATER)
                self.assertIn(card(PLAN_REL), r["protected"])
                self.assertNotIn(PLAN_REL, r["updated"])
                self.assertEqual(self.read(card(PLAN_REL)), edited)

    def test_yaml_comment_in_frontmatter_is_protected(self):
        """사람이 frontmatter에 YAML 주석을 남긴 카드는 사람 글로 보고 보호한다(주석 유실 방지)"""
        self.synced()
        with_comment = _front(self.read(card(PLAN_REL)), "verified:\n  by: \"human:ash\" # 확인 메모\n  at: \"2026-10-14T09:00:00+09:00\"\n")
        self.put(card(PLAN_REL), with_comment)
        self.put(PLAN_REL, PLAN + "\n원문 변경\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["protected"], [card(PLAN_REL)])
        self.assertEqual(self.read(card(PLAN_REL)), with_comment)

    def test_human_key_card_keeps_ownership_after_remove(self):
        """remove 뒤에도 사람 키 카드는 소유 기록이 남아 원문 변경 시 계속 갱신된다"""
        self.synced()
        self.put(card(PLAN_REL), _front(self.read(card(PLAN_REL)), "reviewed_by: kim\n"))
        remove_wiki(self.root, apply=True)
        self.assertTrue(self.exists(card(PLAN_REL)))
        self.put(PLAN_REL, PLAN + "\n원문 변경\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(r["protected"], [])
        self.assertIn(PLAN_REL, r["updated"])
        self.assertRegex(self.read(card(PLAN_REL)), re.compile(r"^reviewed_by: kim$", re.M))

    def test_overflowing_float_does_not_stop_sync(self):
        """frontmatter의 넘치는 실수(1e999)도 sync를 멈추지 않는다"""
        self.put("docs/plan/plan_26100110_큰수.md", "---\nversion: 1e999\n---\n# 큰수\n")
        self.init()
        r = sync_wiki(self.root, apply=True, now=NOW)
        self.assertIn("docs/plan/plan_26100110_큰수.md", r["created"])
        self.assertRegex(self.read(card("docs/plan/plan_26100110_큰수.md")), "1e999")

    def test_human_edited_index_is_kept(self):
        """사람이 고친 index.md도 보존하고 remove가 지우지 않는다"""
        self.synced()
        self.put("__llm-wiki/index.md", self.read("__llm-wiki/index.md") + "\n사용자 추가 섹션\n")
        self.put("docs/plan/plan_26100107_신규.md", "# 신규\n")
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertIn("__llm-wiki/index.md", r["protected"])
        self.assertRegex(self.read("__llm-wiki/index.md"), "사용자 추가 섹션")
        remove_wiki(self.root, apply=True)
        self.assertRegex(self.read("__llm-wiki/index.md"), "사용자 추가 섹션")

    def test_missing_receipt_rejects_sync_apply(self):
        """receipt가 없으면 sync 적용을 거부한다(소유 근거 없음)"""
        self.synced()
        os.remove(self.path("__llm-wiki/receipt.json"))
        with self.assertRaisesRegex(WikiDeskError, "receipt"):
            sync_wiki(self.root, apply=True, now=LATER)


class OrphanTest(CommandsCase):
    def orphaned(self) -> None:
        self.synced()
        os.remove(self.path(DEVLOG_REL))

    def test_orphan_blocks_apply_and_new_cards(self):
        """고아가 있으면 적용 거부 — 신규 원문 카드도 만들지 않는다(쓰기 0)"""
        self.orphaned()
        self.put("docs/plan/plan_26100108_새것.md", "# 새것\n")
        wiki = self.snapshot("__llm-wiki")
        self.assertEqual(sync_wiki(self.root, apply=False, now=LATER)["orphans_blocked"], [DEVLOG_REL])
        with self.assertRaisesRegex(WikiDeskError, "고아"):
            sync_wiki(self.root, apply=True, now=LATER)
        self.assertEqual(self.snapshot("__llm-wiki"), wiki)

    def test_accept_moves_to_archive_byte_preserved(self):
        """명시 수용 시 archive로 바이트 보존 이동"""
        self.orphaned()
        before = self.read(card(DEVLOG_REL))
        r = sync_wiki(self.root, apply=True, now=LATER, accept_removed=[DEVLOG_REL])
        self.assertEqual(r["archived"], [DEVLOG_REL])
        self.assertFalse(self.exists(card(DEVLOG_REL)))
        self.assertEqual(self.read(f"__llm-wiki/archive/{DEVLOG_REL}.card.md"), before)

    def test_relocate_archives_old_creates_new_and_logs(self):
        """relocate는 옛 카드를 보존 이동하고 새 경로 카드를 만들며 log에 이동을 기록"""
        self.synced()
        neu = "docs/devlog/devlog_26100103_세션.md"
        os.rename(self.path(DEVLOG_REL), self.path(neu))
        r = sync_wiki(self.root, apply=True, now=LATER, relocate=[(DEVLOG_REL, neu)])
        self.assertEqual(r["archived"], [DEVLOG_REL])
        self.assertIn(neu, r["created"])
        self.assertRegex(self.read("__llm-wiki/log.md"), r"devlog_26100102_세션\.md → docs/devlog/devlog_26100103_세션\.md")

    def test_rejects_keep_wiki_unchanged(self):
        """거부: ${name} — 위키 불변"""
        rejects = [
            ("고아가 아닌 수용 지정", lambda: {"accept_removed": [PLAN_REL]}, "고아가 아님"),
            ("수용 지정 중복", lambda: {"accept_removed": [DEVLOG_REL, DEVLOG_REL]}, "중복"),
            ("accept와 relocate에 같은 경로", lambda: {"accept_removed": [DEVLOG_REL], "relocate": [(DEVLOG_REL, PLAN_REL)]}, "중복"),
            ("relocate 목적지가 원문 범위 밖", lambda: {"relocate": [(DEVLOG_REL, "docs/none.md")]}, "원문 범위"),
            ("안전하지 않은 경로", lambda: {"accept_removed": ["../x.md"]}, "경로"),
        ]
        for name, opts, msg in rejects:
            with self.subTest(name=name):
                self._fresh()
                self.orphaned()
                wiki = self.snapshot("__llm-wiki")
                with self.assertRaisesRegex(WikiDeskError, msg):
                    sync_wiki(self.root, apply=True, now=LATER, **opts())
                self.assertEqual(self.snapshot("__llm-wiki"), wiki)

    def test_rejects_existing_archive_file(self):
        """거부: archive 위치에 이미 파일이 있으면 덮어쓰지 않는다"""
        self.orphaned()
        self.put(f"__llm-wiki/archive/{DEVLOG_REL}.card.md", "이전 보존본\n")
        with self.assertRaisesRegex(WikiDeskError, "보존 위치"):
            sync_wiki(self.root, apply=True, now=LATER, accept_removed=[DEVLOG_REL])
        self.assertEqual(self.read(f"__llm-wiki/archive/{DEVLOG_REL}.card.md"), "이전 보존본\n")


class QueryReadTreeTest(CommandsCase):
    def test_query_returns_spans_and_or_variants(self):
        """질의는 path:L-L span을 돌려주고, 변형 질의(OR)를 받는다"""
        self.synced()
        r = query_wiki(self.root, ["임베딩 차원", "output_dimensionality"])
        paths = [x["path"] for x in r["results"]]
        self.assertIn(PLAN_REL, paths)
        self.assertIn(DEVLOG_REL, paths)
        plan_hit = next(x for x in r["results"] if x["path"] == PLAN_REL)
        self.assertRegex(plan_hit["spans"][0]["ref"], r"^docs/plan/plan_26100101_멀티턴_전환\.md:[0-9]+-[0-9]+\Z")
        self.assertRegex(read_ref(self.root, plan_hit["spans"][0]["ref"])["text"], "임베딩 차원")
        self.assertEqual(plan_hit["spans"][0]["heading_path"][-1], "결정")

    def test_output_key_contract_and_tokens(self):
        """출력 키 계약과 query_tokens·unmatched_tokens"""
        self.synced()
        r = query_wiki(self.root, ["멀티턴 zzqqxx"])
        self.assertEqual(sorted(r.keys()), [
            "corpus", "elapsed_ms", "expanded_terms", "index_cache_reset", "index_rebuilt", "invalid_cards", "missing_cards",
            "query_tokens", "related", "results", "stale", "terms", "unmatched_tokens",
        ])
        self.assertIn("zzqqxx", r["unmatched_tokens"])
        self.assertEqual(sorted(r["results"][0].keys()), ["authority_rank", "lines_total", "match_lines", "path", "score", "spans", "title"])

    def test_query_without_indexable_tokens_rejected(self):
        """색인 가능한 토큰이 없는 질의는 거부(빈 결과와 구분)"""
        self.synced()
        with self.assertRaisesRegex(WikiDeskError, "토큰"):
            query_wiki(self.root, ["a", "#"])

    def test_limit_above_result_limit(self):
        """--limit이 result_limit보다 커도 그 수만큼 돌려준다"""
        self.init()
        for i in range(13):
            self.put(f"docs/plan/plan_261001{str(i).rjust(2, '0')}_공통{i}.md", f"# 공통어휘 {i}\n")
        sync_wiki(self.root, apply=True, now=NOW)
        self.assertEqual(len(query_wiki(self.root, ["공통어휘"])["results"]), 10)  # fixture result_limit
        self.assertEqual(len(query_wiki(self.root, ["공통어휘"], 13)["results"]), 13)

    def test_frontmatter_only_values_searchable(self):
        """frontmatter에만 있는 관례 값(source_meta·source_meta_unknown)도 검색된다"""
        self.put("docs/plan/plan_26100109_메타.md", "---\ntitle: 메타\nouroboros_seed_id: seed_b061f7a39e47\ntags: [zebraword]\n---\n# 본문\n내용\n")
        self.synced()
        self.assertEqual(query_wiki(self.root, ["seed_b061f7a39e47"])["results"][0]["path"], "docs/plan/plan_26100109_메타.md")
        self.assertEqual(query_wiki(self.root, ["zebraword"])["results"][0]["path"], "docs/plan/plan_26100109_메타.md")

    def test_query_writes_only_cache(self):
        """질의는 카드를 쓰지 않고, 파생 캐시만 cache_dir에 만든다"""
        self.synced()
        cards = self.snapshot("__llm-wiki/cards")
        query_wiki(self.root, ["멀티턴"])
        self.assertEqual(self.snapshot("__llm-wiki/cards"), cards)
        self.assertTrue(self.exists("__llm-wiki/.cache/index.json"))

    def test_newer_source_listed_stale(self):
        """원문이 카드보다 새로우면 stale 목록에 표시한다"""
        self.synced()
        self.put(PLAN_REL, PLAN + "\n멀티턴 추가 메모\n")
        self.assertIn(PLAN_REL, query_wiki(self.root, ["멀티턴"])["stale"])

    def test_invalid_card_reported_query_continues(self):
        """손상 카드는 질의를 멈추지 않고 invalid_cards로 보고"""
        self.synced()
        self.put(card(PLAN_REL), re.sub(r"^type: plan\n", "", self.read(card(PLAN_REL)), count=1, flags=re.M))
        r = query_wiki(self.root, ["멀티턴"])
        self.assertIn(PLAN_REL, r["invalid_cards"])
        self.assertTrue(any(x["path"] == PLAN_REL for x in r["results"]))  # 원문 검색은 계속된다

    def test_read_allows_only_source_ranges(self):
        """read는 원문 범위만 허용한다(범위 밖·원문 외 경로 거부)"""
        self.init()
        self.assertRegex(read_ref(self.root, f"{DEVLOG_REL}:3-4")["text"], r"^## 결과")
        with self.assertRaisesRegex(WikiDeskError, "범위"):
            read_ref(self.root, f"{DEVLOG_REL}:3-99")
        with self.assertRaisesRegex(WikiDeskError, "원문 범위 밖"):
            read_ref(self.root, "__llm-wiki/contract.json:1-2")

    def test_tree_returns_heading_ranges(self):
        """tree는 헤딩 줄범위를 돌려준다"""
        self.init()
        titles = stringify(tree_of(self.root, PLAN_REL))
        self.assertRegex(titles, '"배경"')
        self.assertRegex(titles, '"결정"')


LONG_REL = "docs/plan/plan_26100106_긴문서.md"
LONG = "\n".join(["# 긴 문서", "", "## 배경", "서문 문단이다.", "", "## 설정", "임베딩 차원은 768로 둔다.", "", "다른 문단.", "",
                  "## 부록", "부록에서 임베딩 차원을 다시 적는다.", "", "임베딩 차원 표기는 같다.", ""])


def _flat(nodes: list) -> list:
    return [m for n in nodes for m in [n, *_flat(n["children"])]]


class MoreToReadTest(CommandsCase):
    """P1a 더 읽을 곳 안내(lines_total·section·match_lines)"""

    def with_contract(self, mutate) -> None:
        c = self.contract()
        mutate(c)
        alt = self.write_contract("alt-contract.json", c)
        init_wiki(self.root, alt, apply=True, now=NOW)
        sync_wiki(self.root, apply=True, now=NOW)

    def test_lines_total_and_section(self):
        """결과마다 문서 총 줄 수, 구간마다 소속 절(제목·시작·끝)"""
        self.put(LONG_REL, LONG)
        self.synced()
        hit = next(x for x in query_wiki(self.root, ["임베딩 차원"])["results"] if x["path"] == LONG_REL)
        self.assertEqual(hit["lines_total"], len(LONG.split("\n")))
        tree = tree_of(self.root, LONG_REL)
        for sp in hit["spans"]:
            self.assertTrue(sp["section"]["start"] <= sp["start"] and sp["end"] <= sp["section"]["end"], stringify(sp))
            self.assertTrue(any(n["title"] == sp["section"]["heading"] and n["start"] == sp["section"]["start"]
                                and n["end"] == sp["section"]["end"] for n in _flat(tree)))

    def test_match_lines_refs_outside_spans(self):
        """match_lines: 구간 밖에서 질의어가 나온 줄을 인용 가능한 ref(path:N-N)로, 줄 순서대로 최대 match_lines_max개"""
        self.put(LONG_REL, LONG)

        def mutate(c):
            c["search"]["spans_per_result"] = 1
            c["search"]["match_lines_max"] = 10

        self.with_contract(mutate)
        hit = next(x for x in query_wiki(self.root, ["임베딩 차원"])["results"] if x["path"] == LONG_REL)

        def in_span(n: int) -> bool:
            return any(sp["start"] <= n <= sp["end"] for sp in hit["spans"])

        self.assertTrue(len(hit["match_lines"]) > 0)
        lines = []
        for ref in hit["match_lines"]:
            m = re.fullmatch(r"(.+):([0-9]+)-([0-9]+)", ref)
            self.assertEqual(m.group(1), LONG_REL)
            self.assertEqual(m.group(2), m.group(3), "한 줄도 시작-끝 형식")
            lines.append(int(m.group(2)))
        self.assertEqual(lines, sorted(lines))
        for i, n in enumerate(lines):
            self.assertFalse(in_span(n))
            self.assertRegex(LONG.split("\n")[n - 1], "임베딩|차원")
            self.assertEqual(read_ref(self.root, hit["match_lines"][i])["text"], LONG.split("\n")[n - 1], "ref 그대로 read 가능")

    def test_match_lines_max_cuts_and_zero_empty(self):
        """match_lines_max는 개수를 자르고, 0이면 빈 목록이다(knob 거동)"""
        self.put(LONG_REL, LONG)

        def knob(n: int):
            def mutate(c):
                c["search"]["spans_per_result"] = 1
                c["search"]["match_lines_max"] = n
            return mutate

        self.with_contract(knob(1))
        hit = next(x for x in query_wiki(self.root, ["임베딩 차원"])["results"] if x["path"] == LONG_REL)
        self.assertEqual(len(hit["match_lines"]), 1)
        shutil.rmtree(self.path("__llm-wiki"))
        self.with_contract(knob(0))
        hit = next(x for x in query_wiki(self.root, ["임베딩 차원"])["results"] if x["path"] == LONG_REL)
        self.assertEqual(hit["match_lines"], [])


OLD = "docs/plan/plan_26100107_설정.md"
NEW = "docs/devlog/devlog_26100209_설정교체.md"
REQ = "docs/request/request_26100108_검토.md"


class RelatedTest(CommandsCase):
    """P2 관련·이후 문서 칸(related)"""

    def setUp(self):
        super().setUp()
        self.put(OLD, "# 설정\n`persist_dir` 값은 data/faiss 로 둔다.\n")
        self.put(NEW, "# 교체\npersist_dir 는 쓰이지 않아 index_cache 로 대체했다.\n")
        self.put(REQ, "# 검토\nplan_26100107 을 검토해 달라.\n")

    def test_related_later_and_referred_by(self):
        """결과 구간의 식별자를 다룬 이후 문서와 피참조 문서를 이유와 함께 알려 준다"""
        self.synced()
        r = query_wiki(self.root, ["persist_dir data faiss 둔다"], 1)
        self.assertEqual(r["results"][0]["path"], OLD)
        by = {x["path"]: x for x in r["related"]}
        self.assertEqual(by[NEW]["reason"], "later_same_identifier")
        self.assertEqual(by[NEW]["shared"], ["persist_dir"])
        self.assertEqual(by[NEW]["date"], "26100209")
        self.assertEqual(by[REQ]["reason"], "referred_by")
        self.assertEqual(by[NEW]["via"], OLD)

    def test_related_max_knob(self):
        """related_max는 칸 크기를 정하고(0이면 빈 칸), 결과 순위는 바꾸지 않는다(knob 거동)"""
        def run(n: int):
            c = self.contract()
            c["search"]["related_max"] = n
            alt = self.write_contract(f"alt-{n}.json", c)
            shutil.rmtree(self.path("__llm-wiki"), ignore_errors=True)
            init_wiki(self.root, alt, apply=True, now=NOW)
            sync_wiki(self.root, apply=True, now=NOW)
            return query_wiki(self.root, ["persist_dir data faiss 둔다"], 1)

        off = run(0)
        one = run(1)
        five = run(5)
        self.assertEqual(off["related"], [])
        self.assertEqual(len(one["related"]), 1)
        self.assertTrue(len(five["related"]) >= 2)
        self.assertEqual([x["path"] for x in off["results"]], [x["path"] for x in five["results"]])


class WithTextTest(CommandsCase):
    """query --with-text"""

    def test_without_flag_no_text_key(self):
        """플래그가 없으면 span 키는 기존 그대로(text 없음)"""
        self.synced()
        for r in query_wiki(self.root, ["임베딩 차원"])["results"]:
            for s in r["spans"]:
                self.assertEqual(sorted(s.keys()), ["end", "heading_path", "ref", "section", "start"])

    def test_with_flag_text_equals_read(self):
        """켜면 각 span에 read와 같은 원문 text가 붙고, 구간은 span_max_lines 이하다"""
        self.synced()
        r = query_wiki(self.root, ["임베딩 차원", "output_dimensionality"], None, with_text=True)
        self.assertTrue(len(r["results"]) > 0)
        for hit in r["results"]:
            for s in hit["spans"]:
                self.assertEqual(s["text"], read_ref(self.root, s["ref"])["text"])
                self.assertTrue(s["end"] - s["start"] + 1 <= 40)  # fixture span_max_lines


GLOSSARY = "__llm-wiki/glossary.json"


class GlossaryExpansionTest(CommandsCase):
    """glossary.json 질의 확장"""

    def setUp(self):
        super().setUp()
        self.put("docs/plan/plan_26100103_분석기.md", "# 분석\n형태소 분석기는 쓰지 않는다.\n")
        self.put("docs/plan/plan_26100104_정의.md", "# 정의\n토크나이저(tokenizer)는 음절 bigram이다.\n")
        self.put("docs/plan/plan_26100105_메모.md", "# 메모\n토크나이저 교체를 검토했다.\n")

    def glossary(self, auto: bool, manual: list) -> None:
        self.put(GLOSSARY, stringify({"schema_version": 1, "auto_extract": auto, "manual": manual}))

    @staticmethod
    def paths(r: dict) -> list[str]:
        return [x["path"] for x in r["results"]]

    def test_no_file_no_expansion(self):
        """파일이 없으면 확장하지 않고 출력 키도 그대로다"""
        self.synced()
        os.remove(self.path(GLOSSARY))
        r = query_wiki(self.root, ["morphological analyzer"])
        self.assertNotIn("expanded_terms", r)
        self.assertNotIn("docs/plan/plan_26100103_분석기.md", self.paths(r))

    def test_manual_bundle_expands(self):
        """수동 묶음으로 다른 표기의 문서를 찾고 expanded_terms를 보고한다"""
        self.synced()
        self.glossary(False, [["형태소 분석기", "morphological analyzer"]])
        r = query_wiki(self.root, ["morphological analyzer"])
        self.assertEqual(r["expanded_terms"], ["형태소 분석기"])
        self.assertIn("docs/plan/plan_26100103_분석기.md", self.paths(r))

    def test_auto_extract_parenthesized_pairs(self):
        """auto_extract는 말뭉치의 괄호 병기 쌍으로 확장한다(끄면 확장 없음)"""
        self.synced()
        self.glossary(False, [])
        self.assertNotIn("docs/plan/plan_26100105_메모.md", self.paths(query_wiki(self.root, ["tokenizer"])))
        self.glossary(True, [])
        r = query_wiki(self.root, ["tokenizer"])
        self.assertEqual(r["expanded_terms"], ["토크나이저"])
        self.assertIn("docs/plan/plan_26100105_메모.md", self.paths(r))

    def test_malformed_glossary_rejects_query(self):
        """형식이 틀린 glossary.json은 질의를 거부한다(fail-fast)"""
        self.synced()
        self.put(GLOSSARY, "{broken")
        with self.assertRaisesRegex(WikiDeskError, "glossary"):
            query_wiki(self.root, ["멀티턴"])


class CheckStatusTest(CommandsCase):
    """check·status"""

    def test_clean_after_sync(self):
        """동기화 직후 OKF 위반 0·누락/고아/stale 0"""
        self.synced()
        r = check_wiki(self.root)
        self.assertEqual(r["issues"], [])
        self.assertIs(r["ok"], True)
        self.assertEqual(r["counts"]["needs_review"], 1)

    def test_reports_missing_stale_orphan(self):
        """누락·stale·고아를 각각 보고한다"""
        self.synced()
        self.put("docs/plan/plan_26100104_신규.md", "# 신규\n")
        self.put(PLAN_REL, PLAN + "\n변경\n")
        os.remove(self.path(DEVLOG_REL))
        codes = sorted(f"{i['code']} {i['path']}" for i in check_wiki(self.root)["issues"])
        self.assertEqual(codes, [
            "card.missing docs/plan/plan_26100104_신규.md",
            f"card.orphan {DEVLOG_REL}",
            f"card.stale {PLAN_REL}",
        ])

    def test_invalid_card_reported_check_continues(self):
        """손상 카드는 card.invalid로 보고하고 검사를 계속한다"""
        self.synced()
        self.put(card(PLAN_REL), re.sub(r"^needs_review: false$", "needs_review: maybe", self.read(card(PLAN_REL)), count=1, flags=re.M))
        self.put("docs/plan/plan_26100104_신규.md", "# 신규\n")
        codes = sorted(i["code"] for i in check_wiki(self.root)["issues"])
        self.assertIn("card.invalid", codes)
        self.assertIn("card.missing", codes)

    def test_unrecognized_file_in_cards(self):
        """카드 디렉터리의 규칙 밖 파일은 card.unrecognized"""
        self.synced()
        self.put("__llm-wiki/cards/docs/mine.md", "---\ntype: note\n---\n# 내 메모\n")
        self.assertTrue(any(i["code"] == "card.unrecognized" for i in check_wiki(self.root)["issues"]))

    def test_status_counts(self):
        """status는 카드·원문 수를 요약한다"""
        self.synced()
        s = status_wiki(self.root)
        self.assertEqual(s["sources"], 3)
        self.assertEqual(s["cards"], 3)


class RemoveTest(CommandsCase):
    def test_plan_then_apply_removes_only_owned_unchanged(self):
        """기본은 계획만(쓰기 0), 적용은 소유·미변경 생성물과 캐시만 지우고 계약·수정 카드·사용자 파일·원문 보존"""
        self.synced()
        query_wiki(self.root, ["멀티턴"])
        self.append(card(PLAN_REL), "\n사용자 메모\n")
        self.put("__llm-wiki/cards/notes/mine.md", "내 파일\n")
        before = self.snapshot("docs")
        wiki = self.snapshot("__llm-wiki")
        plan = remove_wiki(self.root, apply=False)
        self.assertIs(plan["applied"], False)
        self.assertIn(card(PLAN_REL), plan["preserved"])
        self.assertEqual(self.snapshot("__llm-wiki"), wiki)
        remove_wiki(self.root, apply=True)
        self.assertTrue(self.exists("__llm-wiki/contract.json"))
        self.assertTrue(self.exists(card(PLAN_REL)))
        self.assertTrue(self.exists("__llm-wiki/cards/notes/mine.md"))
        self.assertFalse(self.exists(card(DEVLOG_REL)))
        self.assertFalse(self.exists("__llm-wiki/.cache"))
        self.assertEqual(self.snapshot("docs"), before)

    def test_forged_receipt_rejected(self):
        """receipt 위조(${name})는 입력 계약 거부 — 원문 불변"""
        for name, forged in [("원문 경로", PLAN_REL), ("루트 밖 경로", "../outside.md"), ("위키 안이지만 해시 아님", "__llm-wiki/x.md")]:
            with self.subTest(name=name):
                self._fresh()
                self.synced()
                receipt = json.loads(self.read("__llm-wiki/receipt.json"))
                receipt["files"][forged] = "not-a-hash" if forged == "__llm-wiki/x.md" else "0" * 64
                self.put("__llm-wiki/receipt.json", stringify(receipt))
                before = self.snapshot("docs")
                with self.assertRaisesRegex(WikiDeskError, "receipt"):
                    remove_wiki(self.root, apply=True)
                self.assertEqual(self.snapshot("docs"), before)

    def test_cache_subdirectory_does_not_stop_remove(self):
        """cache_dir에 하위 디렉터리가 있어도 제거가 멈추지 않는다"""
        self.synced()
        query_wiki(self.root, ["멀티턴"])
        os.mkdir(self.path("__llm-wiki/.cache/sub"))
        remove_wiki(self.root, apply=True)
        self.assertFalse(self.exists(card(DEVLOG_REL)))


class OwnershipMoveTest(CommandsCase):
    """소유권 이동·제거 후 재동기화"""

    def test_edited_orphan_card_kept_after_move(self):
        """사람이 고친 고아 카드는 보존 이동(${mode}) 후에도 remove가 지우지 않는다"""
        for mode in ("accept", "relocate"):
            with self.subTest(mode=mode):
                self._fresh()
                self.synced()
                self.append(card(DEVLOG_REL), "\n사람이 쓴 메모\n")
                neu = "docs/devlog/devlog_26100103_세션.md"
                if mode == "accept":
                    os.remove(self.path(DEVLOG_REL))
                    sync_wiki(self.root, apply=True, now=LATER, accept_removed=[DEVLOG_REL])
                else:
                    os.rename(self.path(DEVLOG_REL), self.path(neu))
                    sync_wiki(self.root, apply=True, now=LATER, relocate=[(DEVLOG_REL, neu)])
                archived = f"__llm-wiki/archive/{DEVLOG_REL}.card.md"
                self.assertIn(archived, remove_wiki(self.root, apply=False)["preserved"])
                remove_wiki(self.root, apply=True)
                self.assertRegex(self.read(archived), "사람이 쓴 메모")

    def test_unedited_orphan_archive_removed(self):
        """미수정 고아 카드의 보존본은 계속 소유물로 남아 remove가 지운다"""
        self.synced()
        os.remove(self.path(DEVLOG_REL))
        sync_wiki(self.root, apply=True, now=LATER, accept_removed=[DEVLOG_REL])
        remove_wiki(self.root, apply=True)
        self.assertFalse(self.exists(f"__llm-wiki/archive/{DEVLOG_REL}.card.md"))

    def test_resync_after_remove(self):
        """remove 뒤 sync --apply로 위키를 다시 채울 수 있다(사람 수정 카드는 protected)"""
        self.synced()
        self.append(card(PLAN_REL), "\n사용자 메모\n")
        remove_wiki(self.root, apply=True)
        r = sync_wiki(self.root, apply=True, now=LATER)
        self.assertIn(card(PLAN_REL), r["protected"])
        self.assertIn(DEVLOG_REL, r["created"])
        self.assertTrue(self.exists("__llm-wiki/index.md") and self.exists("__llm-wiki/log.md"))
        self.assertRegex(self.read("__llm-wiki/.gitignore"), re.compile(r"^\.cache/$", re.M))  # 캐시가 git에 드러나지 않게 재생성
        self.assertIn("__llm-wiki/.gitignore", json.loads(self.read("__llm-wiki/receipt.json"))["files"])
        self.assertEqual(check_wiki(self.root)["issues"], [])

    def test_missing_receipt_rejected_even_in_plan(self):
        """receipt 없음은 계획(dry-run)에서도 거부한다"""
        self.synced()
        os.remove(self.path("__llm-wiki/receipt.json"))
        with self.assertRaisesRegex(WikiDeskError, "receipt"):
            sync_wiki(self.root, apply=False, now=LATER)
        with self.assertRaisesRegex(WikiDeskError, "receipt"):
            remove_wiki(self.root, apply=False)


class CliTest(CommandsCase):
    def run_raw(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", CLI, *args, "--root", self.root], capture_output=True)

    def run_ok(self, *args: str) -> str:
        proc = subprocess.run([sys.executable, "-B", CLI, *args, "--root", self.root], capture_output=True, check=True)
        return decode_utf8(proc.stdout)

    def test_json_stdout_error_nonzero(self):
        """JSON을 stdout으로, 오류는 exit≠0"""
        self.run_ok("init", "--contract", CONTRACT, "--apply")
        self.run_ok("sync", "--apply")
        out = json.loads(self.run_ok("query", "--terms", "멀티턴", "--terms", "multi-turn"))
        self.assertTrue(len(out["results"]) > 0)
        self.assertNotEqual(self.run_raw("read", "nope.md:1-2").returncode, 0)

    def test_with_text_flag(self):
        """query --with-text는 span text를 출력하고, 없으면 text 키가 없다"""
        self.run_ok("init", "--contract", CONTRACT, "--apply")
        self.run_ok("sync", "--apply")
        plain = json.loads(self.run_ok("query", "--terms", "멀티턴"))
        self.assertNotIn("text", plain["results"][0]["spans"][0])
        with_text = json.loads(self.run_ok("query", "--terms", "멀티턴", "--with-text"))
        self.assertIsInstance(with_text["results"][0]["spans"][0]["text"], str)

    def test_sync_without_apply_writes_nothing(self):
        """sync는 --apply 없이 쓰지 않는다"""
        self.run_ok("init", "--contract", CONTRACT, "--apply")
        self.run_ok("sync")
        self.assertFalse(self.exists("__llm-wiki/cards"))

    def test_check_problems_exit_1(self):
        """check는 문제가 있으면 JSON을 내고 exit 1"""
        self.run_ok("init", "--contract", CONTRACT, "--apply")
        r = self.run_raw("check")
        self.assertEqual(r.returncode, 1)
        self.assertIs(json.loads(decode_utf8(r.stdout))["ok"], False)

    def test_input_contract_rejections(self):
        """입력 계약 거부: 알 수 없는 명령·프로토타입 키·--relocate 형식·--limit"""
        self.run_ok("init", "--contract", CONTRACT, "--apply")
        for args in [["nope"], ["toString"], ["constructor"], ["sync", "--relocate", "a"],
                     ["query", "--terms", "x1", "--limit", "0"], ["query", "--terms", "x1", "--limit", "abc"]]:
            self.assertNotEqual(self.run_raw(*args).returncode, 0, " ".join(args))


if __name__ == "__main__":
    unittest.main()
