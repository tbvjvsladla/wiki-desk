import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from query import find_spans, split_blocks  # noqa: E402
from tokenize_ import tokenize  # noqa: E402
from tree import heading_tree  # noqa: E402

CFG = {
    "bm25_k1": 1.2,
    "bm25_b": 0.75,
    "field_boost": {"title": 3, "heading": 2, "meta": 1.5, "body": 1},
    "authority_weight": 0.1,
    "span_max_lines": 4,
    "result_limit": 10,
    "spans_per_result": 2,
    "match_lines_max": 10,
    "related_max": 5,
    "span_group_coverage": False,
}

LINES = [
    "---",  # 1
    "type: devlog",  # 2
    "---",  # 3
    "서문: 임베딩 이야기",  # 4
    "",  # 5
    "# 설정",  # 6
    "",  # 7
    "gemini-embedding-2 임베딩 차원은",  # 8
    "3072이다.",  # 9
    "",  # 10
    "무관한 문단",  # 11
    "## 코드",  # 12
    "```yaml",  # 13
    "a: 1",  # 14
    "",  # 15
    "b: 2",  # 16
    "embedding_dim: 768",  # 17
    "c: 3",  # 18
    "d: 4",  # 19
    "```",  # 20
    "# 다른 장",  # 21
    "차원 이야기 차원 차원",  # 22
]
DOC = {"path": "docs/a.md", "sha256": "x", "title": "", "metaText": "", "lines": LINES, "bodyStartLine": 4,
       "authorityRank": 0}


def weights(q, idf=None):
    """테스트용 가중치: 질의 토큰마다 지정 idf"""
    idf = idf if idf is not None else {}
    return {t: idf[t] if idf.get(t) is not None else 1 for t in tokenize(q)}


class SplitBlocksTest(unittest.TestCase):
    def test_paragraphs_headings_fences(self):
        """splitBlocks: 빈 줄 문단, 헤딩은 첫 블록에 붙음, 펜스는 빈 줄 포함 통째, frontmatter 제외"""
        self.assertEqual(split_blocks(LINES, 4), [
            {"start": 4, "end": 4},
            {"start": 6, "end": 9},
            {"start": 11, "end": 11},
            {"start": 12, "end": 20},
            {"start": 21, "end": 22},
        ])

    def test_paragraph_stops_at_heading(self):
        """splitBlocks: 문단은 헤딩 경계를 넘지 않는다"""
        self.assertEqual(split_blocks(["가", "# 나", "다", "## 라"], 1), [
            {"start": 1, "end": 1},
            {"start": 2, "end": 3},
            {"start": 4, "end": 4},
        ])

    def test_unclosed_fence_to_end(self):
        """splitBlocks: 닫히지 않은 펜스는 파일 끝까지 한 블록"""
        self.assertEqual(split_blocks(["글", "```", "x", "", "# 안"], 1), [{"start": 1, "end": 1}, {"start": 2, "end": 5}])


class FindSpansTest(unittest.TestCase):
    def test_coverage_first_with_ref_and_lines(self):
        """findSpans: 서로 다른 질의 토큰을 많이 덮는 블록이 1순위, ref·heading_path·원문 줄번호"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("gemini-embedding-2 임베딩 차원"), CFG)
        self.assertEqual(len(spans), CFG["spans_per_result"])
        self.assertEqual(spans[0], {"ref": "docs/a.md:6-9", "heading_path": ["설정"], "start": 6, "end": 9,
                                    "section": {"heading": "설정", "start": 6, "end": 20}})

    def test_coverage_beats_repetition(self):
        """findSpans: 반복보다 커버리지 — tf 포화로 '차원' 반복 블록이 밀린다"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("임베딩 차원"), CFG)
        self.assertEqual(spans[0]["start"], 6)
        # 서문(임베·베딩 2종, 각 1회)이 '차원' 4회 반복 블록보다 앞선다
        self.assertEqual([s["start"] for s in spans], [6, 4])

    def test_idf_changes_rank(self):
        """findSpans: idf 가중이 순위를 바꾼다"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("임베딩 차원", {"임베": 0.01, "베딩": 0.01, "차원": 5}), CFG)
        self.assertEqual(spans[0]["start"], 21)

    def test_long_code_block_windowed(self):
        """findSpans: 긴 코드 블록은 span_max_lines 창으로 최고 밀도 구간만 자른다"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("embedding_dim"), {**CFG, "spans_per_result": 1})
        self.assertEqual(len(spans), 1)
        s = spans[0]
        self.assertLessEqual(s["end"] - s["start"] + 1, CFG["span_max_lines"])
        self.assertTrue(s["start"] <= 17 <= s["end"] and s["start"] >= 12 and s["end"] <= 20)
        self.assertEqual(s["start"], 14)  # 동점 창 중 가장 앞(14~17)
        self.assertEqual(s["heading_path"], ["설정", "코드"])

    def test_spans_disjoint_and_capped(self):
        """findSpans: span끼리 겹치지 않고 spans_per_result를 넘지 않는다"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("임베딩 차원 embedding"), {**CFG, "spans_per_result": 10})
        self.assertLessEqual(len(spans), 10)
        ordered = sorted(spans, key=lambda s: s["start"])
        for i in range(1, len(ordered)):
            self.assertLess(ordered[i - 1]["end"], ordered[i]["start"])
        self.assertTrue(all(s["start"] >= DOC["bodyStartLine"] for s in spans))

    def test_preamble_has_empty_heading_path(self):
        """findSpans: 서문 매칭은 빈 heading_path"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("서문"), CFG)
        self.assertEqual(spans, [{"ref": "docs/a.md:4-4", "heading_path": [], "start": 4, "end": 4,
                                  "section": {"heading": "", "start": 4, "end": 5}}])

    def test_heading_only_match_includes_first_content(self):
        """findSpans: 헤딩만 매칭돼도 섹션 첫 내용과 함께 나온다"""
        tree = heading_tree(LINES, 4)
        spans = find_spans(DOC, tree, weights("설정"), CFG)
        self.assertEqual([spans[0]["start"], spans[0]["end"]], [6, 9])

    def test_no_match_or_empty_weights(self):
        """findSpans: 매칭 없음·빈 가중치 → 빈 배열"""
        tree = heading_tree(LINES, 4)
        self.assertEqual(find_spans(DOC, tree, weights("없는말"), CFG), [])
        self.assertEqual(find_spans(DOC, tree, {}, CFG), [])

    def test_substring_only_is_not_match(self):
        """findSpans: 부분 문자열만 겹치고 토큰은 다르면 매칭 아님(사전 필터 오탐 제거)"""
        d = {**DOC, "lines": ["configuration 설명"], "bodyStartLine": 1}
        self.assertEqual(find_spans(d, heading_tree(d["lines"], 1), weights("config"), CFG), [])

    def test_group_coverage_picks_other_group(self):
        """findSpans span_group_coverage: 같은 그룹만 덮는 두 블록 대신 다른 그룹 블록을 둘째로 고른다"""
        # P4b 그룹 커버리지 knob: 둘째 이후 구간은 아직 덮지 않은 질의 그룹을 우선
        lines = ["# 문서", "임베딩 차원 임베딩 차원", "", "임베딩 차원 다시", "", "포트 번호", ""]
        d = {"path": "g.md", "sha256": "x", "title": "", "metaText": "", "lines": lines, "bodyStartLine": 1,
             "authorityRank": 0}
        tree = heading_tree(lines, 1)
        w = weights("임베딩 차원 포트")
        groups = [tokenize("임베딩 차원"), tokenize("포트")]
        off = [s["start"] for s in find_spans(d, tree, w, {**CFG, "spans_per_result": 2}, groups)]
        on = [s["start"] for s in find_spans(d, tree, w, {**CFG, "spans_per_result": 2, "span_group_coverage": True}, groups)]
        self.assertEqual(off, [1, 4])
        self.assertEqual(on, [1, 6])


if __name__ == "__main__":
    unittest.main()
