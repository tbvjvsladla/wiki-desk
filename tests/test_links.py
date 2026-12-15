import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jscompat import utf16_key  # noqa: E402
from links import build_link_index, extract_cycle_ids, extract_doc_refs, extract_identifiers, related_for  # noqa: E402


def doc(path, date, title, lines):
    return {"path": path, "date": date, "title": title, "lines": lines}


def js_sorted(xs):
    return sorted(xs, key=utf16_key)


DOCS = [
    doc("docs/plan/plan_26052418_설계.md", "26052418", "설계", ["`persist_dir`: data/vectorstore/faiss", "ouroboros_seed_id: seed_aaaaaaaaaaaa"]),
    doc("docs/devlog/devlog_26060100_교체.md", "26060100", "교체", ["persist_dir 는 inert 키로 판명, index_cache 로 대체"]),
    doc("docs/devlog/devlog_26040100_이전.md", "26040100", "이전", ["persist_dir 첫 도입"]),
    doc("docs/request/request_26052420_요청.md", "26052420", "요청", ["plan_26052418 검토 요청"]),
    doc("docs/interview/interview_26052417_인터뷰.md", "26052417", "인터뷰", ["seed: seed_aaaaaaaaaaaa"]),
    doc("docs/misc/무관.md", None, "무관", ["다른 이야기"]),
]


class LinksTest(unittest.TestCase):
    def test_extract_identifiers(self):
        """extractIdentifiers: 백틱 토큰과 구분자(. _ -)가 든 영문 식별자, 일반 단어는 제외"""
        ids = extract_identifiers(["`persist_dir` 값은 vectorstore.faiss 블록에 있다.", "임베딩 모델 gemini-embedding-2 와 plain word"])
        self.assertEqual(js_sorted(ids), ["gemini-embedding-2", "persist_dir", "vectorstore.faiss"])

    def test_extract_identifiers_rejects_paths_urls_lengths(self):
        """extractIdentifiers: 경로·URL·너무 짧거나 긴 백틱은 식별자가 아니다"""
        ids = extract_identifiers(["`a` `docs/plan/x.md` https://x.io/a_b `" + "x" * 80 + "`"])
        self.assertEqual(list(ids), [])

    def test_extract_cycle_ids(self):
        """extractCycleIds: seed·interview ID"""
        self.assertEqual(
            js_sorted(extract_cycle_ids(["ouroboros_seed_id: seed_563b79554c12", "interview_20261023_170810 참고"])),
            ["interview_20261023_170810", "seed_563b79554c12"],
        )

    def test_extract_doc_refs(self):
        """extractDocRefs: 저장소 상대 경로와 파일명 줄기(prefix_YYMMDDHH)로 다른 문서를 가리킨다"""
        paths = ["docs/plan/plan_26072715_파서_설계.md", "docs/plan/plan_26072715_파서_구현.md", "docs/devlog/devlog_26072800_마감.md"]
        refs = extract_doc_refs(["근거: docs/devlog/devlog_26072800_마감.md 와 plan_26072715 참조"], paths, "docs/x/self.md")
        self.assertEqual(js_sorted(refs), js_sorted(paths))

    def test_related_for_reasons(self):
        """relatedFor: 같은 식별자를 다룬 이후 문서, 참조·피참조, 같은 사이클을 이유와 함께"""
        idx = build_link_index(DOCS)
        rel = related_for(idx, [{"path": "docs/plan/plan_26052418_설계.md", "spanLines": ["`persist_dir`: data/vectorstore/faiss"]}], 10)
        by = {r["path"]: r["reason"] for r in rel}
        self.assertEqual(by.get("docs/devlog/devlog_26060100_교체.md"), "later_same_identifier")
        self.assertNotIn("docs/devlog/devlog_26040100_이전.md", by, "이전 날짜 문서는 '이후'가 아니다")
        self.assertEqual(by.get("docs/request/request_26052420_요청.md"), "referred_by")
        self.assertEqual(by.get("docs/interview/interview_26052417_인터뷰.md"), "same_cycle")
        self.assertNotIn("docs/misc/무관.md", by)
        later = next(r for r in rel if r["reason"] == "later_same_identifier")
        self.assertEqual(later["shared"], ["persist_dir"])
        self.assertEqual(later["via"], "docs/plan/plan_26052418_설계.md")

    def test_related_for_excludes_hits_and_caps(self):
        """relatedFor: 결과에 이미 있는 문서는 빼고, max로 자르며, 0이면 빈 목록"""
        idx = build_link_index(DOCS)
        hits = [{"path": "docs/plan/plan_26052418_설계.md", "spanLines": ["`persist_dir`"]}, {"path": "docs/devlog/devlog_26060100_교체.md", "spanLines": []}]
        rel = related_for(idx, hits, 10)
        self.assertFalse(any(r["path"] == "docs/devlog/devlog_26060100_교체.md" for r in rel))
        self.assertEqual(len(related_for(idx, hits, 1)), 1)
        self.assertEqual(related_for(idx, hits, 0), [])

    def test_common_identifier_not_linked(self):
        """buildLinkIndex: 말뭉치 대부분에 나오는 흔한 식별자는 연결에 쓰지 않는다"""
        many = [doc(f"docs/d/devlog_260601{i:02d}_x.md", f"260601{i:02d}", "x", ["`app.serve` 기동"]) for i in range(20)]
        idx = build_link_index(many)
        rel = related_for(idx, [{"path": many[0]["path"], "spanLines": ["`app.serve`"]}], 10)
        self.assertEqual([r for r in rel if r["reason"] == "later_same_identifier"], [])

    def test_query_token_scopes_identifier(self):
        """relatedFor: 질의 토큰과 같은 식별자가 구간에 있으면 그 식별자로만 이후 문서를 고른다(흔한 공통 식별자 잡음 억제)"""
        docs = [
            doc("docs/plan/plan_26050100_a.md", "26050100", "a", ["`persist_dir` 와 `api_key` 설정"]),
            doc("docs/devlog/devlog_26050200_b.md", "26050200", "b", ["persist_dir 교체"]),
            doc("docs/devlog/devlog_26050300_c.md", "26050300", "c", ["api_key 갱신"]),
        ]
        idx = build_link_index(docs)
        hit = [{"path": docs[0]["path"], "spanLines": docs[0]["lines"]}]
        scoped = [r["path"] for r in related_for(idx, hit, 10, ["persist_dir"]) if r["reason"] == "later_same_identifier"]
        self.assertEqual(scoped, ["docs/devlog/devlog_26050200_b.md"])
        everything = js_sorted(r["path"] for r in related_for(idx, hit, 10, ["설정"]) if r["reason"] == "later_same_identifier")
        self.assertEqual(everything, ["docs/devlog/devlog_26050200_b.md", "docs/devlog/devlog_26050300_c.md"])


if __name__ == "__main__":
    unittest.main()
