"""span ref 파싱·읽기. 순수 함수.

TS `src/read.ts`의 이식.
"""
from __future__ import annotations

import re
from typing import TypedDict

from jscompat import JS_DOT, is_integer, num_to_str
from types_ import WikiDeskError

# "<경로>:<시작>-<끝>". 경로에 ':'가 있어도 마지막 ':' 뒤만 범위로 본다.
_REF_PATTERN = re.compile(rf"^({JS_DOT}+):([0-9]+)-([0-9]+)\Z")


class Ref(TypedDict):
    path: str
    start: int
    end: int


def parse_ref(ref: str) -> Ref:
    """ref → {path, start, end}. 형식 오류·start<1·end<start는 예외. 경로 안전성 검사는 fs_safety 몫."""
    m = _REF_PATTERN.search(ref)
    if m is None:
        raise WikiDeskError(f"ref 형식 오류(경로:시작-끝): {ref}")
    start = int(m.group(2))
    end = int(m.group(3))
    if start < 1 or end < start:
        raise WikiDeskError(f"ref 범위 오류: {ref}")
    return {"path": m.group(1), "start": start, "end": end}


def read_span(lines: list[str], start: int, end: int) -> str:
    """1-based 포함 범위의 줄들을 '\\n'으로 이어 반환. 범위가 파일 밖이면 예외."""
    if not is_integer(start) or not is_integer(end) or start < 1 or end < start or end > len(lines):
        raise WikiDeskError(f"span 범위 오류: {num_to_str(start)}-{num_to_str(end)} (줄 수 {len(lines)})")
    return "\n".join(lines[int(start) - 1:int(end)])
