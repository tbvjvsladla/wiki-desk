# jscompat 정규식 번역(PY 전용 모듈): 사용자 정규식이 Node 24 `new RegExp`와 같은 결과를 내는지.
# 기대값은 같은 패턴을 Node 24.15에서 실행한 결과다. 계약·응답 경로의 TS·PY 교차 비교는 `.campaign/gates/parity.py`.
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "src"))

from contract import validate_contract  # noqa: E402
from init import init_from_answers  # noqa: E402
from jscompat import compile_js_regex, js_regex_groups, parse_json, stringify  # noqa: E402
from mapping import infer_from_path  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "contract" / "valid.json"
RECOMMENDED = SKILL / "assets" / "init" / "recommended.answers.json"
ANY_CHAR_TITLE = "^(?<prefix>[a-z]+)_(?<yymmddhh>\\d{8})_(?<title>[\\s\\S]+)\\.md$"
DUPLICATE_NAMES = ("^(?:(?<prefix>plan)_(?<yymmddhh>\\d{8})|(?<prefix>devlog)_(?<yymmddhh>\\d{8}))"
                   "_(?<title>.+)\\.md$")
QUANTIFIED_LOOKBEHIND = "^(?<prefix>[a-z]+)_(?<yymmddhh>\\d{8})_(?<title>(?<=_)*.+)\\.md$"


def groups(source: str, text: str) -> dict | None:
    return js_regex_groups(compile_js_regex(source), text)


def matched(source: str, text: str, unicode: bool = False) -> str | None:
    """`source.exec(text)?.[0]`(u 모드는 코드 포인트 문자열 그대로)"""
    if unicode:
        m = compile_js_regex(source, unicode=True).search(text)
        return None if m is None else m.group(0)
    if js_regex_groups(compile_js_regex(source), text) is None:
        return None
    return compile_js_regex(source).search(text).group(0)


class ClassEscapeTest(unittest.TestCase):
    def test_negated_escapes_inside_class(self):
        """클래스 안 `\\D`·`\\W`·`\\S`를 JS 집합으로 펼친다"""
        self.assertEqual(matched("[\\s\\S]+", "a\nb c"), "a\nb c")
        self.assertEqual(matched("[\\S]+", "ab c"), "ab")
        self.assertEqual(matched("[^\\S]+", "ab \t　c"), " \t　")
        self.assertEqual(matched("[\\D]+", "ab12c"), "ab")
        self.assertEqual(matched("[^\\D]+", "ab12c"), "12")
        self.assertEqual(matched("[\\W]+", "ab-+_c"), "-+")
        self.assertEqual(matched("[^\\W]+", "-+ab_c"), "ab_c")
        self.assertEqual(matched("[\\W\\d]+", "ab-1_c"), "-1")
        self.assertEqual(matched("[\\W]", "가"), "가")
        self.assertEqual(matched("[\\S]", "\U0001f600", unicode=True), "\U0001f600")

    def test_class_escape_as_range_end(self):
        """비유니코드 모드는 `[\\S-a]`를 세 원소로 읽고, u 모드는 거부한다"""
        self.assertEqual(matched("[\\S-a]+", "x-a"), "x-a")
        self.assertEqual(matched("[a-\\S]+", "a-x"), "a-x")
        with self.assertRaises(re.error):
            compile_js_regex("[\\S-a]", unicode=True)

    def test_control_letter_inside_class(self):
        """비유니코드 모드의 클래스 안 `\\c`는 숫자와 `_`도 제어 글자로 읽는다(클래스 밖은 글자 그대로)"""
        self.assertEqual([matched("[\\c_]", s) for s in ("_", "\\", "c", "\x1f")], [None, None, None, "\x1f"])
        self.assertEqual([matched("[\\c0]", s) for s in ("0", "\x10", "c")], [None, "\x10", None])
        self.assertEqual([matched("[\\c*]", s) for s in ("*", "\\", "c", "\n")], ["*", "\\", "c", None])
        self.assertEqual(matched("\\c_", "\\c_"), "\\c_")
        with self.assertRaises(re.error):
            compile_js_regex("[\\c_]", unicode=True)


class NamedGroupTest(unittest.TestCase):
    def test_duplicate_names_in_alternatives(self):
        """서로 다른 대안의 같은 이름 그룹은 받고, 참여한 그룹의 값을 낸다"""
        self.assertEqual(groups(DUPLICATE_NAMES, "plan_26121310_가.md"),
                         {"prefix": "plan", "yymmddhh": "26121310", "title": "가"})
        self.assertEqual(groups(DUPLICATE_NAMES, "devlog_26121310_나.md"),
                         {"prefix": "devlog", "yymmddhh": "26121310", "title": "나"})
        self.assertEqual(groups("(?:(?<a>x)|(?<a>y))+", "xy"), {"a": "y"})
        self.assertEqual(groups("(?:(?<a>x)|(?<a>y))+", "yx"), {"a": "x"})
        self.assertEqual(groups("(?<a>(?<a>x)y|z)", "xy"), {"a": "x"})
        self.assertEqual(groups("(?<b>x)|(?<a>y)|(?<b>z)", "z"), {"b": "z", "a": None})
        self.assertEqual(list(groups("(?<b>x)|(?<a>y)|(?<b>z)", "z")), ["b", "a"])

    def test_duplicate_name_backreference(self):
        """같은 이름 역참조는 참여한 그룹을 가리킨다"""
        self.assertEqual([matched("(?:(?<a>x)|(?<a>y))\\k<a>", s) for s in ("xx", "yy", "xy")], ["xx", "yy", None])

    def test_duplicate_names_follow_v8(self):
        """같은 이름을 받을지는 Node(V8) 판정과 같다"""
        accepted = ["(?<a>x)|(?<a>y)|(?<a>z)", "(?<a>x)|(?:(?<a>y)|(?<a>z))", "(?<a>(?<a>x)|y)",
                    "(?<a>x)(?:y|(?<a>z))", "(?:q|(?<a>x))(?:|(?<a>y))", "((?<a>x))|(?<a>y)"]
        rejected = ["(?<a>x)(?<a>y)", "(?:(?<a>x)|(?<a>y))(?<a>z)", "(?<a>x|(?<a>y))", "(?<a>x)(?:(?<a>z)|y)",
                    "(?<a>x)(y|(?<a>z))", "(?:(?<a>x)|(?<a>y)(?<a>z))", "(?:(?<a>x)|(?<a>y))(?:p|(?<a>z))"]
        for source in accepted:
            with self.subTest(source=source):
                compile_js_regex(source)
        for source in rejected:
            with self.subTest(source=source), self.assertRaises(re.error):
                compile_js_regex(source)
        self.assertEqual(groups("(?<a>x)(?:y|(?<a>z))", "xz"), {"a": "z"})

    def test_js_identifier_names(self):
        """JS 식별자 이름(`$`, `\\u` 이스케이프)을 받고 원래 이름으로 돌려준다"""
        self.assertEqual(groups("(?<a$>x)", "x"), {"a$": "x"})
        self.assertEqual(groups("(?<$>x)", "x"), {"$": "x"})
        self.assertEqual(groups("(?<\\u0061>x)\\k<a>", "xx"), {"a": "x"})
        self.assertEqual(groups("(?<\\u{61}b>x)", "x"), {"ab": "x"})
        with self.assertRaises(re.error):
            compile_js_regex("(?<1a>x)")
        with self.assertRaises(re.error):
            compile_js_regex("(?<a>x)\\k<b>")


class QuantifierTest(unittest.TestCase):
    def test_large_repeat_counts(self):
        """큰 반복 수는 V8처럼 2^31-1로 줄인다(OverflowError 없음)"""
        self.assertEqual(matched(".{1,99999999999}", "abc"), "abc")
        self.assertIsNone(matched(".{99999999999}", "abc"))
        self.assertIsNone(matched("a{" + "9" * 5000 + "}", "a"))
        compile_js_regex("a{2147483648,2147483647}")
        with self.assertRaisesRegex(re.error, "out of order"):
            compile_js_regex("a{2147483647,2147483646}")
        with self.assertRaisesRegex(re.error, "out of order"):
            compile_js_regex("a{3,2}")

    def test_lookaround_quantifiers(self):
        """뒤보기 반복은 두 모드 모두 거부, 앞보기 반복은 비유니코드 모드에서만 받는다"""
        for source in ("(?<title>(?<=d)*.+)", "(?<=d)+a", "(?<!d){2}a"):
            with self.subTest(source=source), self.assertRaisesRegex(re.error, "nothing to repeat"):
                compile_js_regex(source)
        self.assertEqual(matched("(?=d)*d", "da"), "d")
        self.assertEqual(matched("(?!d)?a", "da"), "a")
        with self.assertRaises(re.error):
            compile_js_regex("(?=d)*d", unicode=True)


class VariableLookbehindTest(unittest.TestCase):
    def test_variable_width_lookbehind_is_explicit_error(self):
        """가변 폭 뒤보기는 Python `re`로 옮길 수 없어 PY 제한을 밝힌 `re.error`가 된다"""
        for source in ("(?<=ab|c)d", "(?<=a+)d"):
            with self.subTest(source=source), self.assertRaisesRegex(re.error, "가변 폭 뒤보기.*PY 제한"):
                compile_js_regex(source)
        self.assertEqual(matched("(?<=ab)d", "abd"), "d")


class UserPatternPathTest(unittest.TestCase):
    """계약 `filename_pattern`과 응답 ⑤=4 경로(TS가 받는 패턴을 PY도 받는다)"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wd-jscompat-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def contract_with(self, pattern: str) -> dict:
        raw = parse_json(FIXTURE.read_text(encoding="utf-8"))
        raw["filename_pattern"] = pattern
        return raw

    def plan_with(self, pattern: str) -> dict:
        answers = json.loads(RECOMMENDED.read_text(encoding="utf-8"))
        answers["answers"]["filename_rule"] = {"choice": 4, "pattern": pattern}
        root = Path(self.tmp) / "demo-project"
        root.mkdir(exist_ok=True)
        file = Path(self.tmp) / "answers.json"
        file.write_bytes(stringify(answers, 2).encode("utf-8"))
        return init_from_answers(str(root), str(file), apply=False, now="2026-12-13T00:00:00Z")

    def test_contract_accepts_ts_patterns(self):
        for pattern in (ANY_CHAR_TITLE, DUPLICATE_NAMES, ".{1,99999999999}" + ANY_CHAR_TITLE):
            with self.subTest(pattern=pattern):
                self.assertEqual(validate_contract(self.contract_with(pattern))["filename_pattern"], pattern)
        with self.assertRaisesRegex(WikiDeskError, "계약 filename_pattern: 정규식 오류"):
            validate_contract(self.contract_with(QUANTIFIED_LOOKBEHIND))

    def test_infer_from_path_with_ts_patterns(self):
        self.assertEqual(infer_from_path("docs/plan_26121310_가_나.md", ANY_CHAR_TITLE),
                         {"matches": True, "prefix": "plan", "yymmddhh": "26121310", "koTitle": "가 나"})
        self.assertEqual(infer_from_path("docs/devlog_26121310_기록.md", DUPLICATE_NAMES),
                         {"matches": True, "prefix": "devlog", "yymmddhh": "26121310", "koTitle": "기록"})
        control = "^(?<prefix>[a-z]+)_(?<yymmddhh>\\d{8})_(?<title>[^\\c_]+)\\.md$"
        self.assertTrue(infer_from_path("docs/plan_26121310_가_나.md", control)["matches"])

    def test_answers_filename_rule(self):
        for pattern in (ANY_CHAR_TITLE, DUPLICATE_NAMES):
            with self.subTest(pattern=pattern):
                self.assertIsNone(self.plan_with(pattern)["blocked"])
        with self.assertRaisesRegex(WikiDeskError, "answers.filename_rule.pattern: 정규식 오류"):
            self.plan_with(QUANTIFIED_LOOKBEHIND)


if __name__ == "__main__":
    unittest.main()
