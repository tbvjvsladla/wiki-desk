import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from frontmatter import parse_yaml, split_frontmatter  # noqa: E402
from mapping import (  # noqa: E402
    FILENAME_GROUPS,
    PRODUCER_ACTOR,
    build_alias_map,
    build_card,
    infer_from_path,
    map_frontmatter,
)
from okf import check_concept, parse_card, render_card  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

# 테스트용 계약 값(합성 예시)
PATTERN = "^(?<prefix>[a-z][a-z_]*?)_(?<yymmddhh>\\d{8})_(?<title>.+)\\.md$"
ALIASES = {
    "created": [],
    "related_issued": [],
    "related_plan": ["plan"],
    "branches": ["branch"],
    "ouroboros_interview_id": [],
    "ouroboros_seed_id": [],
    "status": [],
    "tags": [],
    "document_type": ["doc_type"],
}
CONTRACT = {
    "schema_version": 1,
    "project_name": "example-project",
    "wiki_dir": "__llm-wiki",
    "source_roots": ["docs", "letter"],
    "excluded_roots": [],
    "source_suffixes": [".md"],
    "authority_rules": [],
    "fallback": {"document_type": "reference", "authority_rank": 0, "role": "미분류"},
    "copy_policy": "path_reference",
    "frontmatter_aliases": ALIASES,
    "filename_pattern": PATTERN,
    "layout": {"cards_dir": "cards", "cache_dir": ".cache", "archive_dir": "archive"},
    "search": {
        "bm25_k1": 1.2,
        "bm25_b": 0.75,
        "field_boost": {"title": 3, "heading": 2, "meta": 1, "body": 1},
        "authority_weight": 0.1,
        "span_max_lines": 40,
        "result_limit": 10,
        "spans_per_result": 2,
        "match_lines_max": 10,
        "related_max": 5,
        "span_group_coverage": False,
    },
}
AUTH = {"document_type": "plan_rule", "authority_rank": 4, "role": "세부 계획"}
NOW = "2026-10-14T09:00:00+09:00"
PLAN_PATH = "docs/plan/plan_26090109_예시_검색도구_도입_설계.md"


def doc(path, text):
    return {"path": path, "sha256": "cd" * 32, "text": text}


def card(path, text, auth=AUTH, contract=CONTRACT):
    return build_card(doc(path, text), split_frontmatter(text), contract, auth, NOW, None)


class MapFrontmatterTest(unittest.TestCase):
    def test_alias_slots_and_unknown_kept(self):
        """mapFrontmatter: 별칭 흡수·슬롯 추출·미매핑 키 원형 보존"""
        m = map_frontmatter(
            {"title": "T", "description": "원문 설명", "doc_type": "plan", "plan": "p1", "branch": ["a"],
             "created": "2026-10-14", "mystery": {"k": 1}},
            ALIASES,
        )
        self.assertEqual(m, {
            "source_meta": {"related_plan": "p1", "branches": ["a"], "created": "2026-10-14"},
            "source_meta_unknown": {"mystery": {"k": 1}},
            "title": "T",
            "description": "원문 설명",
            "docType": "plan",
            "conflicts": [],
            "blanks": [],
        })

    def test_description_copied_only(self):
        """mapFrontmatter: description은 원문 값 복사만, 없으면 null(생성 금지)"""
        self.assertIsNone(map_frontmatter({"title": "T", "body": "긴 본문"}, ALIASES)["description"])
        self.assertIsNone(map_frontmatter({"description": None}, ALIASES)["description"])
        self.assertEqual(map_frontmatter({"description": "  그대로  "}, ALIASES)["description"], "  그대로  ")

    def test_conflicting_values_keep_first(self):
        """mapFrontmatter: 같은 정본에 다른 값 → 첫 값 유지, 나머지는 source_meta_unknown + conflicts"""
        m = map_frontmatter({"related_plan": "a", "plan": "b", "branches": ["x"], "branch": ["x"], "title": 3,
                             "document_type": "plan", "doc_type": "devlog"}, ALIASES)
        self.assertEqual(m["source_meta"], {"related_plan": "a", "branches": ["x"]})
        self.assertEqual(m["source_meta_unknown"], {"plan": "b", "title": 3, "doc_type": "devlog"})
        self.assertEqual(m["conflicts"], ["plan", "title", "doc_type"])
        self.assertIsNone(m["title"])
        self.assertEqual(m["docType"], "plan")

    def test_alias_on_two_canonicals_raises(self):
        """mapFrontmatter: 한 별칭이 두 정본에 걸리면 계약 오류 throw"""
        with self.assertRaisesRegex(WikiDeskError, r"중복 별칭: x"):
            map_frontmatter({}, {"a": ["x"], "b": ["x"]})

    def test_blank_slots_are_null(self):
        """mapFrontmatter: 빈/공백 title·description·document_type은 null + blanks"""
        m = map_frontmatter({"title": "  ", "description": "", "doc_type": " \n "}, ALIASES)
        self.assertEqual([m["title"], m["description"], m["docType"]], [None, None, None])
        self.assertEqual(m["blanks"], ["title", "description", "doc_type"])
        self.assertEqual([m["source_meta_unknown"], m["conflicts"]], [{}, []])

    def test_proto_key_kept_as_data(self):
        """mapFrontmatter: __proto__ 키도 source_meta_unknown에 일반 데이터로 보존"""
        m = map_frontmatter(parse_yaml("__proto__: x\ntitle: T"), ALIASES)
        self.assertEqual(list(m["source_meta_unknown"].keys()), ["__proto__"])
        self.assertEqual(m["source_meta_unknown"]["__proto__"], "x")
        self.assertIs(type(m["source_meta_unknown"]), dict)


class BuildAliasMapTest(unittest.TestCase):
    def test_reverse_map(self):
        """buildAliasMap: 별칭·정본·슬롯 키 → 정본 역맵"""
        rev = build_alias_map({"related_plan": ["plan"], "tags": []})
        self.assertEqual(list(rev.items()), [
            ("title", "title"),
            ("description", "description"),
            ("document_type", "document_type"),
            ("related_plan", "related_plan"),
            ("plan", "related_plan"),
            ("tags", "tags"),
        ])
        self.assertEqual(build_alias_map({"title": ["제목"]}).get("제목"), "title")

    def test_duplicate_alias_raises(self):
        """buildAliasMap: 중복 별칭(두 정본·다른 정본 이름·슬롯 키 탈취)은 throw"""
        with self.assertRaisesRegex(WikiDeskError, r"frontmatter_aliases 중복 별칭: x \(a, b\)"):
            build_alias_map({"a": ["x"], "b": ["x"]})
        with self.assertRaisesRegex(WikiDeskError, r"중복 별칭: b \(a, b\)"):
            build_alias_map({"a": ["b"], "b": []})
        with self.assertRaisesRegex(WikiDeskError, r"중복 별칭: title \(title, related_plan\)"):
            build_alias_map({"related_plan": ["title"]})


class InferFromPathTest(unittest.TestCase):
    def test_filename_groups(self):
        """FILENAME_GROUPS: 파일명 규칙 필수 named group"""
        self.assertEqual(list(FILENAME_GROUPS), ["prefix", "yymmddhh", "title"])

    def test_prefix_date_title(self):
        """inferFromPath: 문서구분_YYMMDDHH_한글제목.md"""
        self.assertEqual(infer_from_path(PLAN_PATH, PATTERN), {
            "prefix": "plan",
            "yymmddhh": "26090109",
            "koTitle": "예시 검색도구 도입 설계",
            "matches": True,
        })
        report = infer_from_path("docs/h_report/h_report_26081209_경영진_보고.md", PATTERN)
        self.assertTrue(report["matches"])
        self.assertEqual(report["prefix"], "h_report")
        self.assertEqual(infer_from_path("docs/README.md", PATTERN), {"matches": False})
        with self.assertRaisesRegex(WikiDeskError, r"named group 필요: yymmddhh, title"):
            infer_from_path(PLAN_PATH, "^(?<prefix>[a-z]+)_.*$")

    def test_missing_required_group_is_mismatch(self):
        """inferFromPath: 필수 group이 빠진 매치는 matches:false(throw·undefined 없음)"""
        # TDA-3: 선택적 named group이 매치에 참여하지 않으면 필수 구성요소 누락 → 규칙 불일치
        optional_title = "^(?<prefix>[a-z]+)_(?<yymmddhh>\\d{8})(?:_(?<title>.+))?\\.md$"
        self.assertEqual(infer_from_path("docs/plan_26090109.md", optional_title), {"matches": False})
        self.assertIs(infer_from_path("docs/plan_26090109_제목.md", optional_title)["matches"], True)
        optional_prefix = "^(?:(?<prefix>[a-z]+)_)?(?<yymmddhh>\\d{8})_(?<title>.+)\\.md$"
        self.assertEqual(infer_from_path("26090109_제목.md", optional_prefix), {"matches": False})


class BuildCardTest(unittest.TestCase):
    def test_conventional_frontmatter(self):
        """buildCard: 관례형 frontmatter 문서 → type은 원문 document_type, source_meta 매핑"""
        text = ("---\ntitle: 원문 제목\ncreated: 2026-10-14\ndocument_type: plan\nrelated_issued: null   # 주석\n"
                "branches: [branch-a]\nfoo: bar\n---\n# 본문\n")
        c = card(PLAN_PATH, text)
        self.assertEqual(c, {
            "type": "plan",
            "title": "원문 제목",
            "description": None,
            "resource": PLAN_PATH,
            "tags": ["plan"],
            "generated": {"by": PRODUCER_ACTOR, "at": NOW},
            "authority": AUTH,
            "source_meta": {"created": "2026-10-14", "related_issued": None, "branches": ["branch-a"]},
            "source_meta_unknown": {"foo": "bar"},
            "needs_review": False,
            "review_reasons": [],
            "source_sha256": "cd" * 32,
            "extra": {},
        })
        self.assertEqual(parse_card(render_card(c), "cards/x.md"), c)
        self.assertEqual(check_concept(render_card(c), "cards/x.md"), [])

    def test_generated_by_is_process_actor(self):
        """buildCard: generated.by는 process: actor(human: 사칭 금지)"""
        # OKF §7: 자동 처리 actor는 process:, human:은 사람 확인 전용
        self.assertRegex(PRODUCER_ACTOR, r"^process:")
        self.assertIs(card(PLAN_PATH, "# x\n")["generated"]["by"].startswith("human:"), False)

    def test_type_derivation_order(self):
        """buildCard: type 도출 순서 document_type → 파일명 접두사 → authority.document_type"""
        self.assertEqual(card(PLAN_PATH, "---\ndocument_type: response\n---\n")["type"], "response")
        self.assertEqual(card(PLAN_PATH, "---\ntitle: x\n---\n")["type"], "plan")
        no_prefix = card("docs/README.md", "# 안내\n")
        self.assertEqual(no_prefix["type"], "plan_rule")
        self.assertIsNone(no_prefix["title"])
        self.assertEqual(no_prefix["review_reasons"], ["파일명 규칙 위반: docs/README.md"])
        self.assertIs(no_prefix["needs_review"], True)
        with self.assertRaisesRegex(WikiDeskError, r"type 도출 불가"):
            card("docs/README.md", "# 안내\n", {**AUTH, "document_type": ""})

    def test_no_frontmatter_minimal_card(self):
        """buildCard: frontmatter 없음 → 파일명 추론 최소 카드"""
        c = card(PLAN_PATH, "# 본문만\n")
        self.assertEqual(c["title"], "예시 검색도구 도입 설계")
        self.assertIsNone(c["description"])
        self.assertEqual([c["source_meta"], c["source_meta_unknown"], c["needs_review"]], [{}, {}, False])

    def test_unparsable_frontmatter(self):
        """buildCard: frontmatter 파싱 불가 → needs_review, source_meta 비움, 제목은 파일명"""
        text = '---\ntitle: "모르면 모른다고 답하라" — 정본\ndocument_type: paper\n---\n# 본문\n'
        c = card("docs/paper/paper_26081107_RAG_abstention_통합본.md", text)
        self.assertIs(c["needs_review"], True)
        self.assertEqual(c["review_reasons"], ["frontmatter 파싱 불가: 1행: 따옴표 스칼라 뒤 잔여 내용"])
        self.assertEqual([c["source_meta"], c["source_meta_unknown"]], [{}, {}])
        self.assertEqual(c["title"], "RAG abstention 통합본")
        self.assertEqual(c["type"], "paper")  # 파싱 불가라 document_type 대신 파일명 접두사

    def test_key_conflict_and_source_tags(self):
        """buildCard: 키 충돌은 review 사유, 원문 tags는 카드 tags에 합침"""
        c = card(PLAN_PATH, "---\nrelated_plan: a\nplan: b\ntags: [rag, plan]\n---\n")
        self.assertEqual(c["review_reasons"], ["frontmatter 키 충돌(원형은 source_meta_unknown): plan"])
        self.assertEqual(c["source_meta_unknown"], {"plan": "b"})
        self.assertEqual(c["tags"], ["plan", "rag"])

    def test_tags_without_alias(self):
        """buildCard: tags가 별칭에 없어도 카드 tags에 합치고 원형은 source_meta_unknown"""
        # sfh-7·CA-7: tags는 별칭 등록 여부와 무관하게 원문에서 읽는다
        no_tags = {k: v for k, v in ALIASES.items() if k != "tags"}
        contract = {**CONTRACT, "frontmatter_aliases": no_tags}
        c = card(PLAN_PATH, "---\ntags: [rag, 검색]\n---\n", AUTH, contract)
        self.assertEqual(c["tags"], ["plan", "rag", "검색"])
        self.assertEqual(c["source_meta_unknown"], {"tags": ["rag", "검색"]})
        self.assertEqual(c["review_reasons"], [])

    def test_bad_tags_are_review_reasons(self):
        """buildCard: 문자열이 아닌 tags 원소·리스트 아닌 tags는 review 사유"""
        c = card(PLAN_PATH, "---\ntags: [rag, 3, {a: 1}, null]\n---\n")
        self.assertEqual(c["tags"], ["plan", "rag"])
        self.assertEqual(c["review_reasons"], ['tags 원소가 문자열이 아님: 3, {"a":1}, null'])
        self.assertIs(c["needs_review"], True)
        scalar = card(PLAN_PATH, "---\ntags: rag\n---\n")
        self.assertEqual(scalar["tags"], ["plan"])
        self.assertEqual(scalar["review_reasons"], ['tags가 리스트가 아님: "rag"'])
        self.assertEqual(card(PLAN_PATH, "---\ntags: null\n---\n")["review_reasons"], [])  # null = 값 없음

    def test_blank_title_description(self):
        """buildCard: 빈/공백 title·description은 null + review 사유(title은 파일명 추론)"""
        # sfh-12
        c = card(PLAN_PATH, "---\ntitle: '   '\ndescription: ''\n---\n")
        self.assertEqual(c["title"], "예시 검색도구 도입 설계")
        self.assertIsNone(c["description"])
        self.assertEqual(c["review_reasons"], ["frontmatter 값이 비어 있음: title", "frontmatter 값이 비어 있음: description"])
        self.assertIs(c["needs_review"], True)

    def test_unclosed_frontmatter(self):
        """buildCard: 닫힘 없는 frontmatter → needs_review, 파일명 추론"""
        c = card(PLAN_PATH, "---\ntitle: x\n# 본문\n")
        self.assertEqual(c["review_reasons"], ["frontmatter 파싱 불가: frontmatter 닫힘 구분선(---) 없음"])
        self.assertEqual([c["source_meta"], c["source_meta_unknown"], c["title"], c["type"]],
                         [{}, {}, "예시 검색도구 도입 설계", "plan"])

    def test_decode_error_reason(self):
        """buildCard: decodeError는 review 사유로 기록"""
        text = "---\ntitle: T\n---\n"
        c = build_card(doc(PLAN_PATH, text), split_frontmatter(text), CONTRACT, AUTH, NOW, "UTF-8 아님(바이트 12)")
        self.assertEqual(c["review_reasons"], ["원문 UTF-8 디코딩 불가: UTF-8 아님(바이트 12)"])
        self.assertIs(c["needs_review"], True)
        self.assertEqual(c["title"], "T")

    def test_cards_satisfy_parse_invariants(self):
        """buildCard: 산출 카드는 항상 parseCard 불변식을 만족(review·type∈tags)"""
        for text in ["# x\n", "---\ntags: [a, 3]\n---\n", "---\na: &x 1\n---\n", "---\ndocument_type: memo\ntags: [memo]\n---\n"]:
            for path in [PLAN_PATH, "docs/README.md"]:
                c = card(path, text)
                self.assertEqual(parse_card(render_card(c), "cards/x.md"), c, f"{path} {text}")

    def test_now_iso_needs_offset(self):
        """buildCard: nowIso는 UTC offset 포함 ISO 8601이어야 함"""
        for bad in ["2026-10-14", "2026-10-14T09:00:00", "now"]:
            with self.subTest(bad=bad), self.assertRaisesRegex(WikiDeskError, r"UTC offset"):
                build_card(doc(PLAN_PATH, ""), split_frontmatter(""), CONTRACT, AUTH, bad, None)

    def test_blank_inferred_title_is_null(self):
        """buildCard: 파일명에서 추론한 제목이 공백뿐이면 title null"""
        src = {"path": "docs/plan/plan_26090109__.md", "sha256": "a" * 64, "text": "본문\n"}
        c = build_card(src, split_frontmatter(src["text"]), CONTRACT,
                       {"document_type": "plan", "authority_rank": 1, "role": "intent"}, "2026-10-14T00:00:00Z", None)
        self.assertIsNone(c["title"])


if __name__ == "__main__":
    unittest.main()
