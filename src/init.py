"""init --answers: 추천안 응답 파일 → 초기화 계획(JSON) → --apply 시 생성.

질문·선택지·상수·템플릿은 assets/init/에 있고 이 파일은 그 데이터를 해석만 한다(문구를 코드에 두지 않는다).
충돌이 하나라도 풀리지 않았거나 abort·적용 보류(⑨=3·4)이면 아무것도 쓰지 않는다. 커밋은 하지 않는다.
적용은 git init을 첫 쓰기로 하고(실패하면 다른 쓰기 없이 이번에 생긴 .git만 지운다), 그 뒤 쓰기가 시스템 오류로 실패하면 이번 적용에서 쓴 것을 되돌린다.

TS `src/init.ts`의 이식.
"""
from __future__ import annotations

import errno
import functools
import os
import posixpath
import re
import secrets
import shutil
import stat
import subprocess
from collections.abc import Callable
from typing import Literal, NotRequired, TypedDict, Union

from commands import init_wiki_bytes
from contract import CONTRACT_FILE, REQUIRED, WIKI_DIRS, validate_contract
from frontmatter import split_frontmatter
from fs_safety import Transaction, Write, canonical_root, is_below, is_safe_relative, read_regular, resolve_inside
from jscompat import (JS_WS_CLASS, compile_js_regex, decode_utf8, js_items, num_to_str, parse_json, posix_basename,
                      readdir, stringify, trim, utf16_key, utf8)
from mapping import FILENAME_GROUPS
from schema_check import schema_errors
from types_ import WikiDeskError

# 실행 중인 스킬 폴더(자산을 읽고, 정본이 없으면 이 폴더를 복사한다)
SKILL_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
ASSETS_DIR = "assets/init"


def cli_command(skill_dir: str) -> str:
    """런타임마다 다른 유일한 생성 바이트: 생성 문서에 들어가는 CLI 실행 명령"""
    return f"python3 {skill_dir}/src/cli.py"


# 정본 복사에서 빼는 이름(PACKAGE_MANIFEST의 inventory_excludes와 같은 기준)
COPY_EXCLUDES = frozenset([".git", "node_modules", ".cache", "__pycache__"])
# 심볼릭링크를 만들 수 없는 환경의 오류 코드 → 같은 버전 사본으로 대신한다
SYMLINK_FALLBACK_CODES = frozenset([errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.ENOSYS, errno.EINVAL, errno.EXDEV])
MERGEABLE = (".gitignore", "AGENTS.md", "CLAUDE.md")
GITIGNORE = ".gitignore"
AGENTS = "AGENTS.md"
CLAUDE = "CLAUDE.md"
CLAUDE_REF = "@AGENTS.md"
# 스킬 폴더의 버전 출처: SKILL.md frontmatter `metadata.version`. PY 설치본 표지(src/cli.py)가 있을 때만 읽는다.
VERSION_FILE = "SKILL.md"
RUNTIME_MARKER = "src/cli.py"
# AGENTS.md 혼합에서 블록을 판정할 수 없을 때 충돌 사유에 붙이는 말
MARKER_MISMATCH = "표식 짝 불일치: 시작·끝 표식이 제 줄에 정확히 한 쌍이 아니어서 혼합할 수 없다"
# 상위 동명 스킬을 찾는 하네스 스킬 폴더(조상 디렉터리 기준)
PARENT_SKILL_PATHS = (".agents/skills/wiki-desk", ".claude/skills/wiki-desk")
GIT_DIR = ".git"
GIT_HEAD = "HEAD"
# git(`validate_headref`)이 대상과 관계없이 저장소로 보는 심볼릭 링크 `HEAD`의 내용 접두사
GIT_HEAD_REF_PREFIX = "refs/"
# 교체할 자리를 적용이 끝날 때까지 옮겨 두는 임시 이름 접두사(같은 폴더)
ASIDE_PREFIX = ".wiki-desk-aside-"
# 임시 이름 충돌 방지용 난수 바이트 수
ASIDE_RANDOM_BYTES = 8
# 권한 비트(덮어쓴 파일을 되돌릴 때 원래 mode)
PERMISSION_BITS = 0o777
GIT_UNAVAILABLE = ("git을 실행할 수 없다(git init 불가) — git을 설치하거나 프로젝트 루트에서 git init을 직접 실행한 뒤 "
                   "같은 응답으로 다시 계획한다")
GIT_LINK = (".git이 git 저장소가 아닌 곳을 가리키는 심볼릭 링크다(링크 대상에 git init하지 않는다) — "
            "링크를 고치거나 지운 뒤 같은 응답으로 다시 계획한다")
GIT_HEAD_UNREADABLE = (".git/HEAD를 따라갈 수 없다(순환 링크·권한 등, 기존 .git에 git init하지 않는다) — "
                       ".git을 고치거나 지운 뒤 같은 응답으로 다시 계획한다")
GIT_REMOVED = "git init이 만든 .git을 지웠다(이번 실행 전에는 없었다)"
GIT_KEPT = "이번 실행 전부터 있던 .git은 그대로 두었다 — git init이 그 안의 일부를 바꿨을 수 있으니 확인한 뒤 다시 계획한다"
RETRY_AFTER_FIX = "그 경로에 쓸 수 있게 한 뒤(sandbox 하네스면 권한 상승 승인이나 사용자의 직접 실행) 같은 응답으로 다시 계획·적용한다"


def _git_leftover(reason: str) -> str:
    return f"git init이 만든 .git을 지우지 못했다({reason}) — 확인 후 지우고 다시 계획한다"


def _git_init_failed(status: int, stderr: str) -> str:
    return (f"git init 실패(exit {status}): {stderr} — 다른 쓰기는 하지 않았다. "
            "프로젝트 루트에서 git init을 직접 실행하거나(sandbox 하네스면 권한 상승 승인) 같은 응답으로 다시 계획·적용한다")


def _apply_failed(label: str, code: str, exact: bool) -> str:
    if exact:
        return f"적용 실패({label}: {code}) — 이번 적용에서 쓴 것을 모두 되돌렸다. {RETRY_AFTER_FIX}"
    return (f"적용 실패({label}: {code}) — 이번 적용에서 쓴 것을 되돌렸지만, 이번 실행 전부터 있던 .git 안의 기존 항목"
            f"(config·hooks 등)을 git init이 바꾼 것은 되돌리지 않았다. {RETRY_AFTER_FIX}")


def _aside_left(entry: str) -> str:
    return f"적용은 끝났지만 옮겨 둔 옛 자리를 지우지 못했다: {entry} — 확인 후 직접 지운다"


QUESTION_IDS = ("root", "skill_layout", "docs_root", "doc_folders", "filename_rule", "git_policy",
                "wiki_ingest", "charter", "apply", "initial_commit")

_PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)\}\}")
_NAMED_GROUP_RE = re.compile(r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>")
_HEADING_RE = re.compile(r"#{1,5} ")
_TITLE_PREFIX_RE = re.compile(r"^#+ ")
_WS_RUN_RE = re.compile(f"[{JS_WS_CLASS}]+")
_LINE_BREAK_RE = re.compile(r"\r?\n")
_CHANGES = ("create", "overwrite", "merge")

QuestionId = Literal["root", "skill_layout", "docs_root", "doc_folders", "filename_rule", "git_policy",
                     "wiki_ingest", "charter", "apply", "initial_commit"]
Resolution = Literal["overwrite", "merge", "keep", "abort"]
Action = Literal["create", "overwrite", "merge", "unchanged", "keep", "conflict", "abort"]


class IngestRule(TypedDict):
    folder: str
    ingest: bool
    authority_rank: NotRequired[int]
    document_type: NotRequired[str]
    role: NotRequired[str]


class Answer(TypedDict):
    choice: Literal[1, 2, 3, 4]
    note: NotRequired[str]
    hosts: NotRequired[list[str]]
    path: NotRequired[str]
    folders: NotRequired[list[str]]
    pattern: NotRequired[str]
    lines: NotRequired[list[str]]
    rules: NotRequired[list[IngestRule]]
    files: NotRequired[list[str]]
    exclude: NotRequired[list[str]]


class Answers(TypedDict):
    schema_version: Literal[1]
    project_name: NotRequired[str]
    answers: dict[str, Answer]
    conflicts: NotRequired[dict[str, Resolution]]


class Authority(TypedDict):
    folder: str
    document_type: str
    authority_rank: int
    role: str


# questions.json의 constants(키 이름은 TS `Questions` 타입과 같다)
Constants = dict[str, object]


class CreateItem(TypedDict):
    path: str
    kind: Literal["file", "dir", "skill"]
    action: Action
    question: QuestionId


class LinkItem(TypedDict):
    path: str
    target: str
    action: Action
    mode: Literal["symlink", "copy"] | None
    question: QuestionId


class Conflict(TypedDict):
    path: str
    reason: str
    allowed: list[Resolution]
    resolution: Resolution | None


class ContractPlan(TypedDict):
    path: str
    action: Action
    source_roots: list[str]
    authority_rules: list[dict[str, object]]


class Deferred(TypedDict):
    question: QuestionId
    choice: int
    note: NotRequired[str]


class InitialCommit(TypedDict):
    choice: int
    note: NotRequired[str]
    performed_by: Literal["agent"]


class InitPlan(TypedDict):
    applied: bool
    root: str
    answers: str
    create: list[CreateItem]
    link: list[LinkItem]
    conflicts: list[Conflict]
    parent_skills: list[str]
    git_init: bool
    contract: ContractPlan | None
    deferred: list[Deferred]
    warnings: list[str]
    initial_commit: InitialCommit
    writes: int
    blocked: Literal["abort", "source-roots", "conflicts", "git-init", "apply-choice", "apply-failed"] | None


# 테스트 주입용: 심볼릭링크 생성(기본 os.symlink 디렉터리 링크)
Symlink = Callable[[str, str], None]


class FileEntry(TypedDict):
    """계획 안의 파일 항목: 쓸 바이트를 함께 든다(출력에는 싣지 않는다)"""
    item: CreateItem
    data: bytes | None


# 혼합 함수: 기존 내용 → 혼합 결과. None이면 이 파일은 혼합할 수 없다.
Merge = Callable[[str], Union[str, None]]


class DesiredFile(TypedDict):
    kind: Literal["file"]
    path: str
    question: QuestionId
    data: bytes
    merge: Merge | None
    reason: NotRequired[str]


class DesiredOther(TypedDict):
    kind: Literal["dir", "skill", "link"]
    path: str
    question: QuestionId


Desired = Union[DesiredFile, DesiredOther]


# ───────────────────────── 자산 ─────────────────────────

def _asset_path(rel: str) -> str:
    return os.path.join(SKILL_DIR, ASSETS_DIR, rel)


def _read_bytes(file: str) -> bytes:
    with open(file, "rb") as f:
        return f.read()


def _read_asset(rel: str) -> str:
    return decode_utf8(_read_bytes(_asset_path(rel)))


def _read_json(file: str, label: str) -> object:
    text = decode_utf8(_read_bytes(file))
    try:
        return parse_json(text)
    except ValueError as err:
        raise WikiDeskError(f"JSON 형식 오류({label}): {err}") from err


def render(template: str, values: dict[str, str], label: str) -> str:
    """`{{name}}` 자리를 한 번에 치환한다. 값이 없는 자리는 오류(누락 자리를 남기지 않는다). 넣은 값은 다시 해석하지 않는다."""
    def fill(m: re.Match) -> str:
        name = m.group(1)
        if name not in values:
            raise WikiDeskError(f"템플릿 {label}: 값이 없는 치환 자리 {{{{{name}}}}}")
        return values[name]

    return _PLACEHOLDER_RE.sub(fill, template)


# ───────────────────────── 응답 검증 ─────────────────────────

def _load_answers(file: str) -> Answers:
    raw = _read_json(file, file)
    schema = _read_json(_asset_path("answers.schema.json"), "answers.schema.json")
    errors = schema_errors(raw, schema)
    if len(errors) > 0:
        raise WikiDeskError(f"응답 파일 검증 실패({file}):\n- " + "\n- ".join(errors))
    return raw


def _semantic_errors(a: Answers, c: Constants, root: str) -> list[str]:
    """스키마가 못 보는 질문 사이 조건. 위반 목록(빈 목록 = 통과)."""
    ans = a["answers"]
    errors: list[str] = []
    if ans["docs_root"]["choice"] == 3:
        for id_ in ("doc_folders", "filename_rule", "wiki_ingest"):
            if ans[id_]["choice"] != 3:
                errors.append(f"answers.{id_}: docs_root가 3(나중에)이면 3이어야 한다")
    docs_path = ans["docs_root"].get("path")
    if ans["docs_root"]["choice"] in (2, 4) and not is_safe_relative(docs_path):
        shown = stringify(docs_path) if "path" in ans["docs_root"] else "undefined"
        errors.append(f"answers.docs_root.path: 안전한 상대경로가 아니다: {shown}")
    elif ans["docs_root"]["choice"] == 2:
        st = _lstat(resolve_inside(root, docs_path))
        if st is None or not stat.S_ISDIR(st.st_mode):
            errors.append(f"answers.docs_root.path: 기존 문서 폴더가 없다: {docs_path}")
    if ans["filename_rule"]["choice"] == 4:
        pattern = ans["filename_rule"]["pattern"]
        try:
            compile_js_regex(pattern)
        except re.error as err:
            errors.append(f"answers.filename_rule.pattern: 정규식 오류 — {err}")
        else:
            groups = {m.group(1) for m in _NAMED_GROUP_RE.finditer(pattern)}
            missing = [g for g in FILENAME_GROUPS if g not in groups]
            if len(missing) > 0:
                errors.append(f"answers.filename_rule.pattern: named group 필요: {', '.join(missing)}")
    recommended = set(c["folders"]["1"])
    rule_folders = {r["folder"] for r in ans["wiki_ingest"].get("rules", [])}
    if ans["wiki_ingest"]["choice"] in (1, 4):
        for f in ans["doc_folders"]["folders"] if ans["doc_folders"]["choice"] == 4 else []:
            if f not in recommended and f not in rule_folders:
                errors.append(f"answers.wiki_ingest.rules: 직접 입력 폴더 {f}의 입고 여부·권위가 없다")
    for rel, how in js_items(a.get("conflicts", {})):
        if not is_safe_relative(rel):
            errors.append(f"conflicts: 안전한 상대경로가 아니다: {stringify(rel)}")
        elif how == "merge" and rel not in MERGEABLE:
            errors.append(f"conflicts.{rel}: merge는 {'·'.join(MERGEABLE)}에만 쓸 수 있다")
    return errors


# ───────────────────────── 생성 내용 계산 ─────────────────────────

def _folder_list(choice: int, lists: dict[str, list[str]]) -> list[str]:
    found = lists.get(num_to_str(choice))
    return found if found is not None else []


def _lstat(p: str) -> os.stat_result | None:
    """`fs.lstatSync(p, {throwIfNoEntry: false})`"""
    try:
        return os.lstat(p)
    except FileNotFoundError:
        return None


def _existing_folders(root: str, docs_root: str) -> list[str]:
    """문서 루트 아래 이미 있는 하위 폴더(정렬). 문서 루트가 없으면 빈 목록."""
    abs_ = resolve_inside(root, docs_root)
    st = _lstat(abs_)
    if st is None or not stat.S_ISDIR(st.st_mode):
        return []
    return sorted((e.name for e in readdir(abs_) if e.is_dir(follow_symlinks=False)), key=utf16_key)


def _ingest_rules(ans: dict[str, Answer], c: Constants, folder_set: dict[str, None]) -> list[Authority]:
    """입고 규칙: ⑦=1은 권위 표(작업 절차 4개 중 있는 폴더) + rules, ⑦=4는 rules. 입고하는 것만, 권위 표·rules 순서."""
    rules = ans["wiki_ingest"].get("rules", [])
    named = {r["folder"] for r in rules}
    base = ([x for x in c["authority"] if x["folder"] in folder_set and x["folder"] not in named]
            if ans["wiki_ingest"]["choice"] == 1 else [])
    custom = [{"folder": r["folder"], "document_type": r["document_type"], "authority_rank": r["authority_rank"],
               "role": r["role"]} for r in rules if r["ingest"]]
    return [*base, *custom]


def _contract_bytes(a: Answers, c: Constants, project_name: str, docs_root: str,
                    ingest: list[Authority], examples: list[str], filename_pattern: str) -> bytes:
    base = parse_json(_read_asset(c["templates"]["contract_base"]))
    whole = a["answers"]["wiki_ingest"]["choice"] == 2
    source_roots = [docs_root] if whole else [f"{docs_root}/{x['folder']}" for x in ingest]
    fill: dict[str, object] = {
        "project_name": project_name,
        "source_roots": source_roots,
        "excluded_roots": sorted((e for e in examples if any(is_below(e, r) for r in source_roots)), key=utf16_key),
        "authority_rules": [] if whole else [
            {"pattern": f"{docs_root}/{x['folder']}/**", "document_type": x["document_type"],
             "authority_rank": x["authority_rank"], "role": x["role"]} for x in ingest],
        "filename_pattern": filename_pattern,
    }
    # JS Object.fromEntries에서 값이 undefined인 키는 JSON.stringify가 뺀다 — 양쪽 다 없으면 넣지 않는다
    contract = {k: fill[k] if k in fill else base[k] for k in REQUIRED if k in fill or k in base}
    validate_contract(contract)
    return utf8(stringify(contract, 2) + "\n")


def _demote_headings(md: str) -> str:
    """코드 펜스 밖 Markdown 제목을 한 단계 내린다"""
    fenced = False
    out = []
    for line in md.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        out.append(f"#{line}" if not fenced and _HEADING_RE.match(line) else line)
    return "\n".join(out)


def _title_anchor(md: str) -> str:
    title = trim(_TITLE_PREFIX_RE.sub("", md.split("\n")[0], count=1)).lower()
    return "#" + _WS_RUN_RE.sub("-", title)


def _single_charter(agents: str, workflow: str, docs: str) -> str:
    """⑧=2 단일 헌장: AGENTS.md 머리 + 두 규칙(제목 한 단계 내림, 서로의 링크는 문서 안 앵커) + AGENTS.md 마지막 절(wiki-desk 조회)"""
    first = agents.find("\n## ")
    last = agents.rfind("\n## ")
    if first < 0:
        raise WikiDeskError("템플릿 AGENTS.md: ## 절이 없다")

    def links(md: str) -> str:
        return (md.replace("](workflow.md)", f"]({_title_anchor(workflow)})")
                .replace("](docs.md)", f"]({_title_anchor(docs)})"))

    return (agents[:first + 1] + _demote_headings(links(workflow)) + "\n" + _demote_headings(links(docs)) + "\n"
            + agents[last + 1:])


def _with_newline(s: str) -> str:
    return s if s == "" or s.endswith("\n") else f"{s}\n"


def _append_block(existing: str, block: str) -> str:
    return block if existing == "" else f"{_with_newline(existing)}\n{block}"


def _index_of(items: list[str], value: str, start: int = 0) -> int:
    """JS `Array.prototype.indexOf(value, start)`(음수 시작은 길이에서 센다)"""
    if start < 0:
        start = max(len(items) + start, 0)
    for i in range(start, len(items)):
        if items[i] == value:
            return i
    return -1


def _merge_gitignore(existing: str, generated: str, m: dict[str, str]) -> str:
    """.gitignore 혼합: 기존 파일 어디에도 없는 블록 규칙만 더한다(표식 블록이 있으면 그 끝 표식 앞에)."""
    have = set(_LINE_BREAK_RE.split(existing))
    wanted = [line for line in generated.split("\n")
              if line != "" and line != m["gitignore_start"] and line != m["gitignore_end"]]
    missing = [line for line in wanted if line not in have]
    if len(missing) == 0:
        return existing
    lines = existing.split("\n")
    start = _index_of(lines, m["gitignore_start"])
    end = _index_of(lines, m["gitignore_end"], start + 1)
    if start >= 0 and end > start:
        lines[end:end] = missing
        return "\n".join(lines)
    return _append_block(existing, "\n".join([m["gitignore_start"], *missing, m["gitignore_end"]]) + "\n")


def _merge_marked(existing: str, block: str, m: dict[str, str]) -> str | None:
    """AGENTS.md 혼합: 표식이 없으면 블록을 끝에 덧붙이고, 시작·끝 표식이 제 줄에 정확히 한 쌍(시작이 먼저)이면 그 블록을 새 블록으로 바꾼다.

    그 밖(시작만·끝만·여러 쌍·본문에 인용된 표식)은 어디까지가 블록인지 판정할 수 없으므로 None(혼합 불가)이다.
    """
    def own_lines(marker: str) -> int:
        return sum(1 for line in existing.split("\n") if (line[:-1] if line.endswith("\r") else line) == marker)

    starts = existing.count(m["block_start"])
    ends = existing.count(m["block_end"])
    if starts == 0 and ends == 0:
        return _append_block(existing, block)
    if starts != 1 or ends != 1 or own_lines(m["block_start"]) != 1 or own_lines(m["block_end"]) != 1:
        return None
    s = existing.find(m["block_start"])
    e = existing.find(m["block_end"])
    if e < s:
        return None
    tail = e + len(m["block_end"])
    if existing[tail:tail + 1] == "\r":
        tail += 1
    if existing[tail:tail + 1] == "\n":
        tail += 1
    return existing[:s] + block + existing[tail:]


def _merge_claude(existing: str, m: dict[str, str]) -> str:
    """CLAUDE.md 혼합: `@AGENTS.md` 줄이 이미 있으면 그대로, 없으면 표식 블록으로 그 한 줄을 덧붙인다."""
    if CLAUDE_REF in _LINE_BREAK_RE.split(existing):
        return existing
    return _append_block(existing, f"{m['block_start']}\n{CLAUDE_REF}\n{m['block_end']}\n")


# ───────────────────────── 디스크 상태 ─────────────────────────

def _package_version(dir_: str) -> str | None:
    """스킬 폴더의 버전: PY 설치본(src/cli.py가 있음)의 SKILL.md `metadata.version`. 다른 런타임·버전 없음은 None."""
    if not os.path.exists(os.path.join(dir_, RUNTIME_MARKER)):
        return None
    file = os.path.join(dir_, VERSION_FILE)
    if not os.path.exists(file):
        return None
    fm = split_frontmatter(decode_utf8(_read_bytes(file)))
    if fm["kind"] == "none":
        return None
    if fm["kind"] == "error":
        raise WikiDeskError(f"SKILL.md 형식 오류({file}): {fm['error']}")
    metadata = fm["data"].get("metadata")
    v = metadata.get("version") if isinstance(metadata, dict) else None
    return v if isinstance(v, str) else None


def _parent_skills(root: str, warnings: list[str]) -> list[str]:
    """루트의 부모부터 파일시스템 루트까지 조상마다 하네스 스킬 폴더에 같은 이름 스킬이 있는지 본다(가까운 조상 먼저)."""
    found: list[str] = []
    dir_ = os.path.dirname(root)
    while True:
        for rel in PARENT_SKILL_PATHS:
            p = os.path.join(dir_, rel)
            try:
                os.lstat(p)
            except (FileNotFoundError, NotADirectoryError):
                # 중간 조각이 파일이면 그 자리에 스킬이 있을 수 없다.
                continue
            except PermissionError as err:
                # 권한 때문에 못 보면 경고로 남긴다.
                if err.errno != errno.EACCES:
                    raise
                warnings.append(f"상위 경로를 확인할 수 없다(권한): {p}")
                continue
            found.append(p)
        up = os.path.dirname(dir_)
        if up == dir_:
            break
        dir_ = up
    return found


def _lstat_link(root: str, rel: str) -> os.stat_result | None:
    """링크 자리의 lstat(조상 경로는 심링크를 거부한다)"""
    parent = posixpath.dirname(rel) or "."
    base = canonical_root(root) if parent == "." else resolve_inside(root, parent)
    return _lstat(os.path.join(base, posix_basename(rel)))


def _inside(rel: str) -> bool:
    """`path.relative` 결과가 같은 자리이거나 그 아래인가"""
    return rel in ("", ".") or (not rel.startswith("..") and not os.path.isabs(rel))


def _holds_running_skill(abs_: str, st: os.stat_result) -> bool:
    """이 자리를 교체(overwrite)하면 실행 중인 스킬 폴더가 지워지는지. 실제 디렉터리가 실행 중인 스킬 폴더이거나 그 조상이면 참이다.

    심볼릭 링크와 파일은 그 자리 하나만 지우므로 거짓이다.
    """
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return False
    return _inside(os.path.relpath(os.path.realpath(SKILL_DIR, strict=True), os.path.realpath(abs_, strict=True)))


def _remove_entry(abs_: str) -> None:
    """교체할 자리 하나를 지운다: 실제 디렉터리는 그 폴더째, 심볼릭 링크·파일은 그 항목만(링크 대상은 건드리지 않는다)."""
    if stat.S_ISDIR(os.lstat(abs_).st_mode):
        shutil.rmtree(abs_)
    else:
        os.unlink(abs_)


def _copy_tree(src: str, dest: str) -> None:
    """정본 폴더 내용을 dest에 복사한다(제외 이름 생략, 심링크 거부, 실행 비트 보존)."""
    if _inside(os.path.relpath(dest, src)):
        raise WikiDeskError(f"복사 대상이 원본 안이다: {dest}")

    def walk(from_: str, to: str) -> None:
        os.makedirs(to, exist_ok=True)
        for e in readdir(from_):
            if e.name in COPY_EXCLUDES:
                continue
            a = os.path.join(from_, e.name)
            b = os.path.join(to, e.name)
            if e.is_symlink():
                raise WikiDeskError(f"스킬 폴더 안 심볼릭링크는 복사하지 않는다: {a}")
            if e.is_dir(follow_symlinks=False):
                walk(a, b)
            elif e.is_file(follow_symlinks=False):
                shutil.copyfile(a, b)
                os.chmod(b, os.stat(a).st_mode & 0o777)
            else:
                raise WikiDeskError(f"스킬 폴더 안 특수 파일: {a}")

    walk(src, dest)


def _stat(p: str) -> os.stat_result | None:
    """`fs.statSync(p, {throwIfNoEntry: false})`(심볼릭 링크를 따라간다, ENOENT·ENOTDIR이면 None)"""
    try:
        return os.stat(p)
    except (FileNotFoundError, NotADirectoryError):
        return None


def _git_state(root: str) -> str:
    """`.git`의 상태: "repo" | "link" | "unreadable" | "none".

    repo=자체 git 저장소, link=저장소가 아닌 곳을 가리키는 심볼릭 링크,
    unreadable=실제 `.git` 디렉터리의 `HEAD`를 따라갈 수 없음, none=그 밖(없음·`HEAD` 없는 `.git` 등).
    자체 저장소는 `.git`이 파일(worktree·submodule의 gitdir 포인터)이거나 `HEAD`가 있는 디렉터리다.
    설치 블록(`[ -f .git ] || [ -e .git/HEAD ]`)과 같게 심볼릭 링크는 따라가 판정하고,
    따라가다 난 시스템 오류(순환·권한·중간 경로가 파일 등)는 종류와 관계없이 저장소가 아니다.
    lstat으로는 있고 stat으로는 없는 `HEAD`(끊긴 링크)도 unreadable이다.
    다만 git과 같게 내용이 `refs/`로 시작하는 `HEAD` 링크는 따라가지 않고 저장소로 본다(unborn·packed-refs면 대상 ref 파일이 없다).
    빈 `.git`(sandbox가 읽기 전용으로 막아 둔 자리 등)은 저장소가 아니다.
    """
    git_dir = os.path.join(root, GIT_DIR)
    not_repo = "link" if _git_link(root) else "none"
    try:
        st = _stat(git_dir)
    except OSError:
        if not_repo == "link":
            return "link"
        raise
    if st is None:
        return not_repo
    if stat.S_ISREG(st.st_mode):
        return "repo"
    if not stat.S_ISDIR(st.st_mode):
        return not_repo
    head = os.path.join(git_dir, GIT_HEAD)
    unreadable = "link" if not_repo == "link" else "unreadable"
    try:
        lst = _lstat(head)
        if lst is None:
            return not_repo
        if stat.S_ISLNK(lst.st_mode) and os.readlink(head).startswith(GIT_HEAD_REF_PREFIX):
            return "repo"
        return "repo" if _stat(head) is not None else unreadable
    except OSError:
        return unreadable


def _git_link(root: str) -> bool:
    """`.git`이 심볼릭 링크인지(링크 대상에는 git init하지 않는다)"""
    st = _lstat(os.path.join(root, GIT_DIR))
    return st is not None and stat.S_ISLNK(st.st_mode)


def _git_runnable(root: str) -> bool:
    """git 실행 파일을 쓸 수 있는지(`git --version`, 쓰기 없음)"""
    try:
        r = subprocess.run(["git", "--version"], cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return r.returncode == 0


# ───────────────────────── 계획 ─────────────────────────

class _Built(TypedDict):
    plan: InitPlan
    files: list[FileEntry]
    wiki: bytes | None
    canonical: str


def _resolved(how: Resolution | None) -> Action:
    if how is None:
        return "conflict"
    if how == "abort":
        return "abort"
    if how == "keep":
        return "keep"
    return "overwrite"


def _build(root_arg: str, answers_file: str) -> _Built:
    root = canonical_root(root_arg)
    q = _read_json(_asset_path("questions.json"), "questions.json")
    c = q["constants"]
    m = c["markers"]
    a = _load_answers(answers_file)
    errors = _semantic_errors(a, c, root)
    if len(errors) > 0:
        raise WikiDeskError(f"응답 파일 조건 위반({answers_file}):\n- " + "\n- ".join(errors))
    ans = a["answers"]
    warnings: list[str] = []
    deferred: list[Deferred] = []
    # ⑨=2: 뺀 질문. 폴더 집합·입고·계약은 이 제외를 반영한 적용 결과로 계산한다.
    excluded = dict.fromkeys(ans["apply"]["exclude"] if ans["apply"]["choice"] == 2 else [])

    # ③ 문서 루트·④ 폴더
    docs_root = c["docs_root"] if ans["docs_root"]["choice"] in (1, 3) else ans["docs_root"]["path"]
    has_docs_root = ans["docs_root"]["choice"] != 3
    folders = (ans["doc_folders"]["folders"] if ans["doc_folders"]["choice"] == 4
               else _folder_list(ans["doc_folders"]["choice"], c["folders"]))
    on_disk = _existing_folders(root, docs_root) if has_docs_root else []
    # 응답대로라면 있을 폴더(응답 자체의 조건 검사용)
    answered_set = dict.fromkeys([*folders, *on_disk])
    # 적용 뒤 실제로 있을 폴더: ④를 빼면 이미 있는 폴더뿐
    made = [] if "doc_folders" in excluded else folders
    folder_set = dict.fromkeys([*made, *on_disk])
    # 입고 범위에서 뺄 example.md: ④가 만들거나 이미 있는 것
    examples = [rel for f, rel in ((f, f"{docs_root}/{f}/{c['example_file']}") for f in folder_set)
                if f in made or os.path.exists(os.path.join(root, rel))]

    # ⑤ 파일명 규칙
    fr = c["filename_rules"][num_to_str(ans["filename_rule"]["choice"])]
    filename_pattern = ans["filename_rule"]["pattern"] if ans["filename_rule"]["choice"] == 4 else fr["pattern"]
    filename_rule = render(fr["summary"], {"pattern": filename_pattern}, "filename_rules")

    # ⑦ 입고: 응답 자체의 조건은 제외 전 폴더로 검사하고, 계약은 적용 뒤 폴더로 만든다
    answered_ingest = _ingest_rules(ans, c, answered_set)
    if ans["wiki_ingest"]["choice"] in (1, 4) and len(answered_ingest) == 0:
        raise WikiDeskError(f"응답 파일 조건 위반({answers_file}):\n- answers.wiki_ingest: 입고할 폴더가 없다"
                            "(④에서 폴더를 만들거나 ⑦을 2·3으로)")
    for r in answered_ingest:
        if r["folder"] not in answered_set:
            raise WikiDeskError(f"응답 파일 조건 위반({answers_file}):\n- answers.wiki_ingest.rules: "
                                f"폴더 {r['folder']}가 ④에도 문서 루트에도 없다")
    ingest = _ingest_rules(ans, c, folder_set)
    s = c["ingest_summaries"]
    items = s["separator"].join(
        render(s["item"], {"docs_root": docs_root, "folder": x["folder"],
                           "authority_rank": num_to_str(x["authority_rank"])}, "ingest_summaries.item")
        for x in ingest)
    ingest_summary = render(s[num_to_str(ans["wiki_ingest"]["choice"])], {"items": items, "docs_root": docs_root},
                            "ingest_summaries")

    # 템플릿 값
    templates = c["templates"]
    exchange = (render(_read_asset(templates["exchange_section"]), {"docs_root": docs_root},
                       templates["exchange_section"])
                if all(f in folder_set for f in c["exchange_folders"]) else "")
    values: dict[str, str] = {
        "docs_root": docs_root, "skill_dir": c["skill_dir"], "cli": cli_command(c["skill_dir"]),
        "filename_rule": filename_rule, "ingest_summary": ingest_summary, "exchange_section": exchange,
    }

    def tpl(rel: str, extra: dict[str, str] | None = None) -> str:
        return render(_read_asset(rel), {**values, **(extra or {})}, rel)

    desired: list[Desired] = []

    def file(p: str, question: QuestionId, text: str, merge: Merge | None, reason: str | None = None) -> None:
        d: DesiredFile = {"kind": "file", "path": p, "question": question, "data": utf8(text), "merge": merge}
        if reason is not None:
            d["reason"] = reason
        desired.append(d)

    # ② 스킬 배치
    host_links = c["host_links"]
    layout = ans["skill_layout"]["choice"]
    hosts = [k for k, _ in js_items(host_links)] if layout == 1 else [] if layout == 3 else ans["skill_layout"]["hosts"]
    desired.append({"kind": "skill", "path": c["skill_dir"], "question": "skill_layout"})
    for link in dict.fromkeys(host_links[h] for h in hosts):
        desired.append({"kind": "link", "path": link, "question": "skill_layout"})

    # ③·④
    if has_docs_root:
        desired.append({"kind": "dir", "path": docs_root, "question": "docs_root"})
    for f in folders:
        known = f in c["folders"]["1"]
        text = (tpl(templates["example_md"].replace("<folder>", f, 1)) if known
                else tpl(templates["custom_example_md"], {"folder": f}))
        file(f"{docs_root}/{f}/{c['example_file']}", "doc_folders", text, None)

    # ⑥ git 정책
    git_choice = ans["git_policy"]["choice"]
    if git_choice != 3:
        gitignore_block = ("\n".join([m["gitignore_start"], *ans["git_policy"]["lines"], m["gitignore_end"]]) + "\n"
                           if git_choice == 4 else tpl(templates["gitignore"][num_to_str(git_choice)]))
        file(GITIGNORE, "git_policy", gitignore_block,
             functools.partial(_merge_gitignore, generated=gitignore_block, m=m))

    # ⑧ 헌장
    charter = templates["charter"]
    charter_choice = ans["charter"]["choice"]
    charter_files = ([k for k, _ in js_items(charter)] if charter_choice == 1
                     else [AGENTS, CLAUDE] if charter_choice == 2 else [] if charter_choice == 3
                     else ans["charter"]["files"])
    for rel in charter_files:
        text = tpl(charter[rel])
        merge: Merge | None = None
        reason: str | None = None
        if rel == AGENTS:
            if charter_choice == 2:
                text = _single_charter(text, tpl(charter["rules/workflow.md"]), tpl(charter["rules/docs.md"]))
            block = (f"{m['block_start']}\n{text}{m['block_end']}\n" if charter_choice == 2
                     else tpl(templates["agents_merge_block"]))
            merge = functools.partial(_merge_marked, block=block, m=m)
        elif rel == CLAUDE:
            merge = functools.partial(_merge_claude, m=m)
            reason = f"{CLAUDE}가 {CLAUDE_REF}만이 아니다"
        file(rel, "charter", text, merge, reason)

    # ⑨=2: 뺀 질문의 생성 항목을 계획에서 지운다
    for id_ in excluded:
        deferred.append({"question": id_, "choice": ans[id_]["choice"], "note": "적용에서 뺐다"})
    kept = [d for d in desired if d["question"] not in excluded]

    # 디스크와 대조
    resolutions = a.get("conflicts", {})
    conflicts: list[Conflict] = []

    def conflict(p: str, reason: str, allowed: list[Resolution], stale: Resolution | None = None) -> Resolution | None:
        """stale: 응답이 이 처리를 골랐어도 지금 디스크로는 할 수 없으면(혼합 불가 파일의 merge) 오류 대신 미정으로 두고 다시 묻는다"""
        asked = resolutions[p] if p in resolutions else None
        how = None if asked == stale else asked
        if how is not None and how not in allowed:
            raise WikiDeskError(f"응답 파일 조건 위반({answers_file}):\n- conflicts.{p}: {how}는 이 충돌에 쓸 수 없다"
                                f"(허용: {', '.join(allowed)})")
        conflicts.append({"path": p, "reason": reason, "allowed": allowed, "resolution": how})
        return how

    running_version = _package_version(SKILL_DIR)
    canonical = os.path.join(root, c["skill_dir"])
    files: list[FileEntry] = []
    create: list[CreateItem] = []
    links: list[LinkItem] = []
    for d in kept:
        if d["kind"] == "file":
            abs_ = resolve_inside(root, d["path"])
            st = _lstat(abs_)
            action: Action = "create"
            data: bytes | None = d["data"]
            if st is not None:
                if not stat.S_ISREG(st.st_mode):
                    raise WikiDeskError(f"생성할 파일 자리에 파일이 아닌 것이 있다: {d['path']}")
                existing = _read_bytes(abs_)
                if existing == d["data"]:
                    action = "unchanged"
                else:
                    merged = None if d["merge"] is None else d["merge"](decode_utf8(existing))
                    unmergeable = d["merge"] is not None and merged is None
                    reason = d.get("reason", "기존 파일이 생성할 내용과 다르다")
                    how = (conflict(d["path"], f"{reason}; {MARKER_MISMATCH}", ["overwrite", "keep", "abort"], "merge")
                           if unmergeable else
                           conflict(d["path"], reason, ["overwrite", "keep", "abort"] if merged is None
                                    else ["overwrite", "merge", "keep", "abort"]))
                    if how == "merge":
                        merged_bytes = utf8(merged)
                        action = "unchanged" if merged_bytes == existing else "merge"
                        data = merged_bytes
                    else:
                        action = _resolved(how)
            item: CreateItem = {"path": d["path"], "kind": "file", "action": action, "question": d["question"]}
            create.append(item)
            files.append({"item": item, "data": data})
        elif d["kind"] == "dir":
            st = _lstat(resolve_inside(root, d["path"]))
            if st is not None and not stat.S_ISDIR(st.st_mode):
                raise WikiDeskError(f"문서 루트 자리에 디렉터리가 아닌 것이 있다: {d['path']}")
            create.append({"path": d["path"], "kind": "dir", "action": "create" if st is None else "unchanged",
                           "question": d["question"]})
        elif d["kind"] == "skill":
            st = _lstat_link(root, d["path"])
            action = "create"
            if st is not None:
                same = (os.path.exists(canonical)
                        and os.path.realpath(canonical, strict=True) == os.path.realpath(SKILL_DIR, strict=True))
                version = (_package_version(canonical) if stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode)
                           else None)
                if same or (version is not None and version == running_version):
                    action = "unchanged"
                else:
                    allowed: list[Resolution] = (["keep", "abort"] if _holds_running_skill(canonical, st)
                                                 else ["overwrite", "keep", "abort"])
                    shown = version if version is not None else "버전 불명"
                    running = running_version if running_version is not None else "버전 불명"
                    action = _resolved(conflict(d["path"], f"정본 자리에 다른 버전의 스킬이 있다: {shown} (실행 중 {running})",
                                                allowed))
            else:
                # 복사 대상이 실행 중인 스킬 폴더 안이면 적용 도중이 아니라 계획에서 멈춘다
                inside = os.path.relpath(canonical, os.path.realpath(SKILL_DIR, strict=True))
                if not inside.startswith("..") and not os.path.isabs(inside):
                    raise WikiDeskError(f"프로젝트 루트가 실행 중인 스킬 폴더 안이다: {root}")
            create.append({"path": d["path"], "kind": "skill", "action": action, "question": d["question"]})
        else:
            st = _lstat_link(root, d["path"])
            abs_ = os.path.join(root, d["path"])
            action = "create"
            mode: Literal["symlink", "copy"] | None = None
            if st is not None and stat.S_ISLNK(st.st_mode):
                target = os.path.abspath(os.path.join(os.path.dirname(abs_), os.readlink(abs_)))
                if target == canonical:
                    action = "unchanged"
                    mode = "symlink"
                else:
                    action = _resolved(conflict(d["path"], f"링크가 정본이 아닌 곳을 가리킨다: {os.readlink(abs_)}",
                                                ["overwrite", "keep", "abort"]))
            elif st is not None and stat.S_ISDIR(st.st_mode):
                version = _package_version(abs_)
                if version is not None and version == running_version:
                    action = "unchanged"
                    mode = "copy"
                else:
                    allowed = ["keep", "abort"] if _holds_running_skill(abs_, st) else ["overwrite", "keep", "abort"]
                    action = _resolved(conflict(d["path"], "링크 자리에 다른 버전의 스킬 폴더가 있다", allowed))
            elif st is not None:
                action = _resolved(conflict(d["path"], "링크 자리에 파일이 있다", ["overwrite", "keep", "abort"]))
            links.append({"path": d["path"], "target": c["skill_dir"], "action": action, "mode": mode,
                          "question": d["question"]})

    # ⑦ 위키 계약: 원문 루트가 적용 뒤에도 없으면(⑨=2로 ③·④를 뺀 결과) 쓸 수 없는 위키이므로 만들지 않고 막는다
    contract: ContractPlan | None = None
    wiki: bytes | None = None
    wants_wiki = ans["wiki_ingest"]["choice"] != 3 and "wiki_ingest" not in excluded

    def will_exist(rel: str) -> bool:
        """적용 뒤 이 상대경로 디렉터리가 있는지: 이미 있거나, 계획에 남은 디렉터리·그 아래 파일로 생긴다"""
        st = _lstat(resolve_inside(root, rel))
        if st is not None and stat.S_ISDIR(st.st_mode):
            return True
        return any((d["kind"] == "dir" and d["path"] == rel)
                   or (d["kind"] == "file" and d["path"] != rel and is_below(d["path"], rel)) for d in kept)

    def source_roots(rules: list[Authority]) -> list[str]:
        return [docs_root] if ans["wiki_ingest"]["choice"] == 2 else [f"{docs_root}/{x['folder']}" for x in rules]

    # ⑦=1에서 적용 뒤 남는 입고 폴더가 없으면 응답이 원한 루트를 그대로 없는 루트로 보고한다
    missing_roots = ([r for r in source_roots(ingest if len(ingest) > 0 else answered_ingest) if not will_exist(r)]
                     if wants_wiki else [])
    if len(missing_roots) > 0:
        warnings.append(f"⑨=2 exclude({', '.join(excluded)})로 위키 원문 루트가 생기지 않는다: "
                        f"{', '.join(missing_roots)} — exclude를 줄이거나 ⑦을 3으로 하거나 wiki_ingest도 뺀다")
    elif wants_wiki:
        project_name = a["project_name"] if "project_name" in a else os.path.basename(root)
        contract_data = _contract_bytes(a, c, project_name, docs_root, ingest, examples, filename_pattern)
        parsed = parse_json(decode_utf8(contract_data))
        rel = f"{c['wiki_dir']}/{CONTRACT_FILE}"
        present = [dir_ for dir_ in WIKI_DIRS if _lstat(resolve_inside(root, dir_)) is not None]
        action = "create"
        if len(present) > 0:
            existing_path = resolve_inside(root, rel)
            existing_st = _lstat(existing_path)
            same = (len(present) == 1 and present[0] == c["wiki_dir"]
                    and existing_st is not None and stat.S_ISREG(existing_st.st_mode)
                    and _read_bytes(existing_path) == contract_data)
            action = "unchanged" if same else _resolved(
                conflict(", ".join(present), "위키 폴더가 이미 있고 계약이 다르다", ["keep", "abort"]))
        contract = {"path": rel, "action": action, "source_roots": parsed["source_roots"],
                    "authority_rules": parsed["authority_rules"]}
        if action == "create":
            wiki = contract_data

    # ① 루트·git
    parents = _parent_skills(root, warnings)
    for p in parents:
        warnings.append(f"상위 폴더에 같은 이름의 스킬이 있다(이 프로젝트는 쓰지 않는다): {p}")
    git = _git_state(root)
    has_git = git == "repo"
    root_choice = ans["root"]["choice"]
    wants_git_init = root_choice == 1 and not has_git and "root" not in excluded
    # 링크 .git에 git init하면 링크 대상이 바뀌고, HEAD를 따라갈 수 없는 .git은 손상됐을 수 있으므로 하지 않고 막는다
    git_unsafe = wants_git_init and git in ("link", "unreadable")
    git_init = wants_git_init and not git_unsafe
    if root_choice in (2, 3) and not has_git:
        warnings.append("자체 git 저장소가 아니다(git init을 하지 않았다)")
    if git_unsafe:
        warnings.append(GIT_LINK if git == "link" else GIT_HEAD_UNREADABLE)
    git_missing = git_init and not _git_runnable(root)
    if git_missing:
        warnings.append(GIT_UNAVAILABLE)
    if root_choice == 4:
        deferred.append({"question": "root", "choice": 4, "note": ans["root"]["note"]})
    if ans["apply"]["choice"] == 3:
        deferred.append({"question": "apply", "choice": 3})
    if ans["apply"]["choice"] == 4:
        deferred.append({"question": "apply", "choice": 4, "note": ans["apply"]["note"]})

    def by_path(x: CreateItem | LinkItem | Conflict) -> bytes:
        return utf16_key(x["path"])

    create.sort(key=by_path)
    links.sort(key=by_path)
    conflicts.sort(key=by_path)

    def changes(act: Action) -> bool:
        return act in _CHANGES

    writes = (sum(1 for x in create if changes(x["action"])) + sum(1 for x in links if changes(x["action"]))
              + (1 if git_init else 0) + (1 if contract is not None and changes(contract["action"]) else 0))
    blocked = ("abort" if any(x["resolution"] == "abort" for x in conflicts)
               else "source-roots" if len(missing_roots) > 0
               else "conflicts" if any(x["resolution"] is None for x in conflicts)
               else "git-init" if git_missing or git_unsafe
               else "apply-choice" if ans["apply"]["choice"] in (3, 4) else None)
    ic = ans["initial_commit"]
    initial_commit: InitialCommit = {"choice": ic["choice"]}
    if "note" in ic:
        initial_commit["note"] = ic["note"]
    initial_commit["performed_by"] = "agent"

    return {
        "plan": {
            "applied": False, "root": root, "answers": answers_file, "create": create, "link": links,
            "conflicts": conflicts, "parent_skills": parents, "git_init": git_init, "contract": contract,
            "deferred": deferred, "warnings": warnings, "initial_commit": initial_commit,
            "writes": writes, "blocked": blocked,
        },
        "files": files, "wiki": wiki, "canonical": canonical,
    }


# ───────────────────────── 적용 ─────────────────────────

def _default_symlink(target: str, link_path: str) -> None:
    os.symlink(target, link_path, target_is_directory=True)


def _system_error_code(err: BaseException) -> str | None:
    """fs·프로세스 시스템 오류(errno가 있는 오류)의 코드. 그 밖의 오류는 None."""
    if isinstance(err, OSError) and isinstance(err.errno, int):
        return errno.errorcode.get(err.errno)
    return None


def _present(abs_: str) -> bool:
    return _lstat(abs_) is not None


class _ApplyJournal:
    """적용 일지(단일 writer 전제): 쓰기 전에 되돌리는 법을 적어 두고, 실패하면 거꾸로 모두 되돌린다.

    새로 생기는 자리는 지우고, 덮어쓴 파일은 원래 바이트·mode로 다시 쓰고, 교체할 자리는 지우지 않고 옆으로 옮겨 두었다가 제자리로 돌린다.
    """

    def __init__(self, root: str) -> None:
        self._root = root
        self._undo: list[Callable[[], None]] = []
        self._aside: list[str] = []

    def created(self, abs_: str) -> None:
        """abs_는 이번 적용이 새로 만든 자리다: 되돌릴 때 지운다(폴더면 그 아래째)."""
        def undo() -> None:
            if _present(abs_):
                _remove_entry(abs_)

        self._undo.append(undo)

    def claim(self, rel: str) -> None:
        """rel 자신과 조상 중 아직 없는 가장 위 자리를 새로 만들 자리로 적는다. 모두 있으면 적지 않는다."""
        parts = rel.split("/")
        for i in range(1, len(parts) + 1):
            abs_ = os.path.join(self._root, *parts[:i])
            if not _present(abs_):
                self.created(abs_)
                return

    def keep_file(self, rel: str) -> None:
        """기존 파일을 다른 바이트로 쓰기 전에: 되돌릴 때 원래 바이트·mode로 다시 쓴다."""
        data = read_regular(self._root, rel)
        mode = os.lstat(resolve_inside(self._root, rel)).st_mode & PERMISSION_BITS

        def undo() -> None:
            tx = Transaction(self._root, [rel])
            tx.apply(tx.plan([{"rel": rel, "data": data, "mode": mode}]))

        self._undo.append(undo)

    def set_aside(self, abs_: str) -> None:
        """교체할 자리를 같은 폴더의 임시 이름으로 옮긴다. 되돌릴 때 새로 놓인 것을 지우고 제자리로 돌리며, 적용이 끝나면 지운다."""
        aside = os.path.join(os.path.dirname(abs_), ASIDE_PREFIX + secrets.token_hex(ASIDE_RANDOM_BYTES))
        os.rename(abs_, aside)
        self._aside.append(aside)

        def undo() -> None:
            if _present(abs_):
                _remove_entry(abs_)
            os.rename(aside, abs_)

        self._undo.append(undo)

    def rollback(self, cause: BaseException) -> None:
        """적어 둔 되돌리기를 거꾸로 모두 실행한다. 실패한 되돌리기가 있으면 끝까지 한 뒤 남은 문제를 오류로 낸다."""
        errors: list[str] = []
        for undo in reversed(self._undo):
            try:
                undo()
            except Exception as err:  # 하나가 실패해도 남은 되돌리기를 끝까지 한다(TS와 같게 모든 오류)
                errors.append(str(err))
        if errors:
            raise WikiDeskError(f"적용 되돌리기 불완전: {'; '.join(errors)}") from cause

    def commit(self) -> list[str]:
        """적용이 끝났다: 옮겨 둔 자리를 모두 지운다.

        쓰기는 이미 끝났으므로 지우지 못해도 되돌리지 않고, 남은 자리를 `경로 (사유)`로 돌려준다.
        """
        left: list[str] = []
        for aside in self._aside:
            try:
                _remove_entry(aside)
            except Exception as err:  # 남은 자리는 경고로 알리고 나머지도 지운다
                left.append(f"{aside} ({_system_error_code(err) or str(err)})")
        return left


# _git_init 결과: failed=git init 실패(다른 쓰기 없음), exact=되돌리면 .git이 원래대로, partial=기존 .git 안의 변경은 되돌리지 못함
GitInitResult = Literal["failed", "exact", "partial"]


def _git_init(root: str, journal: _ApplyJournal, warnings: list[str]) -> GitInitResult:
    """적용의 첫 쓰기 `git init -q`(계획이 링크 `.git`은 막았으므로 `.git`은 없거나 실제 디렉터리다).

    실패하면 경고를 더하고 "failed"다. 다른 쓰기는 하지 않고, 이번 실행 전에 없던 `.git`이 생겼으면 지운다.
    이번 실행 전부터 있던 `.git`(HEAD 없는)은 손대지 않는다.
    성공하면 되돌리기를 일지에 적는다: 새 `.git`은 통째로, 기존 `.git`은 그 안에 새로 생긴 항목만.
    기존 `.git`이 비어 있지 않았으면 그 안의 기존 항목을 git init이 바꾼 것은 되돌리지 못하므로 "partial"이다.
    """
    git_dir = os.path.join(root, GIT_DIR)
    st = _lstat(git_dir)
    before = set(os.listdir(git_dir)) if st is not None and stat.S_ISDIR(st.st_mode) else None
    try:
        r = subprocess.run(["git", "init", "-q"], cwd=root, stdin=subprocess.DEVNULL, capture_output=True)
    except OSError:
        warnings.append(GIT_UNAVAILABLE)
        return "failed"
    if r.returncode != 0:
        warnings.append(_git_init_failed(r.returncode, trim(decode_utf8(r.stderr))))
        if st is not None:
            warnings.append(GIT_KEPT)
        elif _present(git_dir):
            try:
                _remove_entry(git_dir)
                warnings.append(GIT_REMOVED)
            except OSError as err:
                warnings.append(_git_leftover(_system_error_code(err) or str(err)))
        return "failed"
    if st is None:
        journal.created(git_dir)
        return "exact"
    if before is None:
        return "partial"
    for name in os.listdir(git_dir):
        if name not in before:
            journal.created(os.path.join(git_dir, name))
    return "exact" if len(before) == 0 else "partial"


def _apply_plan(b: _Built, now: str, symlink: Symlink | None) -> Literal["git-init", "apply-failed"] | None:
    """계획대로 쓴다. git init이 실패하면 다른 쓰기 없이 "git-init", 그 뒤 쓰기가 시스템 오류로 실패하면 쓴 것을 되돌리고 "apply-failed".

    둘 다 사유를 warnings에 더한다. 시스템 오류가 아닌 실패는 되돌린 뒤 그대로 던진다.
    성공하면 None이다. 옮겨 둔 옛 자리를 지우지 못했으면 그 경로를 warnings에 더하고 그래도 성공이다.
    """
    plan = b["plan"]
    root = plan["root"]
    journal = _ApplyJournal(root)
    git: GitInitResult = _git_init(root, journal, plan["warnings"]) if plan["git_init"] else "exact"
    if git == "failed":
        return "git-init"
    modes: list[tuple[LinkItem, Literal["symlink", "copy"]]] = []
    label = ""
    try:
        for d in plan["create"]:
            if d["kind"] == "dir" and d["action"] == "create":
                label = d["path"]
                journal.claim(d["path"])
                os.makedirs(resolve_inside(root, d["path"]), exist_ok=True)
        for f in b["files"]:
            item, data = f["item"], f["data"]
            if data is None or item["action"] not in _CHANGES:
                continue
            label = item["path"]
            if item["action"] == "create":
                journal.claim(item["path"])
            else:
                journal.keep_file(item["path"])
            tx = Transaction(root, [item["path"]])
            write: Write = {"rel": item["path"], "data": data}
            tx.apply(tx.plan([write]))
        skill = next((x for x in plan["create"] if x["kind"] == "skill"), None)
        if skill is not None and skill["action"] in ("create", "overwrite"):
            label = skill["path"]
            if skill["action"] == "overwrite":
                journal.set_aside(b["canonical"])
            else:
                journal.claim(skill["path"])
            _copy_tree(SKILL_DIR, b["canonical"])
        make_link = symlink if symlink is not None else _default_symlink
        for link in plan["link"]:
            if link["action"] not in ("create", "overwrite"):
                continue
            label = link["path"]
            abs_ = os.path.join(root, link["path"])
            journal.claim(link["path"])
            os.makedirs(os.path.dirname(abs_), exist_ok=True)
            if link["action"] == "overwrite":
                journal.set_aside(abs_)
            try:
                make_link(os.path.relpath(b["canonical"], os.path.dirname(abs_)), abs_)
                modes.append((link, "symlink"))
            except OSError as err:
                if err.errno not in SYMLINK_FALLBACK_CODES:
                    raise
                _copy_tree(b["canonical"], abs_)
                modes.append((link, "copy"))
        if b["wiki"] is not None:
            label = posixpath.dirname(plan["contract"]["path"])
            journal.claim(label)
            init_wiki_bytes(root, b["wiki"], "init --answers 합성 계약", apply=True, now=now)
    except Exception as err:
        journal.rollback(err)
        code = _system_error_code(err)
        if code is None:
            raise
        plan["warnings"].append(_apply_failed(label, code, git == "exact"))
        return "apply-failed"
    for entry in journal.commit():
        plan["warnings"].append(_aside_left(entry))
    for link, mode in modes:
        link["mode"] = mode
    return None


def init_from_answers(root: str, answers_file: str, *, apply: bool, now: str,
                      symlink: Symlink | None = None) -> InitPlan:
    """응답 파일로 초기화 계획을 세우고, apply이고 막힘(blocked)이 없으면 적용한다.

    막힘이 있으면 아무것도 쓰지 않고 계획만 돌려준다(applied=False). 적용 중 git init이 실패하면 blocked="git-init"(다른 쓰기 없음),
    다른 쓰기가 시스템 오류로 실패하면 쓴 것을 되돌리고 blocked="apply-failed"다. CLI는 --apply인데 막히면 exit 1.
    symlink는 테스트 주입용 심볼릭링크 생성 함수(기본 os.symlink 디렉터리 링크)다.
    """
    built = _build(root, answers_file)
    if apply and built["plan"]["blocked"] is None:
        failed = _apply_plan(built, now, symlink)
        if failed is None:
            built["plan"]["applied"] = True
        else:
            built["plan"]["blocked"] = failed
    return built["plan"]
