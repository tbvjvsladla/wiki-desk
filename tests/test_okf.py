import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from frontmatter import body_text, parse_yaml, split_frontmatter  # noqa: E402
from jscompat import decode_utf8, deep_strict_equal, js_items, stringify  # noqa: E402
from okf import check_concept, parse_card, render_card, round_trip, trust_tier, try_parse_card, verified_events  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "okf"


# OKF 0.2 예시 번들 픽스처(출처: tests/fixtures/okf/ATTRIBUTION.md)
def fixture(name: str) -> str:
    return decode_utf8((FIXTURE_DIR / name).read_bytes())


FIXTURES = [
    ("acme_index.md", "index.md"),
    ("acme_log.md", "log.md"),
    ("acme_revenue.md", "metrics/revenue.md"),
    ("acme_revenue_ytd.md", "computations/revenue-ytd.md"),
    ("ga4_purchasers.md", "references/metrics/purchasers.md"),
    ("so_content_licenses.md", "references/content_licenses.md"),
]


def codes(text: str, rel: str) -> list[str]:
    return [i["code"] for i in check_concept(text, rel)]


CARD = {
    "type": "plan",
    "title": "예시 검색도구 도입 설계",
    "description": None,
    "resource": "docs/plan/plan_26090109_예시_검색도구_도입_설계.md",
    "tags": ["plan"],
    "generated": {"by": "process:wiki-desk-ts", "at": "2026-10-14T09:00:00+09:00"},
    "authority": {"document_type": "plan", "authority_rank": 4, "role": "세부 계획"},
    "source_meta": {"created": "2026-10-14", "related_issued": None, "branches": ["branch-a", "branch-b"]},
    "source_meta_unknown": {"x-weird key": {"nested": ["123", 123, "null", True, "줄\n바꿈"]}, "related_interview": "a: b # c"},
    "needs_review": False,
    "review_reasons": [],
    "source_sha256": "ab" * 32,
    "extra": {},
}

REL = "cards/docs/plan/x.md"
RENDERED = render_card(CARD)


class OkfTest(unittest.TestCase):
    def assert_deep(self, actual, expected, msg=None):
        """`assert.deepEqual`(strict): bool과 수, -0과 0을 구분한다."""
        self.assertEqual(actual, expected, msg)
        self.assertTrue(deep_strict_equal(actual, expected), msg or f"{actual!r} !== {expected!r}")

    def ok_data(self, fm):
        """kind="ok"를 단언하고 data를 꺼낸다"""
        self.assertEqual(fm["kind"], "ok", stringify(fm))
        return fm["data"]

    def error_of(self, text: str) -> str:
        r = try_parse_card(text, REL)
        self.assertIn("error", r, stringify(r))
        return r["error"]

    def test_bundle_fixtures_clean(self):
        """OKF 예시 번들 픽스처 6건은 문제 없음"""
        for file, rel in FIXTURES:
            self.assert_deep(check_concept(fixture(file), rel), [], file)

    # §4.1 "type: A short string ... # REQUIRED" / §11-2 "Every frontmatter block contains a non-empty `type` field."
    def test_required_type(self):
        """§4.1 REQUIRED type: 부재·빈 문자열·비문자열이면 okf.missing_type"""
        self.assertEqual(codes("---\ntitle: x\n---\n", "a.md"), ["okf.missing_type"])
        self.assertEqual(codes("---\ntype: '  '\n---\n", "a.md"), ["okf.missing_type"])
        self.assertEqual(codes("---\ntype: 3\n---\n", "a.md"), ["okf.missing_type"])
        issue = check_concept("---\n---\n", "dir/a.md")[0]
        self.assert_deep(issue, {"code": "okf.missing_type", "path": "dir/a.md", "detail": "type(비어있지 않은 문자열) 필수"})

    # §11-1 "Every non-reserved .md file in the tree contains a parseable YAML frontmatter block."
    def test_concept_needs_parseable_frontmatter(self):
        """§11-1 concept는 파싱 가능한 frontmatter 필요"""
        self.assertEqual(codes("# 제목만\n", "a.md"), ["okf.missing_frontmatter"])
        parse = check_concept("---\na: 1\na: 2\n---\n", "a.md")
        self.assert_deep(parse, [{"code": "okf.frontmatter_parse", "path": "a.md", "detail": "2행: 중복 키: a"}])
        # 닫힘 없음도 throw 대신 문제 1건으로 표면화(다른 문서 검사를 막지 않음)
        self.assert_deep(check_concept("---\ntype: R\n", "a.md"), [
            {"code": "okf.frontmatter_parse", "path": "a.md", "detail": "frontmatter 닫힘 구분선(---) 없음"},
        ])

    # §4.1 "a concept carrying just `type` is fully conformant (§11)."
    def test_type_only_conformant(self):
        """§4.1 type 하나만 가진 concept는 적합"""
        self.assert_deep(check_concept("---\ntype: Reference\n---\n", "a.md"), [])

    # §4.1 "consumers MUST tolerate unknown types gracefully" / §11 "MUST NOT reject ... Unknown `type` values."
    def test_tolerate_unknown_types(self):
        """§4.1 MUST tolerate unknown types"""
        self.assert_deep(check_concept("---\ntype: Unregistered Alien Type\n---\n", "a.md"), [])

    # §4.1 "Consumers ... MUST NOT reject documents with unrecognized fields." / §11 "Unknown additional frontmatter keys."
    def test_unrecognized_fields_accepted(self):
        """§4.1 MUST NOT reject documents with unrecognized fields"""
        text = "---\ntype: R\nx-extension: {nested: [one, 2]}\ncycle: v3\n01_custom:\n  deep: {a: 1}\n---\n"
        self.assert_deep(check_concept(text, "a.md"), [])

    # §4.1 "Consumers SHOULD preserve unknown keys when round-tripping" + 본문 바이트 보존
    def test_round_trip_preserves_unknown_keys_and_body(self):
        """roundTrip: unknown 키·키 순서·본문 바이트 보존"""
        body = "\n# 사실\n\n```python\nx = \"[[target]]\"\n```\r\n끝  \n"
        text = "---\ntype: Unregistered\ncreated: 2026-06-09\nzeta: {nested: [one, 2]}\nalpha: 'a: b'\n---" + "\n" + body
        out = round_trip(text)
        before = split_frontmatter(text)
        after = split_frontmatter(out)
        self.assert_deep(self.ok_data(after), self.ok_data(before))
        self.assertEqual([k for k, _ in js_items(self.ok_data(after))], ["type", "created", "zeta", "alpha"])
        self.assertEqual(body_text(out, after), body_text(text, before))
        self.assertEqual(round_trip(out), out)  # 고정점

    def test_round_trip_bundle(self):
        """roundTrip: 예시 번들 전부 의미 동등 + 본문 동일, frontmatter 없으면 원문 그대로"""
        for file, _ in FIXTURES:
            text = fixture(file)
            out = round_trip(text)
            a = split_frontmatter(text)
            b = split_frontmatter(out)
            self.assert_deep(b["data"] if b["kind"] == "ok" else b, a["data"] if a["kind"] == "ok" else a, file)
            self.assertEqual(body_text(out, b), body_text(text, a), file)
        plain = fixture("acme_index.md")
        self.assertEqual(round_trip(plain), plain)

    def test_round_trip_throws_on_bad_frontmatter(self):
        """roundTrip: frontmatter 파싱 불가·닫힘 없음이면 throw(원문을 다시 쓰지 않음)"""
        with self.assertRaisesRegex(WikiDeskError, "YAML 파싱 실패: 1행: 앵커"):
            round_trip("---\na: &x 1\n---\n")
        with self.assertRaisesRegex(WikiDeskError, "YAML 파싱 실패: frontmatter 닫힘 구분선"):
            round_trip("---\na: 1\n")

    # §10.3 "The agent MAY only supply values for the declared parameters; it MUST NOT author or edit the computation."
    def test_attested_computation_fence_untouched(self):
        """§10.3 MUST NOT edit the computation: Attested Computation 본문 fence는 바이트 그대로"""
        text = fixture("acme_revenue_ytd.md")
        out = round_trip(text)
        m = re.search(r"```sql\n[\s\S]*?```", text)
        self.assertIsNotNone(m)
        self.assertIn(m.group(0), out)
        self.assertEqual(body_text(out, split_frontmatter(out)), body_text(text, split_frontmatter(text)))

    # §10.2 "runtime: REQUIRED for this type."
    def test_required_runtime(self):
        """§10.2 REQUIRED runtime: Attested Computation에 runtime 없으면 okf.runtime_missing"""
        self.assertEqual(codes("---\ntype: Attested Computation\n---\n", "c.md"), ["okf.runtime_missing"])
        self.assertEqual(codes("---\ntype: Attested Computation\nruntime: bigquery\n---\n", "c.md"), [])

    # §5.1 "`resource`: REQUIRED within an entry."
    def test_required_source_resource(self):
        """§5.1 REQUIRED sources[].resource"""
        self.assertEqual(codes("---\ntype: R\nsources:\n  - id: x\n  - resource: all queries in project X\n---\n", "a.md"),
                         ["okf.source_resource"])
        self.assertEqual(codes("---\ntype: R\nsources: ga4\n---\n", "a.md"), ["okf.sources_shape"])

    # §5.2 "`generated.by`: REQUIRED within `generated`."
    def test_required_generated_by(self):
        """§5.2 REQUIRED generated.by"""
        self.assertEqual(codes("---\ntype: R\ngenerated: { at: 2026-06-20T22:53:05Z }\n---\n", "a.md"), ["okf.generated_by"])
        self.assertEqual(codes("---\ntype: R\ngenerated: { by: process:x }\n---\n", "a.md"), [])

    # §5.2 / §11 "Consumers MUST treat a bare mapping as a one-element list."
    def test_bare_verified_mapping(self):
        """§5.2 MUST treat a bare verified mapping as a one-element list"""
        bare = parse_yaml("verified: { by: human:ahormati, at: 2026-06-25T09:00:00Z }")
        lst = parse_yaml("verified:\n  - { by: human:ahormati, at: 2026-06-25T09:00:00Z }")
        self.assert_deep(verified_events(bare), verified_events(lst))
        self.assertEqual(len(verified_events(bare)), 1)
        self.assertEqual(trust_tier(bare), trust_tier(lst))
        self.assertEqual(codes("---\ntype: R\nverified: { by: human:a, at: 2026-06-25T09:00:00Z }\n---\n", "a.md"), [])
        self.assertEqual(codes("---\ntype: R\nverified: { at: 2026-06-25T09:00:00Z }\n---\n", "a.md"), ["okf.verified_by"])

    # §5.3 "A concept with no trust frontmatter is still consumable; consumers MUST NOT reject it (§11)."
    # §11 "MUST NOT reject a concept for missing any optional family (§5.3)." / "Missing optional frontmatter fields."
    def test_no_trust_families_accepted(self):
        """§5.3 MUST NOT reject a concept without trust/optional families"""
        data = parse_yaml("type: R")
        self.assert_deep(verified_events(data), [])
        self.assertEqual(trust_tier(data), "unverified")
        self.assert_deep(check_concept("---\ntype: R\n---\n본문\n", "a.md"), [])

    # §7 "Consumers that classify trust (§5.3) key off the `human:` prefix, so producers MUST use it ..."
    def test_trust_tier_human_prefix(self):
        """§5.3·§7 trust tier는 human: 접두로 판정"""
        self.assertEqual(trust_tier(parse_yaml("verified: [{ by: process:nightly, at: 2026-06-26T02:00:00Z }]")),
                         "machine-confirmed")
        self.assertEqual(
            trust_tier(parse_yaml(
                "verified:\n  - { by: process:n, at: 2026-06-26T02:00:00Z }\n  - { by: human:a, at: 2026-06-25T09:00:00Z }")),
            "human-reviewed",
        )
        self.assertEqual(trust_tier(parse_yaml(fixture("acme_revenue.md").split("---\n")[1])), "human-reviewed")

    # §6.1 "Consumers MUST tolerate broken links" / §11 "Broken cross-links." "Missing `index.md` files."
    def test_tolerate_broken_links(self):
        """§6.1 MUST tolerate broken links (index.md 부재도 무관)"""
        text = "---\ntype: R\n---\n[없음](/tables/not-yet.md) [상대](../nope.md) [[wiki-missing]]\n"
        self.assert_deep(check_concept(text, "deep/dir/without/index/a.md"), [])

    # §3.1 "The following filenames ... MUST NOT be used for concept documents" — index.md·log.md는 concept 규칙(type) 비적용
    def test_reserved_names_not_concepts(self):
        """§3.1 예약 파일명 index.md·log.md는 concept로 검사하지 않는다"""
        self.assert_deep(check_concept("# Index\n\n* [a](a.md) - 설명\n", "index.md"), [])
        self.assert_deep(check_concept("# Log\n", "sub/log.md"), [])
        self.assertEqual(codes("# 제목만\n", "sub/concept.md"), ["okf.missing_frontmatter"])

    # §8 "Index files contain no frontmatter, with one exception: a bundle-root `index.md` MAY carry an `okf_version` key"
    def test_index_frontmatter_root_only(self):
        """§8 index.md frontmatter: 루트만 okf_version 허용"""
        self.assert_deep(check_concept('---\nokf_version: "0.2"\n---\n# I\n', "index.md"), [])
        self.assertEqual(codes('---\nokf_version: "0.2"\n---\n# I\n', "sub/index.md"), ["okf.index_frontmatter"])
        self.assertEqual(codes("---\ntype: R\nokf_version: '0.2'\n---\n# I\n", "index.md"), ["okf.index_frontmatter"])

    # §9 "Date headings MUST use ISO 8601 `YYYY-MM-DD` form."
    def test_log_date_headings(self):
        """§9 MUST: 로그 날짜 헤딩은 YYYY-MM-DD (펜스 코드 안은 무시)"""
        ok = "# Log\n\n## 2026-05-22\n* **Update**: x\n\n```md\n## not a date\n```\n\n## 2026-05-15\n"
        self.assert_deep(check_concept(ok, "log.md"), [])
        bad = "# Log\n\n## [2026-06-09] init | x\n## 2026-02-30\n## 26-05-22\n### 하위 헤딩은 대상 아님\n"
        self.assertEqual(
            [i["detail"] for i in check_concept(bad, "a/log.md")],
            ["로그 날짜 헤딩은 YYYY-MM-DD여야 함: [2026-06-09] init | x", "로그 날짜 헤딩은 YYYY-MM-DD여야 함: 2026-02-30",
             "로그 날짜 헤딩은 YYYY-MM-DD여야 함: 26-05-22"],
        )

    def test_render_parse_card_round_trip(self):
        """renderCard → parseCard 왕복은 카드 원형 보존(source_meta_unknown 포함)"""
        text = render_card(CARD)
        self.assert_deep(parse_card(text, "cards/x.md"), CARD)
        self.assertTrue(text.startswith("---\ntype: plan\ntitle: 예시 검색도구 도입 설계\n"))
        self.assertTrue(text.endswith("\n# 예시 검색도구 도입 설계\n\n- 원문: `docs/plan/plan_26090109_예시_검색도구_도입_설계.md`\n"))
        self.assert_deep(check_concept(text, "cards/x.md"), [])  # 카드 자체가 OKF concept
        reviewed = {**CARD, "title": None, "needs_review": True, "review_reasons": ["파일명 규칙 위반: x"]}
        self.assert_deep(parse_card(render_card(reviewed), "cards/x.md"), reviewed)
        self.assertRegex(render_card(reviewed), r"\n# docs/plan/plan_26090109")

    def test_try_parse_card_result(self):
        """tryParseCard: 결과형 — 성공은 card, 실패는 rel 포함 error(throw 없음)"""
        self.assert_deep(try_parse_card(RENDERED, REL), {"card": CARD})
        cases = [
            ("# 본문만\n", r"frontmatter 없음"),
            ("---\ntype: plan\n", r"닫힘 구분선"),
            ("---\na: &x 1\n---\n", r"1행: 앵커"),
            (RENDERED.replace("needs_review: false", "needs_review: maybe", 1), r"카드 필드 형식 오류: needs_review"),
            (re.sub(r"source_sha256: .*\n", "", RENDERED, count=1), r"카드 필드 형식 오류: source_sha256"),
            (RENDERED.replace("authority_rank: 4", "authority_rank: four", 1), r"카드 필드 형식 오류: authority.authority_rank"),
        ]
        for text, pattern in cases:
            with self.subTest(text=text):
                e = self.error_of(text)
                self.assertRegex(e, pattern, text)
                self.assertIn(REL, e, e)

    def test_try_parse_card_rejects_impossible(self):
        """tryParseCard: 불가능한 카드 거부(review 불일치·at offset·rank 비정수·role 빈값·type∉tags)"""
        cases = [
            (RENDERED.replace("needs_review: false", "needs_review: true", 1), r"needs_review.*review_reasons"),
            (render_card({**CARD, "review_reasons": ["사유"]}), r"needs_review.*review_reasons"),
            (RENDERED.replace("2026-10-14T09:00:00+09:00", "2026-10-14T09:00:00", 1), r"카드 필드 형식 오류: generated.at"),
            (RENDERED.replace('"2026-10-14T09:00:00+09:00"', "yesterday", 1), r"카드 필드 형식 오류: generated.at"),
            (RENDERED.replace("authority_rank: 4", "authority_rank: 4.5", 1), r"카드 필드 형식 오류: authority.authority_rank"),
            (RENDERED.replace("role: 세부 계획", 'role: ""', 1), r"카드 필드 형식 오류: authority.role"),
            (render_card({**CARD, "tags": ["other"]}), r"type\(plan\)이 tags에 없음"),
        ]
        for text, pattern in cases:
            with self.subTest(text=text):
                self.assertNotEqual(text, RENDERED)
                e = self.error_of(text)
                self.assertRegex(e, pattern, text)
                self.assertTrue(e.startswith(f"{REL}: "), e)

    def test_parse_card_throws_same_message(self):
        """parseCard: tryParseCard 오류를 같은 메시지로 throw

        런타임 고유: JS 오류 문자열의 `Error: ` 접두는 PY 예외 문자열에 없어 메시지 시작에 맞춘다.
        """
        with self.assertRaisesRegex(WikiDeskError, "^" + re.escape(f"{REL}: 카드에 frontmatter 없음")):
            parse_card("# 본문만\n", REL)
        with self.assertRaisesRegex(WikiDeskError, r"cards/docs/plan/x\.md: .*authority_rank"):
            parse_card(RENDERED.replace("authority_rank: 4", "authority_rank: four", 1), REL)

    # OKF §4.1 "Consumers SHOULD preserve unknown keys when round-tripping" — 사람이 카드에 추가한 키(verified 등)
    def test_extra_keys_preserved(self):
        """parseCard·renderCard: CARD_KEYS 밖 최상위 키는 extra로 원형·순서 보존, 재렌더 시 뒤에 다시 쓴다"""
        edited = RENDERED.replace(
            "title: ",
            "verified:\n  - { by: human:jsmith, at: 2026-10-15T09:00:00+09:00 }\nx-note: 사람 메모\ntitle: ",
            1,
        ).replace("---\n\n# ", "zeta: [1, two]\n---\n\n# ", 1)
        card = parse_card(edited, REL)
        self.assert_deep(card["extra"], {
            "verified": [{"by": "human:jsmith", "at": "2026-10-15T09:00:00+09:00"}],
            "x-note": "사람 메모",
            "zeta": [1, "two"],
        })
        rest = {k: v for k, v in card.items() if k != "extra"}
        self.assert_deep({**rest, "extra": {}}, CARD)
        out = render_card(card)
        keys = [k for k, _ in js_items(self.ok_data(split_frontmatter(out)))]
        self.assertEqual(keys[-3:], ["verified", "x-note", "zeta"])
        self.assertEqual(keys[:2], ["type", "title"])
        self.assert_deep(parse_card(out, REL), card)
        self.assertEqual(trust_tier(self.ok_data(split_frontmatter(out))), "human-reviewed")
        self.assert_deep(check_concept(out, "cards/x.md"), [])

    def test_render_card_extra_clash(self):
        """renderCard: extra 키가 카드 키와 겹치면 throw"""
        with self.assertRaisesRegex(WikiDeskError, r"extra 키가 카드 키와 겹침: type"):
            render_card({**CARD, "extra": {"type": "x"}})


if __name__ == "__main__":
    unittest.main()
