import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from read import parse_ref, read_span  # noqa: E402
from types_ import WikiDeskError  # noqa: E402


class ReadTest(unittest.TestCase):
    def test_parse_ref_ok_and_colon_in_path(self):
        """parseRef: 정상·경로에 ':' 포함"""
        self.assertEqual(parse_ref("docs/a.md:3-7"), {"path": "docs/a.md", "start": 3, "end": 7})
        self.assertEqual(parse_ref("x:y.md:1-1"), {"path": "x:y.md", "start": 1, "end": 1})

    def test_parse_ref_errors(self):
        """parseRef: 형식·범위 오류는 throw"""
        cases = [
            ("docs/a.md", "ref 형식 오류"),
            ("docs/a.md:3", "ref 형식 오류"),
            (":1-2", "ref 형식 오류"),
            ("a.md:-1-2", "ref 형식 오류"),
            ("a.md:0-2", "ref 범위 오류"),
            ("a.md:5-4", "ref 범위 오류"),
        ]
        for ref, pattern in cases:
            with self.subTest(ref=ref):
                with self.assertRaisesRegex(WikiDeskError, pattern):
                    parse_ref(ref)

    def test_read_span_inclusive(self):
        """readSpan: 1-based 포함 범위"""
        lines = ["a", "b", "c"]
        self.assertEqual(read_span(lines, 1, 1), "a")
        self.assertEqual(read_span(lines, 2, 3), "b\nc")

    def test_read_span_errors(self):
        """readSpan: 파일 밖·역순·비정수는 throw"""
        lines = ["a", "b"]
        for src, start, end in ((lines, 0, 1), (lines, 2, 3), (lines, 2, 1), (lines, 1.5, 2), ([], 1, 1)):
            with self.subTest(lines=src, start=start, end=end):
                with self.assertRaisesRegex(WikiDeskError, "span 범위 오류"):
                    read_span(src, start, end)


if __name__ == "__main__":
    unittest.main()
