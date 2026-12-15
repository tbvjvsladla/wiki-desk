import datetime
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from frontmatter import body_text, emit_yaml, locate, parse_yaml, resolve_plain, split_frontmatter, try_parse_yaml  # noqa: E402
from jscompat import deep_strict_equal, js_items, stringify  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

# 관례형 frontmatter(docs/plan 형태 + 블록 스칼라·중첩 매핑 확장) — 합성 예시
PLAN_FM = "\n".join([
    "---",
    "title: 예시 검색도구 도입·전후 비교 — 설계",
    "created: 2026-10-14",
    "document_type: plan",
    "ouroboros_interview_id: interview_20260901_120000",
    "ouroboros_seed_id: seed_0123456789ab",
    "related_issued: null   # operator 직접 지시(대화) — issued SDD 없음",
    "status: issued   # 2026-09-29 P3-4에서 확정값 반영",
    "related_plan: docs/plan/plan_26080101_예시_*(설계·구현) / docs/plan/plan_26080201_*",
    "branches: [branch-a, branch-b]",
    "workspace_scope: [example-project]",
    "depends_on:",
    "  - docs/plan/plan_26082801_예시_선행_설계.md   # 개정 code-style 기준",
    "review:",
    "  owner: operator",
    "  gates:",
    "    hitl: true",
    "    rounds: 3",
    "note: |",
    "  첫 줄",
    "    들여쓴 줄",
    "",
    "  빈 줄 뒤",
    "---",
    "",
    "# 본문",
    "",
])

UNCLOSED = {"kind": "error", "raw": None, "error": "frontmatter 닫힘 구분선(---) 없음", "bodyStartLine": 1}

# YAML 1.1(PyYAML)·1.2 core 어느 쪽에서든 비문자열로 읽힐 수 있는 문자열
AMBIGUOUS = [
    "0x1F", "0o17", "017", "0b101", "1_000", "+1", "-1", "0", "3.14", "1.", ".5", "+.5", "1e3", "1E-3",
    ".inf", "-.Inf", "+.INF", ".nan", ".NaN", "1:20", "12:30:45",
    "y", "Y", "n", "N", "yes", "Yes", "YES", "no", "No", "NO", "on", "On", "ON", "off", "Off", "OFF",
    "true", "True", "TRUE", "tRUE", "false", "fAlse", "null", "Null", "NULL", "nULL", "~",
    "2026-10-14", "2026-10-14T09:00:00+09:00", "2026-10-14 09:00:00", "2026-10-14t09:00:00z", "=", "<<",
]


class FrontmatterTest(unittest.TestCase):
    def assert_deep(self, actual, expected, msg=None):
        """`assert.deepEqual`(strict): bool과 수, -0과 0을 구분한다."""
        self.assertEqual(actual, expected, msg)
        self.assertTrue(deep_strict_equal(actual, expected), msg or f"{actual!r} !== {expected!r}")

    def ok_data(self, fm):
        """kind="ok"를 단언하고 data를 꺼낸다"""
        self.assertEqual(fm["kind"], "ok", stringify(fm))
        return fm["data"]

    def test_split_plan_frontmatter(self):
        """splitFrontmatter: 관례형 plan frontmatter를 서브셋으로 파싱한다"""
        fm = split_frontmatter(PLAN_FM)
        self.assertEqual(fm["bodyStartLine"], 25)
        self.assert_deep(self.ok_data(fm), {
            "title": "예시 검색도구 도입·전후 비교 — 설계",
            "created": "2026-10-14",  # ISO 날짜는 문자열 유지
            "document_type": "plan",
            "ouroboros_interview_id": "interview_20260901_120000",
            "ouroboros_seed_id": "seed_0123456789ab",
            "related_issued": None,  # 값 뒤 `# 주석` 제거
            "status": "issued",
            "related_plan": "docs/plan/plan_26080101_예시_*(설계·구현) / docs/plan/plan_26080201_*",
            "branches": ["branch-a", "branch-b"],
            "workspace_scope": ["example-project"],
            "depends_on": ["docs/plan/plan_26082801_예시_선행_설계.md"],
            "review": {"owner": "operator", "gates": {"hitl": True, "rounds": 3}},
            "note": "첫 줄\n  들여쓴 줄\n\n빈 줄 뒤\n",
        })
        self.assertEqual(body_text(PLAN_FM, fm), "\n# 본문\n")

    def test_split_none(self):
        """splitFrontmatter: frontmatter 없음 → kind none, bodyStartLine 1"""
        self.assert_deep(split_frontmatter("# 제목\n---\n본문\n"), {"kind": "none", "bodyStartLine": 1})
        self.assert_deep(split_frontmatter(""), {"kind": "none", "bodyStartLine": 1})

    def test_split_crlf_bom(self):
        """splitFrontmatter: CRLF·BOM 허용, 본문 바이트 보존"""
        text = "\ufeff---\r\ntype: Reference\r\ntags: [a, b]\r\n---\r\n본문\r\n"
        fm = split_frontmatter(text)
        self.assert_deep(self.ok_data(fm), {"type": "Reference", "tags": ["a", "b"]})
        self.assertEqual(fm["bodyStartLine"], 5)
        self.assertEqual(body_text(text, fm), "본문\r\n")

    def test_split_unclosed(self):
        """splitFrontmatter: 닫힘 구분선이 없으면 throw하지 않고 kind error(raw null)"""
        text = "---\ntype: R\n본문\n"
        self.assert_deep(split_frontmatter(text), UNCLOSED)
        self.assert_deep(split_frontmatter("---"), UNCLOSED)
        self.assert_deep(split_frontmatter("\ufeff---\r\n"), UNCLOSED)
        self.assertEqual(body_text(text, split_frontmatter(text)), text)  # 본문 = 원문 전체

    def test_split_yaml_error(self):
        """splitFrontmatter: YAML 파싱 실패 → kind error(raw·사유·bodyStartLine 유지)"""
        self.assert_deep(split_frontmatter('---\ntitle: "a" 뒤\n---\n본문\n'), {
            "kind": "error",
            "raw": 'title: "a" 뒤\n',
            "error": "1행: 따옴표 스칼라 뒤 잔여 내용",
            "bodyStartLine": 4,
        })

    def test_locate_result_kinds(self):
        """locate: 결과형(none·unclosed·found), throw 없음, bodyStartLine 항상 제공"""
        self.assert_deep(locate("# x\n"), {"kind": "none", "bodyStartLine": 1})
        self.assert_deep(locate("---\na: 1\n"), {"kind": "unclosed", "bodyStartLine": 1})
        self.assert_deep(locate("---\na: 1\r\nb: 2\n--- \nbody"), {"kind": "found", "raw": "a: 1\r\nb: 2\n", "bodyStartLine": 5})
        self.assert_deep(locate("\ufeff---\n---\n"), {"kind": "found", "raw": "", "bodyStartLine": 3})
        self.assert_deep(locate("--- x\n---\n"), {"kind": "none", "bodyStartLine": 1})

    def test_split_empty_frontmatter(self):
        """splitFrontmatter: 빈 frontmatter는 빈 매핑, 닫는 줄 뒤 본문 없음"""
        fm = split_frontmatter("---\n---")
        self.assert_deep(self.ok_data(fm), {})
        self.assertEqual(fm["bodyStartLine"], 3)
        self.assertEqual(body_text("---\n---", fm), "")

    def test_parse_scalars(self):
        """parseYaml: 스칼라 해석(YAML 1.2 core 서브셋)"""
        data = parse_yaml("\n".join([
            "s: plain text",
            "q1: 'it''s'",
            'q2: "tab\\tnl\\n\\u00e9 \\"q\\""',
            "i: 42",
            "neg: -7",
            "f: 0.5",
            "e: 1e3",
            "big: 12345678901234567890",
            "t: true",
            "fl: False",
            "n1: ~",
            "n2:",
            "yes_word: yes",
            "date: 2026-10-14",
            "ts: 2026-06-30T14:00:00Z",
            "ver: '0.2'",
            "url: https://example.com/a#frag",
            "hash: a#b",
        ]))
        self.assert_deep(data, {
            "s": "plain text",
            "q1": "it's",
            "q2": 'tab\tnl\né "q"',
            "i": 42,
            "neg": -7,
            "f": 0.5,
            "e": 1000,
            "big": "12345678901234567890",  # 안전 정수 범위 밖은 문자열 유지
            "t": True,
            "fl": False,
            "n1": None,
            "n2": None,
            "yes_word": "yes",
            "date": "2026-10-14",
            "ts": "2026-06-30T14:00:00Z",
            "ver": "0.2",
            "url": "https://example.com/a#frag",
            "hash": "a#b",
        })

    def test_parse_block_lists(self):
        """parseYaml: 블록 리스트(같은 들여쓰기·콤팩트 매핑·중첩 리스트)"""
        data = parse_yaml("\n".join(
            ["tags:", "- a", "- b", "sources:", "- id: x", "  resource: https://e.com", "- id: y", "nested:",
             "  - - 1", "    - 2", "  -", "    - 3"]))
        self.assert_deep(data, {
            "tags": ["a", "b"],
            "sources": [{"id": "x", "resource": "https://e.com"}, {"id": "y"}],
            "nested": [[1, 2], [3]],
        })

    def test_parse_flow_collections(self):
        """parseYaml: 흐름 매핑·시퀀스(OKF generated/verified 표기)"""
        data = parse_yaml("\n".join([
            "generated: { by: reference_agent/gemini-2.5-pro, at: 2026-06-30T14:00:00Z }",
            "verified:",
            "  - { by: human:jsmith@acme, at: 2026-07-01T09:00:00Z }",
            "executor:",
            "  receipt: [job_id, executed_sql, result]",
            "multi: [a,",
            "  'b, c', {k: [1, 2]}]   # 주석",
            "empty: { }",
            "emptyl: []",
        ]))
        self.assert_deep(data, {
            "generated": {"by": "reference_agent/gemini-2.5-pro", "at": "2026-06-30T14:00:00Z"},
            "verified": [{"by": "human:jsmith@acme", "at": "2026-07-01T09:00:00Z"}],
            "executor": {"receipt": ["job_id", "executed_sql", "result"]},
            "multi": ["a", "b, c", {"k": [1, 2]}],
            "empty": {},
            "emptyl": [],
        })

    def test_parse_plain_multiline_fold(self):
        """parseYaml: plain 다중 줄 접힘(OKF ga4 description 형태)"""
        data = parse_yaml("description: Computes the count or\n  in-app purchase.\nnext: x")
        self.assert_deep(data, {"description": "Computes the count or in-app purchase.", "next": "x"})

    def test_parse_block_scalars(self):
        """parseYaml: 블록 스칼라 | > 와 chomping"""
        data = parse_yaml("\n".join(
            ["lit: |", "  a", "  b", "", "keep: |+", "  a", "", "strip: |-", "  a", "fold: >", "  one", "  two", "",
             "  three", "ind: |2", "    x", "last: 1"]))
        self.assert_deep(data, {
            "lit": "a\nb\n",
            "keep": "a\n\n",
            "strip": "a",
            "fold": "one two\nthree\n",
            "ind": "  x\n",
            "last": 1,
        })

    # PyYAML safe_load 기대값과 대조(접힘 정리·keep chomp 단순화 회귀 핀)
    def test_parse_fold_more_indented_and_empty_keep(self):
        """parseYaml: 접힘의 더 들여쓴 줄·선행 빈 줄, 빈 keep 블록"""
        self.assert_deep(parse_yaml("fold: >\n  a\n    b\n  c\nlead: >\n\n  a\n"), {"fold": "a\n  b\nc\n", "lead": "\na\n"})
        self.assert_deep(parse_yaml("k: |+\n\nx: 1"), {"k": "\n", "x": 1})

    def test_parse_seq_indent_mismatch(self):
        """parseYaml: 시퀀스 항목 뒤 들여쓰기 불일치는 throw, 더 깊은 '- '는 plain 연속"""
        with self.assertRaisesRegex(WikiDeskError, "3행: 시퀀스 들여쓰기 불일치"):
            parse_yaml("a:\n  - k: 1\n   - b")
        with self.assertRaisesRegex(WikiDeskError, "3행: 시퀀스 들여쓰기 불일치"):
            parse_yaml("a:\n  - k: 1\n   z: 2")
        self.assert_deep(parse_yaml("a:\n  - x\n   - y"), {"a": ["x - y"]})  # PyYAML 동일

    def test_parse_unsupported_syntax(self):
        """parseYaml: 지원 밖 구문은 줄 위치를 담아 throw"""
        cases = [
            ("a: &x 1", r"1행: 앵커·별칭·태그"),
            ("a: 1\nb: *x", r"2행: 앵커·별칭·태그"),
            ("a: !!str 1", r"1행: 앵커·별칭·태그"),
            ("a: 1\n---\nb: 2", r"2행: 멀티문서"),
            ("%YAML 1.2\na: 1", r"1행: 디렉티브"),
            ("a:\n\t- x", r"2행: 들여쓰기에 탭"),
            ("a: 1\na: 2", r"2행: 중복 키: a"),
            ("a: {b: 1, b: 2}", r"중복 키: b"),
            ("a: 'open", r"1행: 닫히지 않은 따옴표"),
            ("- a\n- b", r"최상위는 매핑"),
            ("a: b: c", r"1행: plain 값 안의 ': '"),
            ('title: "모르면" — 정본', r"1행: 따옴표 스칼라 뒤 잔여 내용"),
            ("a: [1, 2", r"닫히지 않은 흐름"),
            ("? a\n: b", r"최상위는 매핑"),
            ("a:\n  b: 1\n   c: 2", r"3행: plain 연속 줄 안의"),
            ("a:\n  b:\n    c: 1\n   d: 2", r"4행: 예상치 못한 들여쓰기"),
            ('a: "\\q"', r"알 수 없는 이스케이프"),
        ]
        for raw, pattern in cases:
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(WikiDeskError, pattern):
                    parse_yaml(raw)
                r = try_parse_yaml(raw)
                self.assertIn("error", r, raw)

    def test_try_parse_yaml_result(self):
        """tryParseYaml: 성공은 data, 실패는 error — 예외를 던지지 않는다"""
        self.assert_deep(try_parse_yaml("a: 1"), {"data": {"a": 1}})
        self.assert_deep(try_parse_yaml("a: 1\na: 2"), {"error": "2행: 중복 키: a"})
        self.assert_deep(try_parse_yaml("# 주석만\n\n"), {"data": {}})

    def test_proto_key_is_plain_data(self):
        """parseYaml: __proto__ 키는 일반 데이터로 저장(프로토타입 오염 없음)

        런타임 고유: JS 프로토타입 검사는 PY에서 결과가 보통 dict인지와 빈 dict에 x가 없는지로 본다.
        """
        data = parse_yaml("__proto__: x\nb: 1")
        self.assertIs(type(data), dict)
        self.assertEqual([k for k, _ in js_items(data)], ["__proto__", "b"])
        self.assertNotIn("x", {})

    def test_emit_deterministic_roundtrip(self):
        """emitYaml: 결정론·키 순서 유지·왕복 의미 보존"""
        obj = {
            "z": 1,
            "a": "plain",
            "tricky": ["123", "null", "true", "- dash", "a: b", "x #c", "end:", " pad", "", "줄\n바꿈", "'q'",
                       "2026-10-14", "0.2", "tab\tin"],
            "nested": {"m": {"k": [{"id": "x", "list": [1, [2, 3]], "empty": {}}, []]}},
            "nums": [0, -1.5, 1e21],
            "flags": [True, False, None],
            "key with space": "v",
            "a: key": "colon key",
            "": "empty key",
        }
        out = emit_yaml(obj)
        self.assertEqual(out, emit_yaml(obj))  # 결정론
        self.assertEqual([k for k, _ in js_items(parse_yaml(out))], [k for k, _ in js_items(obj)])
        self.assert_deep(parse_yaml(out), obj)

    def test_emit_block_form(self):
        """emitYaml: 블록 표기 형태(빈 컬렉션은 흐름 표기)"""
        self.assertEqual(
            emit_yaml({"type": "Plan", "tags": ["plan", "x"], "source_meta": {},
                       "g": {"by": "process:a", "at": "2026-10-14T00:00:00Z"}, "l": [{"a": 1, "b": 2}]}),
            "\n".join([
                "type: Plan",
                "tags:",
                "  - plan",
                "  - x",
                "source_meta: {}",
                "g:",
                "  by: process:a",
                '  at: "2026-10-14T00:00:00Z"',  # 시각은 YAML 1.1 timestamp로 읽히지 않게 따옴표
                "l:",
                "  - a: 1",
                "    b: 2",
                "",
            ]),
        )
        self.assertEqual(emit_yaml({}), "")

    def test_emit_unrepresentable_throws(self):
        """emitYaml: 표현 불가 값은 위치를 담아 throw

        런타임 고유: PY에는 undefined가 없어 그 자리는 JSON 꼴 밖 값인 함수(typeof "function")로, Date는 datetime으로 본다.
        """
        with self.assertRaisesRegex(WikiDeskError, r"출력 불가 값\(function\): \$\.a"):
            emit_yaml({"a": lambda: None})
        with self.assertRaisesRegex(WikiDeskError, r"비유한 수\): \$\.a\[0\]"):
            emit_yaml({"a": [float("nan")]})
        with self.assertRaisesRegex(WikiDeskError, r"출력 불가 객체: \$\.a"):
            emit_yaml({"a": datetime.datetime.fromtimestamp(0, datetime.timezone.utc)})
        with self.assertRaisesRegex(WikiDeskError, r"최상위는 일반 객체"):
            emit_yaml([])

    def test_emit_quotes_ambiguous(self):
        """emitYaml: 모호한 문자열은 따옴표 — 자체 파서 왕복"""
        obj = {s: s for s in AMBIGUOUS}
        out = emit_yaml(obj)
        for s in AMBIGUOUS:
            self.assertIn(f"{stringify(s)}: {stringify(s)}\n", out, s)
        self.assert_deep(parse_yaml(out), obj)
        self.assertEqual(emit_yaml({"a": "plain", "b": "007_agent는"}), "a: plain\nb: \"007_agent는\"\n")

    # PyYAML은 필수 의존성이 아니다 — 있을 때만 확인하고 없으면 skip
    @unittest.skipUnless(importlib.util.find_spec("yaml") is not None, "PyYAML 없음")
    def test_emit_pyyaml_reads_strings(self):
        """emitYaml: PyYAML safe_load로 읽어도 키·값이 문자열로 남는다"""
        obj = {s: s for s in AMBIGUOUS}
        script = "\n".join([
            "import sys, json, yaml",
            "d = yaml.safe_load(sys.stdin.read())",
            "print(json.dumps([[k if isinstance(k, str) else repr(k), v if isinstance(v, str) else repr(v)] for k, v in d.items()]))",
        ])
        proc = subprocess.run([sys.executable, "-c", script], input=emit_yaml(obj).encode("utf-8"),
                              capture_output=True, check=True)
        rows = json.loads(proc.stdout.decode("utf-8"))
        # 정수형 키("0")는 JS 객체 순서상 앞으로 오므로 obj 키 순서로 비교
        self.assertEqual(rows, [[s, s] for s, _ in js_items(obj)])

    def test_emit_escapes_yaml_line_breaks(self):
        """emitYaml: YAML 줄바꿈 문자(NEL·U+2028·U+2029)는 이스케이프되어 왕복 보존"""
        obj = {"c": "p\u0085q", "d": "a\u2028b", "e": "x\u2029y"}
        out = emit_yaml(obj)
        self.assertNotRegex(out, "[\u0085\u2028\u2029]")
        self.assert_deep(parse_yaml(out), obj)

    def test_resolve_plain_overflow(self):
        """resolvePlain: 넘치는 실수는 원문 문자열"""
        self.assertEqual(resolve_plain("1e999"), "1e999")
        self.assertEqual(resolve_plain("1.5"), 1.5)


if __name__ == "__main__":
    unittest.main()
