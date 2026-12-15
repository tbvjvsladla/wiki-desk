import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tree import PREAMBLE_LEVEL, heading_path_at, heading_tree, scan_lines  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

DOC = [
    "---",  # 1
    "title: x",  # 2
    "---",  # 3
    "서문 문단",  # 4
    "",  # 5
    "# 개요",  # 6
    "본문",  # 7
    "## 설치 ##",  # 8
    "```bash",  # 9
    "# 주석은 헤딩 아님",  # 10
    "```",  # 11
    "### 세부",  # 12
    "## 구성",  # 13
    "~~~",  # 14
    "## 펜스 안",  # 15
    "~~~",  # 16
    "# 부록",  # 17
    "끝",  # 18
]


class TreeTest(unittest.TestCase):
    def test_preamble_nesting_fence_end(self):
        """headingTree: 서문 level0, 중첩, 펜스 내부 무시, end 계산"""
        tree = heading_tree(DOC, 4)
        self.assertEqual(len(tree), 3)
        self.assertEqual(
            {**tree[0], "children": len(tree[0]["children"])},
            {"level": PREAMBLE_LEVEL, "title": "", "start": 4, "end": 5, "children": 0},
        )
        _, overview, appendix = tree
        self.assertEqual(overview["title"], "개요")
        self.assertEqual(overview["start"], 6)
        self.assertEqual(overview["end"], 16)
        self.assertEqual(
            [[c["title"], c["level"], c["start"], c["end"]] for c in overview["children"]],
            [["설치", 2, 8, 12], ["구성", 2, 13, 16]],
        )
        self.assertEqual(
            [[c["title"], c["start"], c["end"]] for c in overview["children"][0]["children"]],
            [["세부", 12, 12]],
        )
        self.assertEqual([appendix["title"], appendix["start"], appendix["end"]], ["부록", 17, 18])

    def test_frontmatter_hash_is_not_heading(self):
        """headingTree: frontmatter 구간의 '#'은 헤딩으로 보지 않는다"""
        lines = ["---", "# 가짜", "---", "# 진짜"]
        tree = heading_tree(lines, 4)
        self.assertEqual([n["title"] for n in tree], ["진짜"])

    def test_empty_preamble_and_headingless_doc(self):
        """headingTree: 빈 서문은 level0 노드를 만들지 않고, 헤딩 없는 문서는 서문 1개"""
        self.assertEqual(heading_tree(["", "# a"], 1)[0]["level"], 1)
        only = heading_tree(["본문만", "둘째 줄"], 1)
        self.assertEqual(only, [{"level": 0, "title": "", "start": 1, "end": 2, "children": []}])
        self.assertEqual(heading_tree([], 1), [])

    def test_non_heading_forms_and_crlf(self):
        """headingTree: '#' 뒤 공백 없음·7개는 헤딩 아님, 4칸 들여쓰기 아님, CRLF 제거"""
        tree = heading_tree(["#태그", "####### 일곱", "    # 코드", "# 제목\r"], 1)
        self.assertEqual([[n["level"], n["title"], n["start"]] for n in tree], [[0, "", 1], [1, "제목", 4]])

    def test_skipped_levels_use_stack(self):
        """headingTree: 상위 레벨 건너뛰기(### 다음 #)도 스택으로 처리"""
        tree = heading_tree(["### 깊음", "# 얕음", "### 다시"], 1)
        self.assertEqual([[n["title"], n["end"]] for n in tree], [["깊음", 1], ["얕음", 3]])
        self.assertEqual(tree[1]["children"][0]["title"], "다시")

    def test_longer_fence_not_closed_by_shorter(self):
        """scanLines: 더 긴 펜스는 짧은 펜스로 닫히지 않는다"""
        kinds = scan_lines(["````", "```", "# x", "````", "# y"], 1)["kinds"]
        self.assertEqual(kinds, ["fence", "code", "code", "fence", "heading"])

    def test_body_start_out_of_range_raises(self):
        """headingTree: bodyStartLine 범위 밖은 throw"""
        for bad in (0, 3, 1.5):
            with self.subTest(body_start_line=bad):
                with self.assertRaisesRegex(WikiDeskError, "bodyStartLine 범위 오류"):
                    heading_tree(["a"], bad)

    def test_heading_path_at(self):
        """headingPathAt: 루트→가장 깊은 헤딩, 서문은 빈 경로"""
        tree = heading_tree(DOC, 4)
        self.assertEqual(heading_path_at(tree, 4), [])
        self.assertEqual(heading_path_at(tree, 12), ["개요", "설치", "세부"])
        self.assertEqual(heading_path_at(tree, 15), ["개요", "구성"])
        self.assertEqual(heading_path_at(tree, 2), [])

    def test_many_headings(self):
        """headingTree: 헤딩 수가 매우 많아도 첫 헤딩 위치를 구한다(cs-15: spread 인자 상한 없음)"""
        many = 300_000  # V8 spread 인자 한도를 넘는 규모
        lines = ["서문", *(f"# h{i}" for i in range(many))]
        tree = heading_tree(lines, 1)
        self.assertEqual(len(tree), many + 1)
        self.assertEqual(tree[0], {"level": 0, "title": "", "start": 1, "end": 1, "children": []})
        self.assertEqual(tree[1]["start"], 2)


if __name__ == "__main__":
    unittest.main()
