"""배포 위생 검사(배포자용): 패키지 트리에 사이트 식별자·개인 경로·사설 IP·특정 프로젝트 식별자가 없는지 본다.

사용: python3 -B scripts/sanitize-check.py [패키지 루트]  — 종료코드 0 = 0건, 1 = 발견. 금지 패턴은 FORBIDDEN_PATTERNS 한 곳에 둔다.

TS `scripts/sanitize-check.ts`의 이식. EXCLUDED_DIRS는 TS 집합에 `__pycache__`를 더한다.
"""
from __future__ import annotations

import os
import re
import sys

# 스킬 폴더에 __pycache__를 남기지 않는다(형제 모듈 import보다 먼저)
sys.dont_write_bytecode = True

from typing import TypedDict

DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_SRC = os.path.join(DEFAULT_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from jscompat import decode_utf8, readdir, utf8, utf16_key

EXCLUDED_DIRS = frozenset({".git", "node_modules", ".cache", "__pycache__"})
# 이 파일 자신이 검사에 걸리지 않도록 사이트 이름은 유니코드 이스케이프·조각으로 적는다
SITE_NAMES = ["\uacbd\ub9ac\ub098\ub77c", "kyung" + "rinara"]

FORBIDDEN_PATTERNS: dict[str, re.Pattern[str]] = {
    "site_name": re.compile("|".join(SITE_NAMES), re.IGNORECASE | re.ASCII),
    "home_path": re.compile(r"/home/[a-z_][a-z0-9_-]*/"),
    "private_ip": re.compile(
        r"(?<![0-9.])(?:10\.[0-9]{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])|192\.168)\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])"),
    # 워크스페이스 이름 형식(두 자리 번호_대문자로 시작하는 이름)과 그 번호를 딴 카드 namespace 키.
    # 키 패턴 앞 `(?<!\\)`는 `\x07` 같은 문자열 이스케이프를 제외한다
    "project_identifier": re.compile(
        "\\b\\d{2}_[A-Z][A-Za-z]+_[A-Za-z_]+\\b|(?<!\\\\)\\bx" + "\\d{2}(?:_unknown)?\\b", re.ASCII),
}


class Hit(TypedDict):
    rel: str
    line: int
    pattern: str


def _scan_file(root: str, path: str, hits: list[Hit]) -> None:
    with open(path, "rb") as f:
        buf = f.read()
    if b"\x00" in buf:
        return  # 바이너리는 검사 대상이 아니다
    for i, text in enumerate(decode_utf8(buf).split("\n")):
        for name, pattern in FORBIDDEN_PATTERNS.items():
            if pattern.search(text):
                hits.append({"rel": os.path.relpath(path, root), "line": i + 1, "pattern": name})


def _walk(root: str, directory: str, hits: list[Hit]) -> None:
    for e in sorted(readdir(directory), key=lambda entry: utf16_key(entry.name)):
        if e.name in EXCLUDED_DIRS:
            continue
        p = os.path.join(directory, e.name)
        if e.is_dir(follow_symlinks=False):
            _walk(root, p, hits)
        elif e.is_file(follow_symlinks=False):
            _scan_file(root, p, hits)


def scan(root: str = DEFAULT_ROOT) -> list[Hit]:
    hits: list[Hit] = []
    _walk(root, root, hits)
    return hits


def main(argv: list[str]) -> int:
    hits = scan(argv[0] if argv else DEFAULT_ROOT)
    lines = [f"{h['rel']}:{h['line']}: {h['pattern']}" for h in hits]
    lines.append(f"SANITIZE {'OK' if not hits else 'FAIL'} ({len(hits)} hits)")
    sys.stdout.buffer.write(utf8("\n".join(lines) + "\n"))
    sys.stdout.buffer.flush()
    return 0 if not hits else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
