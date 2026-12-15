"""frontmatter 분리 + YAML 서브셋 파서/에미터. 런타임 의존성 없음.

파서는 결과형(_YamlError 값)으로 실패를 전파한다 — 내부에 try/except 없음.
TS `src/frontmatter.ts`의 이식. 파서는 TS와 같은 인덱스를 보도록 UTF-16 코드 단위 문자열
(`jscompat.to_utf16_units`)로 돌고, 결과 문자열은 다시 합친다(`from_utf16_units`).
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TypedDict, Union

from jscompat import (JS_DOT, from_utf16_units, is_number, js_items, num_to_str,
                      stringify, to_utf16_units, trim)
from types_ import Frontmatter, WikiDeskError


class YamlData(TypedDict):
    data: dict[str, object]


class YamlFailure(TypedDict):
    error: str


YamlResult = Union[YamlData, YamlFailure]

DELIMITER = "---"
BOM = "\ufeff"
# 에미터 들여쓰기 폭(YAML 관례 2칸)
EMIT_INDENT = 2
# 이스케이프 \xXX·\uXXXX·\UXXXXXXXX 의 16진 자릿수
HEX_DIGITS_X = 2
HEX_DIGITS_U = 4
HEX_DIGITS_UU = 8
HEX_RADIX = 16
# 이스케이프 접두 길이(`\` + 문자)
ESCAPE_PREFIX_LEN = 2


class _YamlError:
    def __init__(self, line: int, message: str) -> None:
        self.message = f"{line}행: {message}"


@dataclass
class _Line:
    no: int
    indent: int
    text: str
    raw: str


@dataclass
class _State:
    lines: list[_Line]
    pos: int


# ---------------------------------------------------------------- frontmatter

def _is_delimiter(line: str) -> bool:
    return line.rstrip(" \t\r") == DELIMITER


UNCLOSED_ERROR = "frontmatter 닫힘 구분선(---) 없음"


class LocatedNone(TypedDict):
    kind: str  # "none" | "unclosed"
    bodyStartLine: int


class LocatedFound(TypedDict):
    kind: str  # "found"
    raw: str
    bodyStartLine: int


# frontmatter 블록 위치. 예외를 내지 않는다 — 닫힘 없음은 kind="unclosed".
Located = Union[LocatedNone, LocatedFound]


def locate(text: str) -> Located:
    lines = text[len(BOM) if text.startswith(BOM) else 0:].split("\n")
    if not _is_delimiter(lines[0]):
        return {"kind": "none", "bodyStartLine": 1}
    close = next((i for i, line in enumerate(lines) if i > 0 and _is_delimiter(line)), -1)
    if close == -1:
        return {"kind": "unclosed", "bodyStartLine": 1}
    # raw는 여는 줄 다음부터 닫는 줄 직전까지(각 줄의 개행 포함)
    raw = "".join(line + "\n" for line in lines[1:close])
    return {"kind": "found", "raw": raw, "bodyStartLine": close + 2}


def split_frontmatter(text: str) -> Frontmatter:
    """첫 줄 `---` ~ 다음 `---` 줄. 예외를 내지 않는다 — 판정 불가는 kind="error"."""
    loc = locate(text)
    if loc["kind"] == "none":
        return {"kind": "none", "bodyStartLine": loc["bodyStartLine"]}
    if loc["kind"] == "unclosed":
        return {"kind": "error", "raw": None, "error": UNCLOSED_ERROR, "bodyStartLine": loc["bodyStartLine"]}
    parsed = try_parse_yaml(loc["raw"])
    if "error" in parsed:
        return {"kind": "error", "raw": loc["raw"], "error": parsed["error"], "bodyStartLine": loc["bodyStartLine"]}
    return {"kind": "ok", "raw": loc["raw"], "data": parsed["data"], "bodyStartLine": loc["bodyStartLine"]}


def body_text(text: str, fm: Frontmatter) -> str:
    """본문(바이트 그대로): bodyStartLine 줄부터 끝까지."""
    offset = 0
    for _ in range(1, fm["bodyStartLine"]):
        nl = text.find("\n", offset)
        if nl == -1:
            return ""
        offset = nl + 1
    return text[offset:]


# ---------------------------------------------------------------- 파서

def _join_units(value: object) -> object:
    """파서 결과(코드 단위 문자열)를 보통 문자열로 되돌린다."""
    if isinstance(value, str):
        return from_utf16_units(value)
    if isinstance(value, list):
        return [_join_units(v) for v in value]
    if isinstance(value, dict):
        return {from_utf16_units(k): _join_units(v) for k, v in value.items()}
    return value


def try_parse_yaml(raw: str) -> YamlResult:
    result = _parse_document(to_utf16_units(raw))
    if isinstance(result, _YamlError):
        return {"error": from_utf16_units(result.message)}
    return {"data": _join_units(result)}


def parse_yaml(raw: str) -> dict[str, object]:
    result = try_parse_yaml(raw)
    if "error" in result:
        raise WikiDeskError(f"YAML 파싱 실패: {result['error']}")
    return result["data"]


def _make_line(no: int, raw: str) -> _Line:
    indent = len(raw) - len(raw.lstrip(" "))
    return _Line(no=no, indent=indent, text=raw[indent:], raw=raw)


def _is_blank(line: _Line) -> bool:
    return trim(line.text) == ""


def _is_insignificant(line: _Line) -> bool:
    return _is_blank(line) or line.text.startswith("#")


def _is_seq_line(text: str) -> bool:
    return text == "-" or text.startswith(("- ", "-\t"))


def _skip_insignificant(st: _State) -> None:
    while st.pos < len(st.lines) and _is_insignificant(st.lines[st.pos]):
        st.pos += 1


def _at(s: str, i: int) -> str | None:
    """JS `s[i]`: 범위 밖은 None(undefined)."""
    return s[i] if 0 <= i < len(s) else None


def _parse_document(raw: str) -> dict[str, object] | _YamlError:
    # 마지막 줄바꿈 뒤의 빈 조각은 줄이 아니다(블록 스칼라 keep 계산 왜곡 방지)
    content = raw[:-1] if raw.endswith("\n") else raw
    st = _State(lines=[_make_line(i + 1, line[:-1] if line.endswith("\r") else line)
                       for i, line in enumerate(content.split("\n"))], pos=0)
    _skip_insignificant(st)
    if st.pos >= len(st.lines):
        return {}
    first = st.lines[st.pos]
    if first.text.startswith("%"):
        return _YamlError(first.no, "디렉티브(%) 미지원")
    if first.indent != 0:
        return _YamlError(first.no, "최상위 들여쓰기는 0이어야 함")
    if _split_key(first) is None:
        return _YamlError(first.no, "최상위는 매핑(키: 값)이어야 함")
    node = _parse_map(st, 0)
    if isinstance(node, _YamlError):
        return node
    _skip_insignificant(st)
    if st.pos < len(st.lines):
        return _YamlError(st.lines[st.pos].no, "해석할 수 없는 줄")
    return node


def _check_tab(line: _Line) -> _YamlError | None:
    return _YamlError(line.no, "들여쓰기에 탭 사용 불가") if line.text.startswith("\t") else None


def _parse_block_node(st: _State, min_indent: int, parent_indent: int) -> object:
    """블록 노드(매핑·시퀀스·스칼라). min_indent 미만이면 None(빈 값)."""
    _skip_insignificant(st)
    if st.pos >= len(st.lines):
        return None
    line = st.lines[st.pos]
    if line.indent < min_indent:
        return None
    tab = _check_tab(line)
    if tab is not None:
        return tab
    if _is_seq_line(line.text):
        return _parse_seq(st, line.indent)
    kv = _split_key(line)
    if isinstance(kv, _YamlError):
        return kv
    if kv is not None:
        return _parse_map(st, line.indent)
    st.pos += 1
    return _parse_inline(st, line.text, parent_indent, line.no)


def _parse_seq(st: _State, indent: int) -> list | _YamlError:
    items: list = []
    while True:
        _skip_insignificant(st)
        if st.pos >= len(st.lines):
            break
        line = st.lines[st.pos]
        if line.indent > indent:
            return _YamlError(line.no, "시퀀스 들여쓰기 불일치")
        if line.indent < indent or not _is_seq_line(line.text):
            break
        rest = line.text[1:]
        gap = len(rest) - len(rest.lstrip(" \t"))
        content = rest[gap:]
        if content == "" or content.startswith("#"):
            st.pos += 1
            item = _parse_block_node(st, indent + 1, indent)
        else:
            # `- 내용` 을 `  내용` 가상 줄로 바꿔 블록 노드로 해석(콤팩트 표기)
            virtual_indent = indent + 1 + gap
            st.lines[st.pos] = _Line(no=line.no, indent=virtual_indent, text=content,
                                     raw=" " * virtual_indent + content)
            item = _parse_block_node(st, virtual_indent, indent)
        if isinstance(item, _YamlError):
            return item
        items.append(item)
    return items


def _parse_map(st: _State, indent: int) -> dict[str, object] | _YamlError:
    obj: dict[str, object] = {}
    while True:
        _skip_insignificant(st)
        if st.pos >= len(st.lines):
            break
        line = st.lines[st.pos]
        if line.indent < indent:
            break
        if line.indent > indent:
            return _YamlError(line.no, "예상치 못한 들여쓰기")
        tab = _check_tab(line)
        if tab is not None:
            return tab
        if _is_seq_line(line.text):
            return _YamlError(line.no, "매핑 안에 시퀀스 항목")
        if line.text in ("---", "..."):
            return _YamlError(line.no, "멀티문서 미지원")
        kv = _split_key(line)
        if isinstance(kv, _YamlError):
            return kv
        if kv is None:
            return _YamlError(line.no, "'키: 값' 형식이 아님")
        key, rest = kv
        if key in obj:
            return _YamlError(line.no, f"중복 키: {key}")
        st.pos += 1
        value = _parse_map_value(st, indent, rest, line.no)
        if isinstance(value, _YamlError):
            return value
        obj[key] = value
    return obj


def _parse_map_value(st: _State, indent: int, rest: str, line_no: int) -> object:
    if rest == "" or rest.startswith("#"):
        _skip_insignificant(st)
        nxt = st.lines[st.pos] if st.pos < len(st.lines) else None
        if nxt is not None and nxt.indent == indent and _is_seq_line(nxt.text):
            return _parse_seq(st, indent)
        return _parse_block_node(st, indent + 1, indent)
    return _parse_inline(st, rest, indent, line_no)


_KEY_AFTER_QUOTE = re.compile(r"[ \t]*:(?:[ \t]|\Z)")
_NOT_KEY_START = "[]{}#&*!|>%@`,?"


def _split_key(line: _Line) -> tuple[str, str] | None | _YamlError:
    """`키: 나머지` 분해. 키 줄이 아니면 None."""
    text = line.text
    first = _at(text, 0)
    if first in ('"', "'"):
        q = _read_quoted(text, 0, line.no)
        if isinstance(q, _YamlError):
            return q
        value, end = q
        after = text[end:]
        m = _KEY_AFTER_QUOTE.match(after)
        if m is None:
            return None
        return value, trim(after[m.end():])
    if first is not None and first in _NOT_KEY_START:
        return None
    for i, c in enumerate(text):
        if c == "#" and i > 0 and text[i - 1] in " \t":
            return None
        if c == ":" and (i + 1 == len(text) or text[i + 1] in " \t"):
            key = text[:i].rstrip(" \t")
            if key == "":
                return _YamlError(line.no, "빈 키")
            return key, trim(text[i + 1:])
    return None


_COMMENT_RE = re.compile(r"(?:^|[ \t])#")
_MAPPING_INDICATOR_RE = re.compile(r":(?:[ \t]|\Z)")


def _strip_comment(text: str) -> tuple[str, bool]:
    """줄 안(따옴표 밖) 주석 제거. 주석은 공백 뒤 `#`. (값, 주석 있었음)"""
    m = _COMMENT_RE.search(text)
    if m is None:
        return trim(text), False
    return trim(text[:m.start()]), True


def _has_mapping_indicator(plain: str) -> bool:
    return _MAPPING_INDICATOR_RE.search(plain) is not None


def _parse_inline(st: _State, text: str, parent_indent: int, line_no: int) -> object:
    """한 줄에서 시작하는 인라인 값: 블록 스칼라·흐름·따옴표·plain(다중 줄 접힘)."""
    c = _at(text, 0)
    if c in ("&", "*", "!"):
        return _YamlError(line_no, "앵커·별칭·태그 미지원")
    if c in ("%", "@", "`"):
        return _YamlError(line_no, f"예약 문자 '{c}'로 시작하는 값")
    if c == "?" and (len(text) == 1 or text[1] in " \t"):
        return _YamlError(line_no, "복합 키(?) 미지원")
    if c in ("|", ">"):
        return _parse_block_scalar(st, text, parent_indent, line_no)
    if c in ("[", "{"):
        return _parse_flow_text(st, text, parent_indent, line_no)
    if c in ('"', "'"):
        q = _read_quoted(text, 0, line_no)
        if isinstance(q, _YamlError):
            return q
        value, end = q
        tail = trim(text[end:])
        if tail != "" and not tail.startswith("#"):
            return _YamlError(line_no, "따옴표 스칼라 뒤 잔여 내용")
        return value
    return _parse_plain(st, text, parent_indent, line_no)


def _parse_plain(st: _State, text: str, parent_indent: int, line_no: int) -> object:
    value, closed = _strip_comment(text)
    if _has_mapping_indicator(value):
        return _YamlError(line_no, "plain 값 안의 ': '는 따옴표 필요")
    multiline = False
    while not closed:
        # 빈 줄을 건너뛴 다음 줄이 더 깊이 들여쓰였으면 연속 줄
        j = st.pos
        blanks = 0
        while j < len(st.lines) and _is_blank(st.lines[j]):
            blanks += 1
            j += 1
        nxt = st.lines[j] if j < len(st.lines) else None
        if nxt is None or nxt.indent <= parent_indent or nxt.text.startswith("#"):
            break
        part, closed = _strip_comment(nxt.text)
        if _has_mapping_indicator(part):
            return _YamlError(nxt.no, "plain 연속 줄 안의 ': '")
        value += "\n" * blanks + part if blanks > 0 else " " + part
        multiline = True
        st.pos = j + 1
    return value if multiline else resolve_plain(value)


_NULLS = frozenset(["", "~", "null", "Null", "NULL"])
_TRUES = frozenset(["true", "True", "TRUE"])
_FALSES = frozenset(["false", "False", "FALSE"])
_INT_RE = re.compile(r"[-+]?[0-9]+\Z")
_FLOAT_RE = re.compile(r"[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?\Z")
_MAX_SAFE_INTEGER = 2**53 - 1
_SAFE_INTEGER_DIGITS = len(str(_MAX_SAFE_INTEGER))


def resolve_plain(s: str) -> object:
    """plain 스칼라 해석(YAML 1.2 core 서브셋). 날짜·yes/no 등은 문자열 유지."""
    if s in _NULLS:
        return None
    if s in _TRUES:
        return True
    if s in _FALSES:
        return False
    if _INT_RE.match(s):
        # 정밀도를 잃는 큰 정수는 원문 문자열로 둔다(17자리 이상은 언제나 안전 범위 밖)
        if len(s.lstrip("+-").lstrip("0")) > _SAFE_INTEGER_DIGITS:
            return s
        n = int(s)
        if abs(n) > _MAX_SAFE_INTEGER:
            return s
        # JS Number("-0")은 -0이다
        return -0.0 if n == 0 and s.startswith("-") else n
    if _FLOAT_RE.match(s):
        f = float(s)
        # 넘치는 실수(1e999 → Infinity)는 출력할 수 없으므로 원문 문자열로 둔다
        return f if math.isfinite(f) else s
    return s


_ESCAPES = {
    "0": "\0", "a": "\x07", "b": "\b", "t": "\t", "\t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r",
    "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0", "L": "\u2028", "P": "\u2029",
}
_HEX_ESCAPES = {"x": HEX_DIGITS_X, "u": HEX_DIGITS_U, "U": HEX_DIGITS_UU}
_HEX_CHARS = frozenset("0123456789abcdefABCDEF")
_TRAILING_BLANKS = re.compile(r"[ \t]+\Z")


def _read_quoted(text: str, start: int, line_no: int) -> tuple[str, int] | _YamlError:
    """text[start]의 따옴표부터 닫는 따옴표까지 (값, 끝 다음 위치). 흐름 안의 줄바꿈은 공백으로 접는다."""
    quote = text[start]
    out = ""
    i = start + 1
    while i < len(text):
        c = text[i]
        if c == quote:
            if quote == "'" and _at(text, i + 1) == "'":
                out += "'"
                i += 2
                continue
            return out, i + 1
        if c == "\n":
            out = _TRAILING_BLANKS.sub("", out) + " "
            i += 1
            while i < len(text) and text[i] in " \t":
                i += 1
            continue
        if c == "\\" and quote == '"':
            # JS에서 범위 밖 글자는 undefined이고 메시지에도 그렇게 찍힌다
            e = _at(text, i + 1)
            e_shown = "undefined" if e is None else e
            width = _HEX_ESCAPES.get(e) if e is not None else None
            if width is not None:
                hex_text = text[i + ESCAPE_PREFIX_LEN:i + ESCAPE_PREFIX_LEN + width]
                if len(hex_text) != width or not all(h in _HEX_CHARS for h in hex_text):
                    return _YamlError(line_no, f"잘못된 이스케이프 \\{e_shown}{hex_text}")
                out += to_utf16_units(chr(int(hex_text, HEX_RADIX)))
                i += ESCAPE_PREFIX_LEN + width
                continue
            mapped = _ESCAPES.get(e) if e is not None else None
            if mapped is None:
                return _YamlError(line_no, f"알 수 없는 이스케이프 \\{e_shown}")
            out += mapped
            i += ESCAPE_PREFIX_LEN
            continue
        out += c
        i += 1
    return _YamlError(line_no, "닫히지 않은 따옴표(여러 줄 따옴표 스칼라 미지원)")


_BLOCK_HEADER_RE = re.compile(rf"^([|>])([-+]?)([1-9]?)([-+]?)([ \t]+#{JS_DOT}*)?[ \t]*\Z")


def _parse_block_scalar(st: _State, header: str, parent_indent: int, line_no: int) -> str | _YamlError:
    m = _BLOCK_HEADER_RE.search(header)
    if m is None or (m.group(2) != "" and m.group(4) != ""):
        return _YamlError(line_no, f"블록 스칼라 헤더 오류: {header}")
    folded = m.group(1) == ">"
    chomp = m.group(2) or m.group(4)
    content_indent = -1 if m.group(3) == "" else parent_indent + int(m.group(3))
    lines: list[str] = []
    while st.pos < len(st.lines):
        line = st.lines[st.pos]
        if _is_blank(line):
            lines.append(line.raw[content_indent:] if content_indent >= 0 and len(line.raw) > content_indent else "")
            st.pos += 1
            continue
        if content_indent < 0:
            if line.indent <= parent_indent:
                break
            content_indent = line.indent
        if line.indent < content_indent:
            break
        lines.append(line.raw[content_indent:])
        st.pos += 1
    trailing = 0
    while lines and trim(lines[-1]) == "":
        lines.pop()
        trailing += 1
    core = _fold_lines(lines) if folded else "\n".join(lines)
    if chomp == "-":
        return core
    if chomp == "+":
        return "\n" * trailing if not lines else core + "\n" + "\n" * trailing
    return "" if not lines else core + "\n"


def _fold_break(prev: str | None, line: str, blanks: int) -> str:
    """접힘에서 앞 줄(prev)과 이번 줄 사이에 들어갈 구분자."""
    if prev is None:
        return "\n" * blanks
    # 더 들여쓴 줄 주변 개행은 보존
    if prev.startswith((" ", "\t")) or line.startswith((" ", "\t")):
        return "\n" * (blanks + 1)
    if blanks == 0:
        return " "
    return "\n" * blanks


def _fold_lines(lines: list[str]) -> str:
    """`>` 접힘: 일반 줄 사이 단일 개행은 공백, 빈 줄은 개행, 더 들여쓴 줄 주변 개행은 보존."""
    out = ""
    blanks = 0
    prev: str | None = None
    for line in lines:
        if line == "":
            blanks += 1
            continue
        out += _fold_break(prev, line, blanks) + line
        prev = line
        blanks = 0
    return out


# ---------------------------------------------------------------- 흐름 컬렉션

def _bracket_depth(text: str) -> int:
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote is not None:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = None
            i += 1
            continue
        if c == "#" and (i == 0 or text[i - 1] in " \t\n"):
            nl = text.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            continue
        if c in ('"', "'"):
            quote = c
        elif c in ("[", "{"):
            depth += 1
        elif c in ("]", "}"):
            depth -= 1
        i += 1
    return depth


def _parse_flow_text(st: _State, text: str, parent_indent: int, line_no: int) -> object:
    joined = text
    while _bracket_depth(joined) > 0:
        nxt = st.lines[st.pos] if st.pos < len(st.lines) else None
        if nxt is None or (not _is_blank(nxt) and nxt.indent <= parent_indent):
            return _YamlError(line_no, "닫히지 않은 흐름 컬렉션")
        joined += "\n" + nxt.text
        st.pos += 1
    fp = _Flow(s=joined, i=0, line_no=line_no)
    value = _flow_value(fp)
    if isinstance(value, _YamlError):
        return value
    _flow_skip(fp)
    if fp.i < len(fp.s):
        return _YamlError(line_no, "흐름 컬렉션 뒤 잔여 내용")
    return value


@dataclass
class _Flow:
    s: str
    i: int
    line_no: int


def _flow_skip(fp: _Flow) -> None:
    while fp.i < len(fp.s):
        c = fp.s[fp.i]
        if c in (" ", "\t", "\n"):
            fp.i += 1
        elif c == "#" and (fp.i == 0 or fp.s[fp.i - 1] in " \t\n"):
            nl = fp.s.find("\n", fp.i)
            fp.i = len(fp.s) if nl == -1 else nl
        else:
            break


def _flow_value(fp: _Flow) -> object:
    _flow_skip(fp)
    c = _at(fp.s, fp.i)
    if c == "[":
        return _flow_seq(fp)
    if c == "{":
        return _flow_map(fp)
    if c in ('"', "'"):
        q = _read_quoted(fp.s, fp.i, fp.line_no)
        if isinstance(q, _YamlError):
            return q
        value, fp.i = q
        return value
    if c in ("&", "*", "!"):
        return _YamlError(fp.line_no, "앵커·별칭·태그 미지원")
    plain = _flow_plain(fp)
    return plain if isinstance(plain, _YamlError) else resolve_plain(plain)


def _flow_plain(fp: _Flow) -> str | _YamlError:
    """흐름 plain: `,[]{}`, `: `/`:` + 구분자, 주석 전까지. 줄바꿈은 공백으로 접는다."""
    start = fp.i
    while fp.i < len(fp.s):
        c = fp.s[fp.i]
        n = _at(fp.s, fp.i + 1)
        if c in ",[]{}":
            break
        if c == ":" and (n is None or n in " \t\n,[]{}"):
            break
        if c == "#" and fp.i > 0 and fp.s[fp.i - 1] in " \t\n":
            break
        fp.i += 1
    text = " ".join(p for p in (trim(part) for part in fp.s[start:fp.i].split("\n")) if p != "")
    if text == "" and _at(fp.s, fp.i) != ":":
        return _YamlError(fp.line_no, "흐름 컬렉션의 빈 항목")
    return text


def _flow_seq(fp: _Flow) -> list | _YamlError:
    fp.i += 1
    items: list = []
    while True:
        _flow_skip(fp)
        if _at(fp.s, fp.i) == "]":
            fp.i += 1
            return items
        if fp.i >= len(fp.s):
            return _YamlError(fp.line_no, "닫히지 않은 '['")
        v = _flow_value(fp)
        if isinstance(v, _YamlError):
            return v
        _flow_skip(fp)
        if _at(fp.s, fp.i) == ":":
            return _YamlError(fp.line_no, "흐름 시퀀스 안 단일쌍 매핑 미지원")
        items.append(v)
        if _at(fp.s, fp.i) == ",":
            fp.i += 1
        elif _at(fp.s, fp.i) != "]":
            return _YamlError(fp.line_no, "흐름 시퀀스 구분자(,) 누락")


def _flow_map(fp: _Flow) -> dict[str, object] | _YamlError:
    fp.i += 1
    obj: dict[str, object] = {}
    while True:
        _flow_skip(fp)
        if _at(fp.s, fp.i) == "}":
            fp.i += 1
            return obj
        if fp.i >= len(fp.s):
            return _YamlError(fp.line_no, "닫히지 않은 '{'")
        c = fp.s[fp.i]
        if c in ('"', "'"):
            q = _read_quoted(fp.s, fp.i, fp.line_no)
            if isinstance(q, _YamlError):
                return q
            key, fp.i = q
        else:
            if c in ("[", "{"):
                return _YamlError(fp.line_no, "흐름 매핑의 컬렉션 키 미지원")
            plain = _flow_plain(fp)
            if isinstance(plain, _YamlError):
                return plain
            key = plain
        if key == "":
            return _YamlError(fp.line_no, "빈 키")
        _flow_skip(fp)
        value: object = None
        if _at(fp.s, fp.i) == ":":
            fp.i += 1
            _flow_skip(fp)
            if _at(fp.s, fp.i) not in (",", "}"):
                value = _flow_value(fp)
                if isinstance(value, _YamlError):
                    return value
        if key in obj:
            return _YamlError(fp.line_no, f"중복 키: {key}")
        obj[key] = value
        _flow_skip(fp)
        if _at(fp.s, fp.i) == ",":
            fp.i += 1
        elif _at(fp.s, fp.i) != "}":
            return _YamlError(fp.line_no, "흐름 매핑 구분자(,) 누락")


# ---------------------------------------------------------------- 에미터

_UNSAFE_CHAR_RE = re.compile("[\\x00-\\x1f\\x7f\\u0085\\u2028\\u2029\\ufeff]")
_UNSAFE_START = "-?:,[]{}#&*!|>'\"%@`"
_INDICATOR_RE = re.compile(r":(?:[ \t]|\Z)")
_COMMENT_START_RE = re.compile(r"[ \t]#")


def _plain_safe(s: str) -> bool:
    return (
        s != ""
        and s == trim(s)
        and _UNSAFE_CHAR_RE.search(s) is None
        and s[0] not in _UNSAFE_START
        and _INDICATOR_RE.search(s) is None
        and _COMMENT_START_RE.search(s) is None
    )


# YAML 1.1(PyYAML 등)·1.2 core 어느 쪽에서든 비문자열로 해석될 수 있는 plain 형태.
# 숫자 계열(16·8·2진·`_`·60진·날짜·시각)은 모두 부호/점 뒤 숫자로 시작하므로 그 시작만으로 판정한다(보수적).
_NUMBER_LIKE_RE = re.compile(r"[-+]?\.?[0-9]")
_SPECIAL_FLOAT_RE = re.compile(r"[-+]?\.(inf|nan)\Z", re.IGNORECASE | re.ASCII)
_BOOL_NULL_RE = re.compile(r"(y|n|yes|no|on|off|true|false|null|~)\Z", re.IGNORECASE | re.ASCII)
# YAML 1.1 value(`=`)·merge(`<<`) 키 태그
_YAML11_SPECIAL = frozenset(["=", "<<"])


def _ambiguous_plain(s: str) -> bool:
    return (_NUMBER_LIKE_RE.match(s) is not None or _SPECIAL_FLOAT_RE.match(s) is not None
            or _BOOL_NULL_RE.match(s) is not None or s in _YAML11_SPECIAL)


def _plain_string(s: str) -> bool:
    """plain으로 써도 어떤 YAML 소비자든 같은 문자열로 읽는가."""
    if not _plain_safe(s) or _ambiguous_plain(s):
        return False
    resolved = resolve_plain(s)
    return isinstance(resolved, str) and resolved == s


# YAML 1.1 소비자(PyYAML)가 줄바꿈으로 읽는 문자 — JSON 직렬화가 이스케이프하지 않으므로 직접 \u 표기
_YAML_LINE_BREAKS = re.compile("[\\u0085\\u2028\\u2029]")


def _emit_string(s: str) -> str:
    if _plain_string(s):
        return s
    return _YAML_LINE_BREAKS.sub(lambda m: f"\\u{ord(m.group(0)):04x}", stringify(s))


_emit_key = _emit_string


def _emit_scalar(v: object, path: str) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if is_number(v):
        if not math.isfinite(v):
            raise WikiDeskError(f"YAML 출력 불가(비유한 수): {path}")
        return num_to_str(v)
    if isinstance(v, str):
        return _emit_string(v)
    # JSON 꼴 값 밖에서 여기까지 오는 것은 함수뿐이다(_inline_form이 객체를 먼저 거부)
    raise WikiDeskError(f"YAML 출력 불가 값(function): {path}")


def _inline_form(v: object, path: str) -> str | None:
    """빈 컬렉션은 흐름 표기, 그 외 컬렉션은 None 반환(블록으로 출력)."""
    if isinstance(v, list):
        return "[]" if not v else None
    if isinstance(v, dict):
        return "{}" if not v else None
    if not (callable(v) or v is None or isinstance(v, (str, int, float))):
        raise WikiDeskError(f"YAML 출력 불가 객체: {path}")
    return _emit_scalar(v, path)


def _emit_map_lines(obj: Mapping[str, object], indent: int, path: str) -> list[str]:
    pad = " " * indent
    out: list[str] = []
    for k, v in js_items(obj):
        p = f"{path}.{k}"
        inline = _inline_form(v, p)
        if inline is not None:
            out.append(f"{pad}{_emit_key(k)}: {inline}")
        else:
            out.append(f"{pad}{_emit_key(k)}:")
            out.extend(_emit_block(v, indent + EMIT_INDENT, p))
    return out


def _emit_seq_lines(arr: list, indent: int, path: str) -> list[str]:
    pad = " " * indent
    out: list[str] = []
    for i, v in enumerate(arr):
        p = f"{path}[{i}]"
        inline = _inline_form(v, p)
        if inline is not None:
            out.append(f"{pad}- {inline}")
        elif isinstance(v, list):
            out.append(f"{pad}-")
            out.extend(_emit_seq_lines(v, indent + EMIT_INDENT, p))
        else:
            # `- 첫키: 값` 콤팩트 매핑: 나머지 키는 대시 뒤 열에 맞춘다
            lines = _emit_map_lines(v, indent + EMIT_INDENT, p)
            out.append(f"{pad}- {lines[0][indent + EMIT_INDENT:]}")
            out.extend(lines[1:])
    return out


def _emit_block(v: object, indent: int, path: str) -> list[str]:
    return _emit_seq_lines(v, indent, path) if isinstance(v, list) else _emit_map_lines(v, indent, path)


def emit_yaml(obj: dict[str, object]) -> str:
    """결정론적 YAML(키 삽입 순서 유지). 빈 매핑은 빈 문자열."""
    if not isinstance(obj, dict):
        raise WikiDeskError("emitYaml: 최상위는 일반 객체여야 함")
    return "".join(line + "\n" for line in _emit_map_lines(obj, 0, "$"))
