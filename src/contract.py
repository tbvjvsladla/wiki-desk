"""프로젝트 계약(`<wiki_dir>/contract.json`) 탐색·검증, 권위 분류, 원문 목록.

기본값을 채우지 않는다 — 누락·위반은 호출자가 고칠 외부 입력 오류로 예외를 낸다.
TS `src/contract.ts`의 이식.
"""
from __future__ import annotations

import copy
import errno
import os
import re
import stat
import subprocess
from typing import TypedDict

from fs_safety import canonical_root, is_below, is_safe_relative, read_regular, resolve_inside
from glossary import GLOSSARY_FILE
from jscompat import (JS_DOT, compile_js_regex, decode_utf8, has_duplicates, is_finite, is_integer,
                      js_items, parse_json, posix_basename, posix_extname, readdir, stringify, strict_equal,
                      trim, utf16_key)
from mapping import FILENAME_GROUPS, build_alias_map
from types_ import AuthorityClass, Contract, WikiDeskError

# types_ `Contract.wiki_dir` 리터럴과 동일. 서로 교정하지 않는다.
WIKI_DIRS = ("__llm-wiki", "__llm_wiki")
CONTRACT_FILE = "contract.json"
# 위키 루트에 놓이는 고정 파일명. layout 디렉터리 이름(첫 segment)으로 쓸 수 없다.
RESERVED_WIKI_FILES = frozenset([CONTRACT_FILE, "index.md", "log.md", ".gitignore", "receipt.json", GLOSSARY_FILE])
_LAYOUT_KEYS = ("cards_dir", "cache_dir", "archive_dir")
_SCHEMA_VERSION = 1
_COPY_POLICY = "path_reference"
# 원 스키마 source_suffixes 패턴
_SUFFIX_PATTERN = re.compile(r"^\.[A-Za-z0-9]+\Z")
# BM25 길이 정규화 계수 상한(정의상 0~1)
_BM25_B_MAX = 1
# 원 wiki_runtime `_BLOCKED_PARTS`: 제어·생성·비밀 디렉터리명(대소문자 무시). 본문을 열지 않는다.
_BLOCKED_PARTS = frozenset([".git", ".wiki-desk", ".agents", ".claude", ".hermes", ".codex", ".ssh",
                            ".aws", "__pycache__", ".pytest_cache", ".cache", ".venv", "venv", "node_modules",
                            "secret", "secrets", "generated", "build", "dist"])
# 원 wiki_runtime 비밀 파일명·확장자
_SECRET_NAMES = frozenset(["credentials", "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml"])
_SECRET_SUFFIXES = frozenset([".pem", ".key", ".p12", ".pfx", ".keystore"])
_ENV_FILE = ".env"
_GIT_MAX_OUTPUT_BYTES = 16 * 1024 * 1024

# 계약 필수 키(직렬화 순서이기도 하다 — init이 합성한 계약이 이 순서로 쓰인다)
REQUIRED = ("schema_version", "project_name", "wiki_dir", "source_roots", "excluded_roots",
            "source_suffixes", "authority_rules", "fallback", "copy_policy", "frontmatter_aliases",
            "filename_pattern", "layout", "search")
_FIELD_BOOST_KEYS = ("title", "heading", "meta", "body")
_POSITIVE_REALS = ("bm25_k1", "bm25_b", "authority_weight")
_POSITIVE_INTEGERS = ("span_max_lines", "result_limit", "spans_per_result")


class SearchKeySpec(TypedDict):
    kind: str  # "count" | "flag"
    example: object


# 3.2.0에 더한 search 필수 키와 안내용 예시 값(assets/project-contract.example.json과 같은 값).
# 검증기는 기본값을 채우지 않는다 — 빠지면 넣을 키·값을 알려 주고 멈춘다(이전 버전 계약의 업그레이드 경로).
SEARCH_V32_KEYS: dict[str, SearchKeySpec] = {
    "match_lines_max": {"kind": "count", "example": 20},
    "related_max": {"kind": "count", "example": 5},
    "span_group_coverage": {"kind": "flag", "example": True},
}
_UPGRADE_HINT = "업그레이드 절차는 references/upgrade.md"
# 계약 객체에 없는 키를 가리키는 값(TS의 undefined)
_UNDEFINED = object()
_NAMED_GROUP_RE = re.compile(r"\(\?<([A-Za-z_][A-Za-z0-9_]*)>")


def _get(obj: dict, key: str) -> object:
    """`obj[key]`: 없는 키는 _UNDEFINED."""
    return obj.get(key, _UNDEFINED)


def _fail(label: str, why: str) -> WikiDeskError:
    return WikiDeskError(f"계약 {label}: {why}")


def _non_empty_string(v: object, label: str) -> str:
    if not isinstance(v, str) or trim(v) == "":
        raise _fail(label, "비어 있지 않은 문자열 필요")
    return v


def _relative_path(v: object, label: str) -> str:
    """프로젝트 상대 canonical 경로(스키마 relativePath): safe_relative + ':' 금지 + 양끝 공백 금지"""
    if not is_safe_relative(v) or v != trim(v) or ":" in v:
        shown = "undefined" if v is _UNDEFINED else stringify(v)
        raise _fail(label, f"안전하지 않은 상대경로 {shown}")
    return v


def _unique_list(v: object, label: str, min_items: int) -> list:
    if not isinstance(v, list) or len(v) < min_items:
        raise _fail(label, "비어 있지 않은 목록 필요" if min_items > 0 else "목록 필요")
    if has_duplicates(v):
        raise _fail(label, "중복 항목")
    return v


def _has_blocked_part(rel: str) -> bool:
    return any(p.lower() in _BLOCKED_PARTS for p in rel.split("/"))


def _authority_class(v: object, label: str, with_pattern: bool) -> None:
    if not isinstance(v, dict):
        raise _fail(label, "객체 필요")
    # glob도 프로젝트 상대경로 규칙을 그대로 따른다('*'는 segment 안의 일반 문자)
    if with_pattern:
        _relative_path(_get(v, "pattern"), f"{label}.pattern")
    _non_empty_string(_get(v, "document_type"), f"{label}.document_type")
    _non_empty_string(_get(v, "role"), f"{label}.role")
    if not is_integer(_get(v, "authority_rank")):
        raise _fail(f"{label}.authority_rank", "정수 필요")


def _positive_finite(v: object, label: str) -> float:
    if not is_finite(v) or v <= 0:
        raise _fail(label, "유한한 양수 필요")
    return v


def validate_contract(raw: object) -> Contract:
    if not isinstance(raw, dict):
        raise WikiDeskError("계약은 JSON 객체여야 한다")
    for key in REQUIRED:
        if key not in raw:
            raise _fail(key, "필수 필드 누락")

    if not strict_equal(raw["schema_version"], _SCHEMA_VERSION):
        raise _fail("schema_version", f"정수 {_SCHEMA_VERSION}만 지원")
    _non_empty_string(raw["project_name"], "project_name")
    wiki = raw["wiki_dir"]
    if not (isinstance(wiki, str) and wiki in WIKI_DIRS):
        raise _fail("wiki_dir", f"{' | '.join(WIKI_DIRS)} 중 하나")
    if not strict_equal(raw["copy_policy"], _COPY_POLICY):
        raise _fail("copy_policy", f"{_COPY_POLICY}만 지원")
    if "respect_gitignore" in raw and not isinstance(raw["respect_gitignore"], bool):
        raise _fail("respect_gitignore", "boolean 필요")

    for root in _unique_list(raw["source_roots"], "source_roots", 1):
        if root != ".":
            _relative_path(root, "source_roots")
        if root != "." and (is_below(root, wiki) or _has_blocked_part(root)):
            raise _fail("source_roots", f"위키·제어·생성·비밀 경로는 원문 root가 될 수 없다: {root}")
    for root in _unique_list(raw["excluded_roots"], "excluded_roots", 0):
        _relative_path(root, "excluded_roots")

    suffixes = _unique_list(raw["source_suffixes"], "source_suffixes", 1)
    if any(not isinstance(s, str) or _SUFFIX_PATTERN.search(s) is None for s in suffixes):
        raise _fail("source_suffixes", '".md" 형식 필요')
    if len({s.lower() for s in suffixes}) != len(suffixes):
        raise _fail("source_suffixes", "대소문자만 다른 중복")

    rules = raw["authority_rules"]
    if not isinstance(rules, list):
        raise _fail("authority_rules", "순서 있는 목록 필요")
    for i, rule in enumerate(rules):
        _authority_class(rule, f"authority_rules[{i}]", True)
    _authority_class(raw["fallback"], "fallback", False)

    aliases = raw["frontmatter_aliases"]
    if not isinstance(aliases, dict):
        raise _fail("frontmatter_aliases", "객체 필요")
    for key, names in js_items(aliases):
        if not isinstance(names, list) or any(not isinstance(x, str) or trim(x) == "" for x in names):
            raise _fail(f"frontmatter_aliases.{key}", "비어 있지 않은 문자열 목록 필요")
    try:
        build_alias_map(aliases)  # 중복 별칭을 로드 시점에 거부
    except WikiDeskError as err:
        # 외부 입력 오류에 필드명을 붙여 다시 던진다(삼키지 않음).
        raise WikiDeskError(f"계약 frontmatter_aliases: {err}") from err

    pattern = _non_empty_string(raw["filename_pattern"], "filename_pattern")
    try:
        compile_js_regex(pattern)
    except re.error as err:
        # 외부 입력 오류에 필드명을 붙여 다시 던진다(삼키지 않음).
        raise WikiDeskError(f"계약 filename_pattern: 정규식 오류 — {err}") from err
    groups = {m.group(1) for m in _NAMED_GROUP_RE.finditer(pattern)}
    missing_groups = [g for g in FILENAME_GROUPS if g not in groups]
    if missing_groups:
        raise _fail("filename_pattern", f"named group 필요: {', '.join(missing_groups)}")

    layout = raw["layout"]
    if not isinstance(layout, dict):
        raise _fail("layout", "객체 필요")
    dirs = []
    for key in _LAYOUT_KEYS:
        directory = _relative_path(_get(layout, key), f"layout.{key}")
        head = directory.split("/")[0]
        # 대소문자를 구분하지 않는 파일시스템(macOS·NTFS)에서도 같은 이름이 되지 않도록 소문자로 비교
        if any(r.lower() == head.lower() for r in RESERVED_WIKI_FILES):
            raise _fail(f"layout.{key}", f"예약 파일명 {head}와 같은 이름")
        dirs.append({"key": key, "dir": directory.lower(), "shown": directory})
    # 카드·캐시·보관 영역은 서로 독립이어야 한다(한쪽 정리가 다른 쪽을 지우지 않도록)
    for i, a in enumerate(dirs):
        for b in dirs[i + 1:]:
            if is_below(a["dir"], b["dir"]) or is_below(b["dir"], a["dir"]):
                raise _fail("layout", f"{a['key']}({a['shown']})와 {b['key']}({b['shown']})가 겹친다(대소문자 무시)")

    search = raw["search"]
    if not isinstance(search, dict):
        raise _fail("search", "객체 필요")
    for key in _POSITIVE_REALS:
        _positive_finite(_get(search, key), f"search.{key}")
    if search["bm25_b"] > _BM25_B_MAX:
        raise _fail("search.bm25_b", f"{_BM25_B_MAX} 이하 필요")
    for key in _POSITIVE_INTEGERS:
        if not is_integer(_positive_finite(_get(search, key), f"search.{key}")):
            raise _fail(f"search.{key}", "양의 정수 필요")
    for key, spec in SEARCH_V32_KEYS.items():
        if key not in search:
            raise _fail(f"search.{key}",
                        f'필수 필드 누락 — 예: "{key}": {stringify(spec["example"])} ({_UPGRADE_HINT})')
        v = search[key]
        if spec["kind"] == "count" and not (is_integer(v) and v >= 0):
            raise _fail(f"search.{key}", "0 이상 정수 필요")
        if spec["kind"] == "flag" and not isinstance(v, bool):
            raise _fail(f"search.{key}", "true/false 필요")
    boost = _get(search, "field_boost")
    if not isinstance(boost, dict):
        raise _fail("search.field_boost", "객체 필요")
    for key in _FIELD_BOOST_KEYS:
        _positive_finite(_get(boost, key), f"search.field_boost.{key}")

    # 알 수 없는 확장 키 포함 전체 보존, 호출자 원본과 분리.
    return copy.deepcopy(raw)


class FoundContract(TypedDict):
    wikiDir: str
    contract: Contract


def find_contract(root: str) -> FoundContract:
    """`<root>/__llm-wiki|__llm_wiki/contract.json` 중 정확히 하나. wikiDir은 루트 상대 폴더명."""
    present = [d for d in WIKI_DIRS if _lexists(resolve_inside(root, f"{d}/{CONTRACT_FILE}"))]
    if len(present) != 1:
        raise WikiDeskError(f"계약 파일은 정확히 하나여야 한다({', '.join(WIKI_DIRS)}): 발견 {len(present)}개")
    wiki_dir = present[0]
    contract = validate_contract(parse_json(decode_utf8(read_regular(root, f"{wiki_dir}/{CONTRACT_FILE}"))))
    if contract["wiki_dir"] != wiki_dir:
        raise _fail("wiki_dir", f"폴더명 {wiki_dir}와 다름: {contract['wiki_dir']}")
    return {"wikiDir": wiki_dir, "contract": contract}


def _lexists(p: str) -> bool:
    """`fs.lstatSync(p, {throwIfNoEntry: false}) !== undefined`"""
    try:
        os.lstat(p)
    except FileNotFoundError:
        return False
    return True


# globToRegExp가 `\`를 붙이는 글자(TS `/[.+?^${}()|[\]\\]/g`)
_GLOB_ESCAPED = frozenset(".+?^${}()|[]\\")


def _glob_to_regexp(glob: str) -> re.Pattern:
    """자체 glob: `**`는 '/' 포함 임의 문자열, 별 두 개 뒤 슬래시는 0개 이상 디렉터리, `*`는 '/' 제외."""
    out = ""
    i = 0
    while i < len(glob):
        ch = glob[i]
        if ch == "*" and glob.startswith("*", i + 1):
            if glob.startswith("/", i + 2):
                out += f"(?:{JS_DOT}*/)?"
                i += 2
            else:
                out += f"{JS_DOT}*"
                i += 1
        elif ch == "*":
            out += "[^/]*"
        else:
            out += "\\" + ch if ch in _GLOB_ESCAPED else ch
        i += 1
    return re.compile(f"^{out}\\Z")


def authority_for(contract: Contract, rel: str) -> AuthorityClass:
    rule = next((r for r in contract["authority_rules"] if _glob_to_regexp(r["pattern"]).search(rel)),
                contract["fallback"])
    return {"document_type": rule["document_type"], "authority_rank": rule["authority_rank"], "role": rule["role"]}


def _excluded(rel: str, contract: Contract) -> bool:
    name = posix_basename(rel).lower()
    return (is_below(rel, contract["wiki_dir"]) or any(is_below(rel, e) for e in contract["excluded_roots"])
            or _has_blocked_part(rel) or name == _ENV_FILE or name.startswith(_ENV_FILE + ".")
            or name in _SECRET_NAMES or posix_extname(name) in _SECRET_SUFFIXES)


def _suffix_ok(rel: str, contract: Contract) -> bool:
    ext = posix_extname(rel).lower()
    return any(s.lower() == ext for s in contract["source_suffixes"])


def list_sources(root: str, contract: Contract) -> list[str]:
    """source_roots 하위 원문 상대경로(마지막에 한 번 정렬). 제외 경로는 내려가지도·열지도 않는다. 보이는 심링크는 거부."""
    if contract.get("respect_gitignore") is True:
        return _list_git_sources(root, contract)
    collected: dict[str, None] = {}

    def walk(dir_rel: str) -> None:
        directory = canonical_root(root) if dir_rel == "." else resolve_inside(root, dir_rel)
        for entry in readdir(directory):
            rel = entry.name if dir_rel == "." else f"{dir_rel}/{entry.name}"
            if entry.is_symlink():
                raise WikiDeskError(f"원문 심볼릭링크 거부: {rel}")
            if _excluded(rel, contract):
                continue
            if entry.is_dir(follow_symlinks=False):
                walk(rel)
            elif not entry.is_file(follow_symlinks=False):
                raise WikiDeskError(f"특수 파일 원문 거부: {rel}")
            elif _suffix_ok(rel, contract):
                collected[rel] = None

    for source_root in contract["source_roots"]:
        if source_root == ".":
            walk(".")
            continue
        st = os.stat(resolve_inside(root, source_root))  # 미존재 root는 자연 raise
        if _excluded(source_root, contract):
            continue
        if stat.S_ISDIR(st.st_mode):
            walk(source_root)
        elif _suffix_ok(source_root, contract):
            collected[source_root] = None
    return sorted(collected, key=utf16_key)


def _spawn_error(err: OSError) -> str:
    """Node spawnSync 실패 메시지(`spawnSync git ENOENT`)와 같은 꼴."""
    code = errno.errorcode.get(err.errno, str(err.errno)) if err.errno is not None else str(err)
    return f"spawnSync git {code}"


def _ignored_paths(root: str, paths: list[str]) -> set[str]:
    """추적 여부와 무관하게 실제 Git ignore 규칙을 적용하며, 실패 시 우회하지 않는다."""
    if not paths:
        return set()
    if any(not is_safe_relative(p) for p in paths):
        raise WikiDeskError("Git ignore 확인 경로가 안전하지 않다")
    # 동기 stdin socket을 피한다. 경로 제어 문자·역슬래시는 위에서 거부한다.
    try:
        result = subprocess.run(
            ["git", "-C", root, "-c", "core.quotePath=false", "check-ignore", "--no-index", "--", *paths],
            stdin=subprocess.DEVNULL, capture_output=True, check=False)
    except OSError as err:
        raise WikiDeskError(f"Git ignore 확인 실패: {_spawn_error(err)}") from err
    if len(result.stdout) > _GIT_MAX_OUTPUT_BYTES or len(result.stderr) > _GIT_MAX_OUTPUT_BYTES:
        # Node는 maxBuffer를 넘으면 ENOBUFS로 실패한다
        raise WikiDeskError("Git ignore 확인 실패: spawnSync git ENOBUFS")
    status = result.returncode
    if status not in (0, 1):
        shown = "null" if status < 0 else str(status)
        raise WikiDeskError(f"Git ignore 확인 실패(exit {shown}): {trim(decode_utf8(result.stderr))}")
    asked = set(paths)
    ignored: list[str] = []
    for line in decode_utf8(result.stdout).split("\n"):
        if line == "":
            continue
        rel = parse_json(line) if line.startswith('"') else line
        if not isinstance(rel, str) or rel not in asked:
            raise WikiDeskError("Git ignore 응답 경로 불일치")
        ignored.append(rel)
    if (status == 0) != (len(ignored) > 0):
        raise WikiDeskError("Git ignore 응답이 비었거나 종료 코드와 불일치")
    return set(ignored)


def _list_git_sources(root: str, contract: Contract) -> list[str]:
    """무시된 디렉터리를 열기 전에 Git에 확인하며 깊이별로 묶어 원문을 열거한다."""
    try:
        repo = subprocess.run(["git", "-C", root, "rev-parse", "--is-inside-work-tree"],
                              stdin=subprocess.DEVNULL, capture_output=True, check=False)
    except OSError as err:
        raise WikiDeskError(f"Git ignore 정책은 Git 작업트리에서만 실행할 수 있다: {_spawn_error(err)}") from err
    if repo.returncode != 0 or trim(decode_utf8(repo.stdout)) != "true":
        raise WikiDeskError(f"Git ignore 정책은 Git 작업트리에서만 실행할 수 있다: {trim(decode_utf8(repo.stderr))}")
    collected: dict[str, None] = {}
    visited: set[str] = set()
    ignored_roots = _ignored_paths(root, [r for r in contract["source_roots"] if r != "."])
    pending: list[str] = []
    for rel in contract["source_roots"]:
        if rel != "." and (_excluded(rel, contract) or rel in ignored_roots):
            continue
        resolved = canonical_root(root) if rel == "." else resolve_inside(root, rel)
        mode = os.lstat(resolved).st_mode
        if stat.S_ISDIR(mode):
            pending.append(rel)
        elif stat.S_ISREG(mode) and _suffix_ok(rel, contract):
            collected[rel] = None
        elif not stat.S_ISREG(mode):
            raise WikiDeskError(f"특수 파일 원문 거부: {rel}")
    while pending:
        entries: list[tuple[str, os.DirEntry]] = []
        for dir_rel in pending:
            if dir_rel in visited:
                continue
            visited.add(dir_rel)
            directory = canonical_root(root) if dir_rel == "." else resolve_inside(root, dir_rel)
            for entry in readdir(directory):
                rel = entry.name if dir_rel == "." else f"{dir_rel}/{entry.name}"
                if not _excluded(rel, contract):
                    entries.append((rel, entry))
        # 끝에 '/'를 붙이면 그 폴더 안의 '*'가 부모 자체를 가리는 Git 의미 차이가 생긴다.
        ignored = _ignored_paths(root, [rel for rel, _ in entries])
        pending = []
        for rel, entry in entries:
            if rel in ignored:
                continue
            if entry.is_symlink():
                raise WikiDeskError(f"원문 심볼릭링크 거부: {rel}")
            if entry.is_dir(follow_symlinks=False):
                pending.append(rel)
            elif not entry.is_file(follow_symlinks=False):
                raise WikiDeskError(f"특수 파일 원문 거부: {rel}")
            elif _suffix_ok(rel, contract):
                collected[rel] = None
    return sorted(collected, key=utf16_key)
