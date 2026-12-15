"""PACKAGE_MANIFEST.json 생성·검증(배포자용) — 패키지 파일별 path·bytes·mode·sha256.

  python3 -B scripts/package-manifest.py [패키지 루트]           # 생성(덮어쓰기)
  python3 -B scripts/package-manifest.py --check [패키지 루트]   # 검증 — 파일 집합·bytes·mode·sha256이 다르면 종료코드 1
manifest 자신과 INVENTORY_EXCLUDES는 목록에 넣지 않는다. mode는 git이 보존하는 두 값(0644/0755)으로 적어
작업 트리에서 만든 manifest가 git archive로 받은 설치본에서도 같게 검증된다. 형식 = cicd 패키지 공통(manifest_version 1.0.0).

TS `scripts/package-manifest.ts`의 이식. INVENTORY_EXCLUDES는 TS 목록에 `__pycache__`를 더한다.
"""
from __future__ import annotations

import hashlib
import os
import sys

# 스킬 폴더에 __pycache__를 남기지 않는다(형제 모듈 import보다 먼저)
sys.dont_write_bytecode = True

from typing import TypedDict

DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_SRC = os.path.join(DEFAULT_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from jscompat import decode_utf8, parse_json, readdir, stringify, utf8, utf16_key
from types_ import WikiDeskError

MANIFEST = "PACKAGE_MANIFEST.json"
MANIFEST_VERSION = "1.0.0"
PACKAGE_NAME = "wiki-desk"
INVENTORY_EXCLUDES = [MANIFEST, ".git", "node_modules", ".cache", "__pycache__"]
EXEC_BITS = 0o111
JSON_INDENT = 2


class Entry(TypedDict):
    path: str
    bytes: int
    mode: str
    sha256: str


class Manifest(TypedDict):
    manifest_version: str
    package: str
    inventory_excludes: list[str]
    file_count: int
    files: list[Entry]


def _walk(root: str, directory: str, out: list[str]) -> None:
    for e in readdir(directory):
        if e.name in INVENTORY_EXCLUDES:
            continue
        p = os.path.join(directory, e.name)
        if e.is_dir(follow_symlinks=False):
            _walk(root, p, out)
        elif e.is_file(follow_symlinks=False):
            out.append("/".join(os.path.relpath(p, root).split(os.sep)))
        else:
            raise WikiDeskError(f"심볼릭링크·특수 파일은 패키지에 둘 수 없다: {os.path.relpath(p, root)}")


def _inventory(root: str) -> list[str]:
    out: list[str] = []
    _walk(root, root, out)
    return sorted(out, key=utf16_key)


def _entry(root: str, rel: str) -> Entry:
    path = os.path.join(root, rel)
    with open(path, "rb") as f:
        data = f.read()
    mode = "0644" if os.stat(path).st_mode & EXEC_BITS == 0 else "0755"
    return {"path": rel, "bytes": len(data), "mode": mode, "sha256": hashlib.sha256(data).hexdigest()}


def build(root: str) -> Manifest:
    files = [_entry(root, rel) for rel in _inventory(root)]
    return {"manifest_version": MANIFEST_VERSION, "package": PACKAGE_NAME,
            "inventory_excludes": INVENTORY_EXCLUDES, "file_count": len(files), "files": files}


def diff(root: str) -> list[str]:
    """기록된 manifest와 현재 트리의 차이 경로 목록(같으면 빈 목록)."""
    with open(os.path.join(root, MANIFEST), "rb") as f:
        have = parse_json(decode_utf8(f.read()))
    want = build(root)
    h = {entry["path"]: stringify(entry) for entry in have["files"]}
    w = {entry["path"]: stringify(entry) for entry in want["files"]}
    paths = dict.fromkeys([*h, *w])
    return sorted((p for p in paths if h.get(p) != w.get(p)), key=utf16_key)


def _say(text: str) -> None:
    sys.stdout.buffer.write(utf8(text + "\n"))
    sys.stdout.buffer.flush()


def main(argv: list[str]) -> int:
    check = "--check" in argv
    root = next((a for a in argv if a != "--check"), DEFAULT_ROOT)
    if check:
        d = diff(root)
        _say(f"MANIFEST OK ({build(root)['file_count']} files)" if not d else f"MANIFEST MISMATCH: {', '.join(d)}")
        return 0 if not d else 1
    m = build(root)
    with open(os.path.join(root, MANIFEST), "wb") as f:
        f.write(utf8(stringify(m, JSON_INDENT) + "\n"))
    _say(f"MANIFEST written ({m['file_count']} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
