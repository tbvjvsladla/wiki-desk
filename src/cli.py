"""wiki-desk CLI. 사용: python3 <skill-dir>/src/cli.py <명령> [옵션]  — 출력은 JSON(stdout)

TS `src/cli.ts`의 이식.
"""
from __future__ import annotations

import os
import sys

# 설치된 스킬 폴더에 __pycache__를 남기지 않는다(형제 모듈 import보다 먼저)
sys.dont_write_bytecode = True

from collections.abc import Callable

from commands import check_wiki, init_wiki, query_wiki, read_ref, remove_wiki, status_wiki, sync_wiki, tree_of
from init import init_from_answers
from jscompat import ArgOption, is_integer, iso_now, js_number, parse_args, stringify, utf8
from types_ import WikiDeskError

USAGE = """명령: init --answers <응답 파일> [--apply] | init --contract <파일> [--apply] | sync [--apply] [--accept-removed P]... [--relocate OLD=NEW]...
      query --terms <질의>... [--limit N] [--with-text] | read <경로:시작-끝> | tree <경로> | check | status | remove [--apply]
공통: --root <프로젝트 루트>(생략 시 현재 디렉터리)"""

OPTIONS: dict[str, ArgOption] = {
    "root": {"type": "string"},
    "contract": {"type": "string"},
    "answers": {"type": "string"},
    "apply": {"type": "boolean", "default": False},
    "terms": {"type": "string", "multiple": True},
    "limit": {"type": "string"},
    "with-text": {"type": "boolean", "default": False},
    "accept-removed": {"type": "string", "multiple": True},
    "relocate": {"type": "string", "multiple": True},
}


def _need(v: str | None, name: str) -> str:
    if v is None or v == "":
        raise WikiDeskError(f"{name} 필요\n{USAGE}")
    return v


def _pair(s: str) -> tuple[str, str]:
    i = s.find("=")
    if i <= 0 or i == len(s) - 1:
        raise WikiDeskError(f"--relocate 형식은 OLD=NEW: {s}")
    return s[:i], s[i + 1:]


def main(argv: list[str]) -> int:
    values, positionals = parse_args(argv, OPTIONS)
    cmd = positionals[0] if len(positionals) > 0 else None
    arg = positionals[1] if len(positionals) > 1 else None
    root = values["root"] if "root" in values else os.getcwd()
    now = iso_now()
    limit = None if "limit" not in values else js_number(values["limit"])
    if limit is not None and not (is_integer(limit) and limit > 0):
        raise WikiDeskError(f"--limit는 양의 정수: {values['limit']}")

    def init() -> object:
        if "answers" in values and "contract" in values:
            raise WikiDeskError(f"--answers와 --contract는 함께 쓸 수 없다\n{USAGE}")
        if "answers" in values:
            return init_from_answers(root, _need(values["answers"], "--answers"), apply=values["apply"], now=now)
        return init_wiki(root, _need(values.get("contract"), "--contract 또는 --answers"), apply=values["apply"], now=now)

    run: dict[str, Callable[[], object]] = {
        "init": init,
        "sync": lambda: sync_wiki(root, apply=values["apply"], now=now,
                                  accept_removed=values.get("accept-removed", []),
                                  relocate=[_pair(s) for s in values.get("relocate", [])]),
        "query": lambda: query_wiki(root, values.get("terms", []), limit, with_text=values["with-text"]),
        "read": lambda: read_ref(root, _need(arg, "<경로:시작-끝>")),
        "tree": lambda: tree_of(root, _need(arg, "<경로>")),
        "check": lambda: check_wiki(root),
        "status": lambda: status_wiki(root),
        "remove": lambda: remove_wiki(root, apply=values["apply"]),
    }
    name = _need(cmd, "<명령>")
    if name not in run:
        raise WikiDeskError(f"알 수 없는 명령: {name}\n{USAGE}")
    result = run[name]()
    # query는 구간 원문을 실어 길다 — 들여쓰기 없이 낸다(Bash 출력 한도·토큰 절약). 나머지 명령은 사람이 읽기 쉽게 들여쓴다
    text = stringify(result) if cmd == "query" else stringify(result, 2)
    sys.stdout.buffer.write(utf8(text + "\n"))
    sys.stdout.buffer.flush()
    # check는 문제가 있으면 exit 1 (기계 판정용). init --answers --apply가 막혀(충돌·중단·적용 보류·git init 실패·적용 실패) 쓰지 못했으면 exit 1
    if cmd == "check" and not result["ok"]:
        return 1
    if cmd == "init" and "answers" in values and values["apply"] and result["blocked"] is not None:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
