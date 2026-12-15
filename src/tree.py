"""결정론 markdown 헤딩 트리(PageIndex md 트리 방식, LLM 요약 없음). 순수 함수.

TS `src/tree.ts`의 이식.
"""
from __future__ import annotations

import re
from typing import Literal, TypedDict

from jscompat import JS_DOT, is_integer, num_to_str, trim
from types_ import HeadingNode, WikiDeskError

# 헤딩 이전 서문 노드의 level(헤딩 level 1..6과 구분)
PREAMBLE_LEVEL = 0

# ATX 헤딩: 0~3칸 들여쓰기, '#'×1~6, 그 뒤 공백 또는 줄 끝(CommonMark)
_ATX_HEADING = re.compile(rf"^ {{0,3}}(#{{1,6}})(?:[ \t]+({JS_DOT}*?))?[ \t]*\Z")
# 닫는 '#' 열(앞에 공백 필요) 제거
_ATX_CLOSING = re.compile(r"(?:^|[ \t]+)#+\Z")
# 펜스 여는 줄: 0~3칸 들여쓰기 + ``` 또는 ~~~ 3개 이상
_FENCE_OPEN = re.compile(rf"^ {{0,3}}(`{{3,}}|~{{3,}})({JS_DOT}*)\Z")

LineKind = Literal["heading", "fence", "code", "blank", "text"]


class HeadingLine(TypedDict):
    level: int
    title: str


class LineScan(TypedDict):
    """줄 분류 결과. kinds[i]는 1-based 줄 i+1. frontmatter 구간(bodyStartLine 이전)은 None"""
    kinds: list[LineKind | None]
    # heading 줄의 level·제목(줄 순서대로 채운다)
    headings: dict[int, HeadingLine]


def _check_body_start(lines: list[str], body_start_line: int) -> None:
    if not is_integer(body_start_line) or body_start_line < 1 or body_start_line > len(lines) + 1:
        raise WikiDeskError(f"bodyStartLine 범위 오류: {num_to_str(body_start_line)} (줄 수 {len(lines)})")


def _strip_cr(line: str) -> str:
    return line[:-1] if line.endswith("\r") else line


def scan_lines(lines: list[str], body_start_line: int) -> LineScan:
    """본문 각 줄을 heading/펜스/코드/빈줄/텍스트로 분류한다. 펜스 내부의 '#'은 헤딩이 아니다."""
    _check_body_start(lines, body_start_line)
    body_start_line = int(body_start_line)
    kinds: list[LineKind | None] = [None] * len(lines)
    headings: dict[int, HeadingLine] = {}
    fence: tuple[str, int] | None = None
    for i in range(body_start_line - 1, len(lines)):
        line = _strip_cr(lines[i])
        line_no = i + 1
        if fence is not None:
            close = _FENCE_OPEN.search(line)
            # 닫는 펜스: 같은 문자, 여는 길이 이상, 정보 문자열 없음
            if (close is not None and close.group(1)[0] == fence[0] and len(close.group(1)) >= fence[1]
                    and trim(close.group(2)) == ""):
                kinds[i] = "fence"
                fence = None
            else:
                kinds[i] = "code"
            continue
        opened = _FENCE_OPEN.search(line)
        # 백틱 펜스의 정보 문자열에는 백틱이 올 수 없다(CommonMark)
        if opened is not None and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            kinds[i] = "fence"
            fence = (opened.group(1)[0], len(opened.group(1)))
            continue
        h = _ATX_HEADING.search(line)
        if h is not None:
            kinds[i] = "heading"
            title = _ATX_CLOSING.sub("", h.group(2) if h.group(2) is not None else "", count=1)
            headings[line_no] = {"level": len(h.group(1)), "title": trim(title)}
            continue
        kinds[i] = "blank" if trim(line) == "" else "text"
    return {"kinds": kinds, "headings": headings}


def heading_tree(lines: list[str], body_start_line: int) -> list[HeadingNode]:
    """ATX 헤딩 트리. 각 노드 end = 다음 동급/상위 헤딩 직전 줄(없으면 파일 끝).

    첫 헤딩 이전에 비어 있지 않은 서문이 있으면 level 0 노드(title "")를 맨 앞에 둔다.
    """
    scan = scan_lines(lines, body_start_line)
    kinds = scan["kinds"]
    headings = scan["headings"]
    roots: list[HeadingNode] = []
    # headings는 줄 순서대로 채워지므로 첫 키가 첫 헤딩 줄이다
    first_heading = next(iter(headings), len(lines) + 1)
    preamble_has_content = any(k != "blank" for k in kinds[body_start_line - 1:first_heading - 1])
    if preamble_has_content:
        roots.append({"level": PREAMBLE_LEVEL, "title": "", "start": body_start_line,
                      "end": first_heading - 1, "children": []})
    stack: list[HeadingNode] = []
    for line_no, heading in headings.items():
        level = heading["level"]
        while stack and stack[-1]["level"] >= level:
            stack.pop()["end"] = line_no - 1
        node: HeadingNode = {"level": level, "title": heading["title"], "start": line_no,
                             "end": len(lines), "children": []}
        (stack[-1]["children"] if stack else roots).append(node)
        stack.append(node)
    return roots


def heading_path_at(tree: list[HeadingNode], line: int) -> list[str]:
    """줄 번호를 포함하는 헤딩 제목 경로(루트→가장 깊은 헤딩). 서문(level 0)은 경로에 넣지 않는다."""
    path: list[str] = []
    level = tree
    while True:
        hit = next((n for n in level if n["start"] <= line <= n["end"]), None)
        if hit is None:
            return path
        if hit["level"] != PREAMBLE_LEVEL:
            path.append(hit["title"])
        level = hit["children"]
