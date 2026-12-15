"""JavaScript(Node) 의미를 Python에서 재현하는 도우미. TS 짝이 없는 유일한 모듈.

PY 구현이 TS 구현과 같은 바이트(JSON 출력·해시 입력·정렬 순서·정규식 일치)를 내도록
JSON 직렬화·수 표기·동등성·UTF-16 길이와 순서·공백·정규식·UTF-8·POSIX 경로 규칙을 맞춘다.
규약 정본은 작업 공간 `.campaign/notes/py-port.md`다.
"""
from __future__ import annotations

import json
import math
import os
import re
import string
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Literal, TypedDict

from types_ import WikiDeskError

# 정밀도를 잃지 않는 최대 정수(Number.MAX_SAFE_INTEGER)
MAX_SAFE_INTEGER = 2**53 - 1
# 배열 인덱스 꼴 속성 키의 상한(2^32 - 1 미만)
_ARRAY_INDEX_LIMIT = 2**32 - 1
# Number::toString이 정수·소수 표기를 쓰는 최대 지수
_PLAIN_EXPONENT_MAX = 21
# Number::toString이 0.000ddd 표기를 쓰는 최소 지수(이 값 초과)
_SMALL_EXPONENT_MIN = -6

# ECMAScript WhiteSpace + LineTerminator(`trim`·`\s`의 집합)
JS_WS = ("\t\n\v\f\r \u00a0\u1680" + "".join(chr(c) for c in range(0x2000, 0x200B))
         + "\u2028\u2029\u202f\u205f\u3000\ufeff")
# 정규식 문자 클래스 안에 넣을 수 있게 이스케이프한 JS_WS
JS_WS_CLASS = "".join(f"\\u{ord(c):04x}" for c in JS_WS)
# 줄 끝 문자를 제외한 아무 문자(s 플래그 없는 JS `.`)
JS_DOT = "[^\\n\\r\\u2028\\u2029]"

_ARRAY_INDEX_RE = re.compile(r"(?:0|[1-9][0-9]*)\Z")
_SURROGATE_RE = re.compile("[\ud800-\udfff]")
_JSON_ESCAPE_RE = re.compile('[\\x00-\\x1f"\\\\\ud800-\udfff]')
_SHORT_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


# ---------------------------------------------------------------- 수·타입·동등성

def is_number(v: object) -> bool:
    """`typeof v === "number"`. bool은 수가 아니다."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def is_finite(v: object) -> bool:
    """`Number.isFinite`."""
    return is_number(v) and math.isfinite(v)


def is_integer(v: object) -> bool:
    """`Number.isInteger`: 정수이거나 정수 값인 유한 실수."""
    if not is_number(v):
        return False
    return isinstance(v, int) or (math.isfinite(v) and v.is_integer())


def is_safe_integer(v: object) -> bool:
    """`Number.isSafeInteger`."""
    return is_integer(v) and abs(v) <= MAX_SAFE_INTEGER


def num_to_str(x: int | float) -> str:
    """ECMAScript Number::toString(10진). `String(x)`·템플릿 안의 수와 같은 표기."""
    if isinstance(x, int):
        if abs(x) <= MAX_SAFE_INTEGER:
            return str(x)
        x = float(x)
    if math.isnan(x):
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    # repr은 JS와 같은 최단 왕복 자릿수를 낸다. 자릿수 d와 소수점 위치 n(값 = 0.d × 10^n)을 얻는다.
    mantissa, _, exponent = repr(abs(x)).partition("e")
    whole, _, fraction = mantissa.partition(".")
    raw = whole + fraction
    digits = raw.lstrip("0")
    n = len(whole) + (int(exponent) if exponent else 0) - (len(raw) - len(digits))
    digits = digits.rstrip("0")
    k = len(digits)
    if k <= n <= _PLAIN_EXPONENT_MAX:
        return sign + digits + "0" * (n - k)
    if 0 < n <= _PLAIN_EXPONENT_MAX:
        return sign + digits[:n] + "." + digits[n:]
    if _SMALL_EXPONENT_MIN < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    exp = ("+" if e >= 0 else "-") + str(abs(e))
    return sign + (digits if k == 1 else digits[0] + "." + digits[1:]) + "e" + exp


_JS_DECIMAL_RE = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_JS_RADIX_RE = {
    "x": (re.compile(r"[0-9A-Fa-f]+\Z"), 16),
    "o": (re.compile(r"[0-7]+\Z"), 8),
    "b": (re.compile(r"[01]+\Z"), 2),
}
_JS_INFINITY = {"Infinity": math.inf, "+Infinity": math.inf, "-Infinity": -math.inf}


def js_number(s: str) -> float:
    """`Number(s)`(문자열): JS 공백 trim 뒤 빈 문자열은 0, `0x`·`0o`·`0b` 진법, `Infinity`, 10진 실수, 그 밖은 NaN."""
    t = trim(s)
    if t == "":
        return 0.0
    if t in _JS_INFINITY:
        return _JS_INFINITY[t]
    if len(t) > 2 and t[0] == "0" and t[1].lower() in _JS_RADIX_RE:
        digits_re, base = _JS_RADIX_RE[t[1].lower()]
        return float(int(t[2:], base)) if digits_re.match(t, 2) else math.nan
    # Python float()은 `1_0`·`inf`·`nan`도 받으므로 JS 10진 문법을 먼저 확인한다
    return float(t) if _JS_DECIMAL_RE.match(t) else math.nan


def strict_equal(a: object, b: object) -> bool:
    """`a === b`: 원시값은 종류와 값으로(1과 1.0은 같다, bool과 수는 다르다), 객체는 동일성으로."""
    if is_number(a) and is_number(b):
        return a == b
    if isinstance(a, (str, bool)) or a is None:
        return type(a) is type(b) and a == b
    return a is b


def _same_value(a: object, b: object) -> bool:
    """Object.is: NaN은 자신과 같고 -0과 0은 다르다."""
    if is_number(a) and is_number(b):
        if a != a and b != b:
            return True
        if a == 0 and b == 0:
            return math.copysign(1, a) == math.copysign(1, b)
        return a == b
    return strict_equal(a, b)


def deep_strict_equal(a: object, b: object) -> bool:
    """node:util `isDeepStrictEqual`(JSON 꼴 값): 원시값은 Object.is, 배열은 원소 순서, 객체는 키 집합과 값."""
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        if set(a) != set(b):
            return False
        return all(deep_strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(deep_strict_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, (Mapping, list, tuple)) or isinstance(b, (Mapping, list, tuple)):
        return False
    return _same_value(a, b)


def _same_value_zero_key(v: object) -> tuple:
    if is_number(v):
        return ("nan",) if v != v else ("number", v)
    if isinstance(v, (str, bool)) or v is None:
        return (type(v).__name__, v)
    return ("object", id(v))


def has_duplicates(items: list) -> bool:
    """`new Set(items).size !== items.length`(SameValueZero: 원시값은 값, 객체는 동일성)."""
    return len({_same_value_zero_key(v) for v in items}) != len(items)


# ---------------------------------------------------------------- JSON

def js_items(obj: Mapping) -> list[tuple[str, object]]:
    """JS 객체 속성 순서: 배열 인덱스 꼴 키를 수 오름차순으로 먼저, 나머지는 삽입 순서."""
    index_keys = []
    other_keys = []
    for k in obj:
        if _ARRAY_INDEX_RE.match(k) and int(k) < _ARRAY_INDEX_LIMIT:
            index_keys.append(k)
        else:
            other_keys.append(k)
    index_keys.sort(key=int)
    return [(k, obj[k]) for k in index_keys + other_keys]


def _quote(s: str) -> str:
    def escape(m: re.Match) -> str:
        c = m.group(0)
        return _SHORT_ESCAPES.get(c) or f"\\u{ord(c):04x}"

    return '"' + _JSON_ESCAPE_RE.sub(escape, s) + '"'


def _stringify(value: object, indent: str, depth: int) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if is_number(value):
        return num_to_str(value) if math.isfinite(value) else "null"
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, (list, tuple)):
        parts = [_stringify(v, indent, depth + 1) for v in value]
        return _wrap("[", "]", parts, indent, depth)
    if isinstance(value, Mapping):
        sep = ": " if indent else ":"
        parts = [_quote(k) + sep + _stringify(v, indent, depth + 1) for k, v in js_items(value)]
        return _wrap("{", "}", parts, indent, depth)
    raise TypeError(f"JSON으로 직렬화할 수 없는 값: {type(value).__name__}")


def _wrap(open_: str, close: str, parts: list[str], indent: str, depth: int) -> str:
    if not parts:
        return open_ + close
    if not indent:
        return open_ + ",".join(parts) + close
    inner = "\n" + indent * (depth + 1)
    return open_ + inner + ("," + inner).join(parts) + "\n" + indent * depth + close


def stringify(value: object, indent: int | None = None) -> str:
    """`JSON.stringify(value, null, indent)`와 바이트가 같은 문자열."""
    return _stringify(value, " " * indent if indent else "", 0)


def _reject_constant(name: str) -> None:
    raise ValueError(f"JSON에 없는 값: {name}")


def _parse_int(text: str) -> int | float:
    # 17자리 이상은 언제나 안전 범위 밖이다(int의 자릿수 한도도 피한다)
    if len(text.lstrip("-").lstrip("0")) > len(str(MAX_SAFE_INTEGER)):
        return float(text)
    n = int(text)
    if n == 0 and text.startswith("-"):
        return -0.0
    return float(n) if abs(n) > MAX_SAFE_INTEGER else n


def parse_json(text: str) -> object:
    """`JSON.parse`: NaN·Infinity 거부, 정밀도를 넘는 정수는 JS처럼 실수, `-0`은 -0."""
    return json.loads(text, parse_constant=_reject_constant, parse_int=_parse_int)


# ---------------------------------------------------------------- 문자열

def utf16_len(s: str) -> int:
    """JS `.length`(UTF-16 코드 단위 수)."""
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def utf16_key(s: str) -> bytes:
    """JS 문자열 비교·`sort()` 순서(UTF-16 코드 단위)의 정렬 키."""
    return s.encode("utf-16-be", "surrogatepass")


def to_utf16_units(s: str) -> str:
    """확장 평면 글자를 서로게이트 두 글자로 나눈다(인덱스가 JS와 같아진다)."""
    if s.isascii() or max(s) < "\U00010000":
        return s
    out = []
    for c in s:
        cp = ord(c)
        if cp < 0x10000:
            out.append(c)
        else:
            cp -= 0x10000
            out.append(chr(0xD800 + (cp >> 10)) + chr(0xDC00 + (cp & 0x3FF)))
    return "".join(out)


def from_utf16_units(s: str) -> str:
    """짝이 맞는 서로게이트를 한 글자로 합친다. 짝 없는 서로게이트는 그대로 둔다."""
    if _SURROGATE_RE.search(s) is None:
        return s
    return s.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")


def trim(s: str) -> str:
    """JS `trim()`."""
    return s.strip(JS_WS)


def trim_start(s: str) -> str:
    """JS `trimStart()`."""
    return s.lstrip(JS_WS)


def trim_end(s: str) -> str:
    """JS `trimEnd()`."""
    return s.rstrip(JS_WS)


# ---------------------------------------------------------------- 바이트·경로

def utf8(s: str) -> bytes:
    """`Buffer.from(s)`: 짝 없는 서로게이트는 U+FFFD로 바꿔 UTF-8로."""
    return _SURROGATE_RE.sub("�", s).encode("utf-8")


def is_utf8(b: bytes) -> bool:
    """node:buffer `isUtf8(b)`: 엄격한 UTF-8(서로게이트·과잉 길이 거부)인가."""
    try:
        b.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def decode_utf8(b: bytes) -> str:
    """`buf.toString("utf8")`: 잘못된 바이트는 U+FFFD, BOM은 지우지 않는다."""
    return b.decode("utf-8", errors="replace")


def posix_basename(p: str) -> str:
    """`path.posix.basename(p)`: 끝 `/`를 떼고 마지막 조각."""
    start = 0
    end = -1
    matched_slash = True
    for i in range(len(p) - 1, -1, -1):
        if p[i] == "/":
            if not matched_slash:
                start = i + 1
                break
        elif end == -1:
            matched_slash = False
            end = i + 1
    return "" if end == -1 else p[start:end]


def posix_extname(p: str) -> str:
    """`path.posix.extname(p)`: 마지막 조각에서 첫 글자가 아닌 마지막 `.`부터."""
    start_dot = -1
    start_part = 0
    end = -1
    matched_slash = True
    pre_dot_state = 0
    for i in range(len(p) - 1, -1, -1):
        c = p[i]
        if c == "/":
            if not matched_slash:
                start_part = i + 1
                break
            continue
        if end == -1:
            matched_slash = False
            end = i + 1
        if c == ".":
            if start_dot == -1:
                start_dot = i
            elif pre_dot_state != 1:
                pre_dot_state = 1
        elif start_dot != -1:
            pre_dot_state = -1
    if (start_dot == -1 or end == -1 or pre_dot_state == 0
            or (pre_dot_state == 1 and start_dot == end - 1 and start_dot == start_part + 1)):
        return ""
    return p[start_dot:end]


def readdir(path: str) -> list[os.DirEntry]:
    """`fs.readdirSync(path, {withFileTypes: true})`: libuv처럼 이름 바이트 순서로 정렬한다."""
    with os.scandir(path) as it:
        return sorted(it, key=lambda e: os.fsencode(e.name))


# ---------------------------------------------------------------- 정규식

_WORD = "A-Za-z0-9_"
_MAX_CODE_POINT = 0x10FFFF


def _code_ranges(codes: Iterable[int]) -> list[tuple[int, int]]:
    """코드 포인트들 → 이어진 구간의 정렬된 목록."""
    out: list[tuple[int, int]] = []
    for c in sorted(set(codes)):
        if out and out[-1][1] + 1 == c:
            out[-1] = (out[-1][0], c)
        else:
            out.append((c, c))
    return out


def _complement_class(ranges: list[tuple[int, int]]) -> str:
    """구간들의 여집합(0~U+10FFFF)을 문자 클래스 원소 표기로. 클래스 안 `\\D`·`\\W`·`\\S`를 펼친다."""
    out = []
    start = 0
    for lo, hi in ranges:
        if start < lo:
            out.append(f"\\U{start:08x}-\\U{lo - 1:08x}")
        start = hi + 1
    if start <= _MAX_CODE_POINT:
        out.append(f"\\U{start:08x}-\\U{_MAX_CODE_POINT:08x}")
    return "".join(out)


_CLASS_ESCAPES = {
    "d": "0-9", "w": _WORD, "s": JS_WS_CLASS,
    "D": _complement_class(_code_ranges(range(0x30, 0x3A))),
    "W": _complement_class(_code_ranges(ord(c) for c in "0123456789_" + string.ascii_letters)),
    "S": _complement_class(_code_ranges(ord(c) for c in JS_WS)),
}
_ATOM_ESCAPES = {
    "d": "[0-9]", "D": "[^0-9]", "w": f"[{_WORD}]", "W": f"[^{_WORD}]",
    "s": f"[{JS_WS_CLASS}]", "S": f"[^{JS_WS_CLASS}]",
    "b": f"(?:(?<=[{_WORD}])(?![{_WORD}])|(?<![{_WORD}])(?=[{_WORD}]))",
    "B": f"(?:(?<=[{_WORD}])(?=[{_WORD}])|(?<![{_WORD}])(?![{_WORD}]))",
}
_CONTROL_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "v": "\v", "f": "\f"}
_QUANTIFIER_RE = re.compile(r"\{([0-9]+)(?:(,)([0-9]*))?\}")
# V8 RegExpTree::kInfinity. V8은 이보다 큰 반복 수를 이 값으로 줄인 뒤 순서를 비교한다(Python 상한 MAXREPEAT보다 작다).
_REPEAT_LIMIT = 2**31 - 1
_GROUP_NAME_RE = re.compile(r"<([^>]*)>")
_NAME_ESCAPE_RE = re.compile(r"\\u(?:\{([0-9A-Fa-f]+)\}|([0-9A-Fa-f]{4}))")
# JS 식별자 둘째 글자부터 Python 식별자 규칙 밖에서 더 허용되는 글자(`$`, ZWNJ, ZWJ). 첫 글자는 `$`만 더 허용된다.
_JS_ID_EXTRA_PART = frozenset("$\u200c\u200d")
_HEX = "0123456789abcdefABCDEF"
# 클래스 안에서 글자 그대로 쓰려면 `\`를 붙여야 하는 글자(Python 집합 연산 경고 포함)
_CLASS_SPECIAL = set("\\]^-[&~|")
# u 플래그에서 정체 이스케이프로 쓸 수 있는 글자(SyntaxCharacter와 `/`)
_UNICODE_IDENTITY = set("^$\\.*+?()[]{}|/")
_LOOKBEHIND_WIDTH_ERROR = "look-behind requires fixed-width pattern"

GroupKind = Literal["group", "ahead", "behind"]


def _repeat_count(digits: str) -> int:
    """반복 수 숫자열 → V8처럼 `_REPEAT_LIMIT`로 줄인 값(아주 긴 숫자열도 정수 변환 한도에 걸리지 않게)."""
    digits = digits.lstrip("0") or "0"
    return _REPEAT_LIMIT if len(digits) > len(str(_REPEAT_LIMIT)) else min(int(digits), _REPEAT_LIMIT)


def _js_group_name(raw: str) -> str | None:
    """`(?<…>`·`\\k<…>`의 이름 원문 → JS 이름(`\\u` 이스케이프와 서로게이트 짝을 푼 값). JS 식별자가 아니면 None."""
    def unescape(m: re.Match) -> str:
        code = int(m.group(1) or m.group(2), 16)
        return chr(code) if code <= _MAX_CODE_POINT else "\\"

    name = from_utf16_units(_NAME_ESCAPE_RE.sub(unescape, raw))
    if name == "" or "\\" in name or _SURROGATE_RE.search(name) is not None:
        return None
    if not (name[0] == "$" or name[0].isidentifier()):
        return None
    if not all(c in _JS_ID_EXTRA_PART or ("a" + c).isidentifier() for c in name[1:]):
        return None
    return name


def _internal_group_name(index: int, name: str) -> str:
    """JS 그룹 이름 → Python 그룹 이름. 번호를 붙여 같은 이름의 여러 그룹을 구별하고, `$` 같은 글자는 16진으로 담는다."""
    return f"g{index}_{name.encode('utf-8').hex()}"


def _js_name_of(internal: str) -> str:
    return bytes.fromhex(internal.split("_", 1)[1]).decode("utf-8")


class _Group:
    """여는 괄호 하나(패턴 전체는 바깥 가상 그룹)의 해석 상태.

    `capture_index`·`interval`은 V8 `RegExpParserState`의 disjunction_capture_index와
    non_participating_capture_group_interval이다. 같은 이름의 그룹을 허용할지 V8과 같은 규칙으로 정하는 데 쓴다.
    """

    __slots__ = ("index", "name", "kind", "capture_index", "interval")

    def __init__(self, index: int | None, name: str | None, kind: GroupKind, capture_index: int,
                 interval: tuple[int, int]) -> None:
        self.index = index
        self.name = name
        self.kind = kind
        self.capture_index = capture_index
        self.interval = interval

    def new_alternative(self, captures_started: int) -> None:
        """`|`: 앞 대안들에서 시작한 캡처 번호 구간을 이 대안과 함께 참여하지 않는 구간으로 둔다(V8 NewAlternative)."""
        if self.interval[1] != 0:
            self.interval = (self.interval[0], captures_started)
        else:
            self.interval = (self.capture_index, captures_started)


class _JsRegexTranslator:
    """JS 정규식(플래그 없음 또는 `u`) 원문 → 같은 의미의 Python `re` 패턴.

    비유니코드 모드는 원문과 대상 문자열을 UTF-16 코드 단위 문자열(`to_utf16_units`)로 다룬다(JS 비유니코드 모드의 단위).
    `u` 모드는 코드 포인트로 맞추므로 변환하지 않고, JS가 `u`에서 거부하는 문법(알려지지 않은 정체 이스케이프,
    짝 없는 `{`·`}`·`]`, 없는 그룹의 역참조, 8진 이스케이프, 앞보기 반복)을 오류로 거부한다. 뒤보기 반복은 두 모드 모두 오류다.
    명명 그룹은 `_internal_group_name`으로 바꿔 컴파일하므로 일치 결과는 `js_regex_groups`로 읽는다.
    같은 이름의 그룹은 Node(V8)가 받는 경우에만 받는다.
    """

    def __init__(self, source: str, unicode: bool = False) -> None:
        self.src = source
        self.unicode = unicode
        self.i = 0
        self.groups = 0
        self.names: set[str] = set()
        self.next_group = 0
        self.closed: set[int] = set()
        # 이름 → 닫힌 그룹의 (번호, Python 이름)
        self.named: dict[str, list[tuple[int, str]]] = {}
        self._count_groups()

    def error(self, message: str) -> re.error:
        return re.error(message, self.src, self.i)

    def _count_groups(self) -> None:
        s = self.src
        i = 0
        in_class = False
        while i < len(s):
            c = s[i]
            if c == "\\":
                i += 2
                continue
            if in_class:
                in_class = c != "]"
            elif c == "[":
                in_class = True
            elif c == "(":
                if not s.startswith("?", i + 1):
                    self.groups += 1
                elif s.startswith("?<", i + 1) and not s.startswith(("?<=", "?<!"), i + 1):
                    self.groups += 1
                    m = _GROUP_NAME_RE.match(s, i + 2)
                    name = None if m is None else _js_group_name(m.group(1))
                    if name is not None:
                        self.names.add(name)
            i += 1

    def translate(self) -> str:
        out = []
        s = self.src
        stack = [_Group(None, None, "group", 0, (0, 0))]
        quantifiable = False
        while self.i < len(s):
            c = s[self.i]
            if c == "\\":
                atom = self._atom_escape()
                out.append(atom)
                quantifiable = not atom.startswith("(?:(?<=") and not atom.startswith("(?:(?<!")
                continue
            if c == "[":
                out.append(self._char_class())
                quantifiable = True
                continue
            if c == "(":
                text, index, name, kind = self._group_open()
                out.append(text)
                stack.append(_Group(index, name, kind, self.next_group, stack[-1].interval))
                quantifiable = False
                continue
            if c == ")":
                if len(stack) == 1:
                    raise self.error("unmatched ')'")
                group = stack.pop()
                self._close_group(group)
                out.append(")")
                self.i += 1
                # 앞보기는 비유니코드 모드에서만 반복할 수 있고(Annex B), 뒤보기는 어느 모드에서도 반복할 수 없다
                quantifiable = group.kind == "group" or (group.kind == "ahead" and not self.unicode)
                continue
            if c == "|":
                stack[-1].new_alternative(self.next_group)
            if c in "*+?" or (c == "{" and _QUANTIFIER_RE.match(s, self.i)):
                if not quantifiable:
                    raise self.error("nothing to repeat")
                out.append(self._quantifier())
                quantifiable = False
                continue
            if self.unicode and c in "{}]":
                raise self.error(f"lone '{c}' is not allowed with the u flag")
            self.i += 1
            if c == ".":
                out.append(JS_DOT)
            elif c == "$":
                out.append("\\Z")
            elif c in "^|":
                out.append(c)
            else:
                out.append(re.escape(c))
            quantifiable = c not in "^$|"
        if len(stack) > 1:
            raise self.error("missing ')'")
        return "".join(out)

    def _close_group(self, group: _Group) -> None:
        if group.index is not None:
            self.closed.add(group.index)
        if group.name is None:
            return
        low, high = group.interval
        same = self.named.setdefault(group.name, [])
        # V8: 같은 이름의 앞선 그룹이 모두 이 그룹과 함께 참여하지 않는 구간에 있을 때만 허용
        if any(not low <= index <= high for index, _ in same):
            raise self.error(f"duplicate capture group name '{group.name}'")
        same.append((group.index, _internal_group_name(group.index, group.name)))

    def _quantifier(self) -> str:
        s = self.src
        if s[self.i] == "{":
            m = _QUANTIFIER_RE.match(s, self.i)
            low = _repeat_count(m.group(1))
            if m.group(2) is None:
                text = f"{{{low}}}"
            elif m.group(3) == "":
                text = f"{{{low},}}"
            else:
                high = _repeat_count(m.group(3))
                if high < low:
                    raise self.error("numbers out of order in {} quantifier")
                text = f"{{{low},{high}}}"
            self.i = m.end()
        else:
            text = s[self.i]
            self.i += 1
        if s.startswith("?", self.i):
            text += "?"
            self.i += 1
        return text

    def _group_open(self) -> tuple[str, int | None, str | None, GroupKind]:
        """(Python 표기, 캡처 번호, JS 그룹 이름, 종류)"""
        s = self.src
        self.i += 1
        if not s.startswith("?", self.i):
            self.next_group += 1
            return "(", self.next_group, None, "group"
        for prefix, kind in (("?:", "group"), ("?=", "ahead"), ("?!", "ahead"), ("?<=", "behind"), ("?<!", "behind")):
            if s.startswith(prefix, self.i):
                self.i += len(prefix)
                return "(" + prefix, None, None, kind
        m = _GROUP_NAME_RE.match(s, self.i + 1) if s.startswith("?<", self.i) else None
        name = None if m is None else _js_group_name(m.group(1))
        if name is None:
            raise self.error("invalid group")
        self.i = m.end()
        self.next_group += 1
        return f"(?P<{_internal_group_name(self.next_group, name)}>", self.next_group, name, "group"

    def _atom_escape(self) -> str:
        s = self.src
        if self.i + 1 >= len(s):
            raise self.error("\\ at end of pattern")
        c = s[self.i + 1]
        if c in _ATOM_ESCAPES:
            self.i += 2
            return _ATOM_ESCAPES[c]
        if c in "123456789":
            j = self.i + 1
            while j < len(s) and s[j].isascii() and s[j].isdigit():
                j += 1
            number = int(s[self.i + 1:j])
            if self.unicode and number > self.groups:
                raise self.error("invalid back reference")
            if number <= self.groups:
                self.i = j
                # JS는 아직 닫히지 않았거나 참여하지 않은 그룹의 역참조를 빈 문자열로 맞춘다
                return f"(?({number})\\{number}|)" if number in self.closed else "(?:)"
        if c == "k" and (self.names or self.unicode):
            m = _GROUP_NAME_RE.match(s, self.i + 2)
            name = None if m is None else _js_group_name(m.group(1))
            if name is None or name not in self.names:
                raise self.error("invalid named reference")
            self.i = m.end()
            # 같은 이름의 그룹 중 참여한 그룹의 값, 닫힌 그룹이 없거나 참여하지 않았으면 빈 문자열
            text = "(?:)"
            for _, internal in reversed(self.named.get(name, [])):
                text = f"(?({internal})(?P={internal})|{text})"
            return text
        return re.escape(self._char_escape(in_class=False))

    def _char_escape(self, in_class: bool) -> str:
        """`\\` 뒤 글자 하나를 뜻하는 문자로 바꾼다(정체 이스케이프 포함). self.i는 `\\` 위치."""
        s = self.src
        c = s[self.i + 1]
        self.i += 2
        if c in _CONTROL_ESCAPES:
            return _CONTROL_ESCAPES[c]
        if c == "b" and in_class:
            return "\b"
        if c == "c":
            letter = s[self.i] if self.i < len(s) else ""
            # 비유니코드 모드의 클래스 안에서는 숫자와 `_`도 제어 글자로 읽는다(Annex B ClassControlLetter)
            if letter != "" and letter.isascii() and (letter.isalpha() or (in_class and not self.unicode and letter in "0123456789_")):
                self.i += 1
                return chr(ord(letter) % 32)
            if self.unicode:
                raise self.error("invalid control escape")
            self.i -= 1
            return "\\"
        if c == "x" and self._hex_at(self.i, 2):
            self.i += 2
            return chr(int(s[self.i - 2:self.i], 16))
        if c == "u" and self.unicode:
            return self._unicode_escape()
        if c == "u" and self._hex_at(self.i, 4):
            self.i += 4
            return chr(int(s[self.i - 4:self.i], 16))
        if self.unicode:
            return self._unicode_identity(c, in_class)
        if c in "01234567":
            j = self.i - 1
            limit = j + (3 if c in "0123" else 2)
            while self.i < len(s) and self.i < limit and s[self.i] in "01234567":
                self.i += 1
            return chr(int(s[j:self.i], 8))
        return c

    def _unicode_escape(self) -> str:
        """`u` 모드의 `\\u`: `\\u{hex}` 또는 `\\uXXXX`(서로게이트 짝 `\\uXXXX\\uXXXX`은 한 글자). self.i는 `u` 다음."""
        s = self.src
        if s.startswith("{", self.i):
            end = s.find("}", self.i + 1)
            digits = s[self.i + 1:end] if end > self.i + 1 else ""
            if digits == "" or not all(ch in _HEX for ch in digits) or int(digits, 16) > _MAX_CODE_POINT:
                raise self.error("invalid unicode escape")
            self.i = end + 1
            return chr(int(digits, 16))
        if not self._hex_at(self.i, 4):
            raise self.error("invalid unicode escape")
        lead = int(s[self.i:self.i + 4], 16)
        self.i += 4
        if 0xD800 <= lead <= 0xDBFF and s.startswith("\\u", self.i) and self._hex_at(self.i + 2, 4):
            trail = int(s[self.i + 2:self.i + 6], 16)
            if 0xDC00 <= trail <= 0xDFFF:
                self.i += 6
                return chr(0x10000 + ((lead - 0xD800) << 10) + (trail - 0xDC00))
        return chr(lead)

    def _unicode_identity(self, c: str, in_class: bool) -> str:
        """`u` 모드의 나머지 이스케이프: `\\0`(뒤에 숫자 없음), SyntaxCharacter·`/`, 클래스 안 `\\-`만 허용."""
        if c == "0" and not (self.i < len(self.src) and self.src[self.i] in "0123456789"):
            return "\x00"
        if c in _UNICODE_IDENTITY or (in_class and c == "-"):
            return c
        raise self.error(f"invalid escape \\{c} with the u flag")

    def _hex_at(self, i: int, width: int) -> bool:
        part = self.src[i:i + width]
        return len(part) == width and all(ch in _HEX for ch in part)

    def _class_atom(self) -> tuple[str, str | None]:
        """클래스 원소 하나: (Python 표기, 범위 끝점이 될 수 있는 문자 또는 None)."""
        s = self.src
        if s[self.i] != "\\":
            c = s[self.i]
            self.i += 1
            return ("\\" + c if c in _CLASS_SPECIAL else c), c
        if self.i + 1 >= len(s):
            raise self.error("\\ at end of pattern")
        e = s[self.i + 1]
        if e in _CLASS_ESCAPES:
            self.i += 2
            return _CLASS_ESCAPES[e], None
        if self.unicode and e in "123456789B":
            raise self.error(f"invalid escape \\{e} in a character class with the u flag")
        c = self._char_escape(in_class=True)
        return ("\\" + c if c in _CLASS_SPECIAL else c), c

    def _char_class(self) -> str:
        s = self.src
        self.i += 1
        negate = s.startswith("^", self.i)
        if negate:
            self.i += 1
        parts = []
        while True:
            if self.i >= len(s):
                raise self.error("unterminated character set")
            if s[self.i] == "]":
                self.i += 1
                break
            text, char = self._class_atom()
            if char is None and self.unicode and s.startswith("-", self.i) and not s.startswith("-]", self.i):
                raise self.error("invalid character class range with the u flag")
            if char is not None and s.startswith("-", self.i) and not s.startswith("-]", self.i) \
                    and self.i + 1 < len(s):
                self.i += 1
                end_text, end_char = self._class_atom()
                if end_char is None:
                    if self.unicode:
                        raise self.error("invalid character class range with the u flag")
                    parts.extend([text, "\\-", end_text])
                    continue
                if ord(end_char) < ord(char):
                    raise self.error("range out of order in character class")
                parts.append(f"{text}-{end_text}")
                continue
            parts.append(text)
        if not parts:
            return "(?s:.)" if negate else "(?!)"
        return "[" + ("^" if negate else "") + "".join(parts) + "]"


def _compile(translated: str, source: str) -> re.Pattern:
    try:
        return re.compile(translated)
    except re.error as err:
        if err.msg == _LOOKBEHIND_WIDTH_ERROR:
            # Python `re`로 옮길 수 없는 JS 문법. TS는 받는다(PY 제한, references/init.md ⑤).
            raise re.error(f"가변 폭 뒤보기는 PY(Python re)에서 쓸 수 없다(TS와 다른 PY 제한) — {err.msg}", source) from err
        raise


def compile_js_regex(source: str, unicode: bool = False) -> re.Pattern:
    """`new RegExp(source)`(비유니코드 모드, 플래그 없음)와 같은 의미로 컴파일한다. 문법 오류는 `re.error`.

    결과는 UTF-16 코드 단위 문자열에 맞춘다. 문자열에 쓸 때는 `js_regex_groups`를 거친다.
    `unicode=True`이면 `new RegExp(source, "u")`: 코드 포인트로 맞추므로 결과를 문자열에 바로 쓴다(`pattern.search(text)`).
    JS가 받지만 Python `re`로 옮길 수 없는 문법(가변 폭 뒤보기 등)은 `re.error`다.
    """
    if unicode:
        return _compile(_JsRegexTranslator(source, unicode=True).translate(), source)
    return _compile(_JsRegexTranslator(to_utf16_units(source)).translate(), source)


def js_regex_groups(pattern: re.Pattern, text: str) -> dict[str, str | None] | None:
    """`pattern.exec(text)`의 명명 그룹(`m.groups ?? {}`). 불일치는 None, 참여하지 않은 그룹은 None.

    같은 이름의 그룹이 여럿이면 참여한 그룹 중 가장 늦게 시작한 것(같으면 번호가 큰 것)의 값이다.
    JS는 반복마다 안쪽 캡처를 비우므로 마지막 반복에서 참여한 그룹이 남는다.
    """
    m = pattern.search(to_utf16_units(text))
    if m is None:
        return None
    groups: dict[str, str | None] = {}
    starts: dict[str, int] = {}
    for internal, index in sorted(pattern.groupindex.items(), key=lambda item: item[1]):
        name = _js_name_of(internal)
        groups.setdefault(name, None)
        start = m.start(index)
        if start >= 0 and start >= starts.get(name, 0):
            groups[name] = from_utf16_units(m.group(index))
            starts[name] = start
    return groups


# ---------------------------------------------------------------- 시각·인자

def iso_now() -> str:
    """`new Date().toISOString()`: UTC, 밀리초 3자리, 끝 `Z`."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class ArgOption(TypedDict, total=False):
    """`parseArgs`의 옵션 선언 하나"""
    type: Literal["string", "boolean"]
    multiple: bool
    default: object


def _store_option(values: dict[str, object], name: str, spec: ArgOption, value: str | None) -> None:
    stored = True if value is None else value
    if spec.get("multiple", False):
        values.setdefault(name, [])
        values[name].append(stored)
    else:
        values[name] = stored


def parse_args(argv: Sequence[str], options: Mapping[str, ArgOption]) -> tuple[dict[str, object], list[str]]:
    """node:util `parseArgs({args, options, strict: true, allowPositionals: true})`(짧은 옵션 선언 없음).

    `--name value`·`--name=value`, multiple 옵션 누적, `--` 뒤는 모두 위치 인자. 모르는 옵션·접두 약어·
    boolean에 값·string에 값 없음·`-`로 시작하는 분리 값(ambiguous)은 오류다. values에는 받은 옵션과 default만 담는다.
    """
    values: dict[str, object] = {}
    positionals: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        i += 1
        if arg == "--":
            positionals.extend(argv[i:])
            break
        if arg.startswith("--"):
            eq = arg.find("=", 3)
            inline = eq != -1
            name = arg[2:eq] if inline else arg[2:]
            value = arg[eq + 1:] if inline else None
            spec = options.get(name)
            if spec is None:
                raise WikiDeskError(f"Unknown option '--{name}'")
            if not inline and spec.get("type") == "string" and i < len(argv):
                value = argv[i]
                i += 1
            if spec.get("type") == "string" and value is None:
                raise WikiDeskError(f"Option '--{name} <value>' argument missing")
            if spec.get("type") == "boolean" and value is not None:
                raise WikiDeskError(f"Option '--{name}' does not take an argument")
            if not inline and value is not None and len(value) > 1 and value[0] == "-":
                raise WikiDeskError(f"Option '--{name}' argument is ambiguous")
            _store_option(values, name, spec, value)
        elif arg.startswith("-") and len(arg) > 1:
            # 짧은 옵션은 선언하지 않았다: `-a`·`-abc`는 첫 글자 옵션을 모른다는 오류
            raise WikiDeskError(f"Unknown option '-{arg[1]}'")
        else:
            positionals.append(arg)
    for name, spec in options.items():
        if name not in values and "default" in spec:
            values[name] = spec["default"]
    return values, positionals
