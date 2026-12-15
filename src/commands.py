"""명령 구현(통합 계층). CLI는 이 함수들을 그대로 호출하고 JSON을 출력한다.

쓰기는 Transaction(scope = wiki_dir) 경유 — 원문 경로에는 쓰기 경로 자체가 없다.
예외 하나: remove 뒤 비게 된 위키 안 디렉터리 정리(_prune_empty_ancestors)는 rmdir을 직접 쓴다(빈 디렉터리만, wiki_dir 안).

TS `src/commands.ts`의 이식.
"""
from __future__ import annotations

import math
import os
import posixpath
import re
import time
from collections.abc import Mapping
from typing import Literal, TypedDict, Union

from contract import CONTRACT_FILE, WIKI_DIRS, authority_for, find_contract, list_sources, validate_contract
from frontmatter import body_text, emit_yaml, locate, split_frontmatter
from fs_safety import (SHA256_HEX, Transaction, Write, canonical_root, is_below, is_safe_relative, read_regular,
                       safe_relative, sha256)
from glossary import (DEFAULT_GLOSSARY, GLOSSARY_FILE, expand_terms, extract_pairs, filter_common,
                      filter_unambiguous, parse_glossary)
from index import load_or_rebuild, score_query, term_weights
from jscompat import (JS_WS_CLASS, decode_utf8, is_integer, is_number, is_utf8, js_items, num_to_str, parse_json,
                      posix_basename, readdir, stringify, trim, utf16_key, utf8)
from links import build_link_index, related_for
from mapping import build_card, infer_from_path
from okf import check_concept, render_card, try_parse_card
from query import find_spans, matching_lines
from read import parse_ref, read_span
from tokenize_ import normalize, query_tokens
from tree import heading_tree
from types_ import Card, CheckIssue, Contract, HeadingNode, IndexDoc, QueryResult, WikiDeskError

# 위키 bundle 안 고정 파일명. OKF §3.1 예약 파일과 운영 파일.
GITIGNORE_FILE = ".gitignore"
INDEX_FILE = "index.md"
LOG_FILE = "log.md"
RECEIPT_FILE = "receipt.json"
INDEX_CACHE_FILE = "index.json"
OKF_VERSION = "0.2"
# OKF §5.2 사람/기계 확인 이력 키 — 확인한 내용에 묶이므로 원문이 바뀌면 옮기지 않는다
HUMAN_ATTESTATION_KEY = "verified"
LOG_HEADER = "# 위키 변경 이력\n"
# 카드 파일명 = 원문 상대경로 + 이 접미사. 원문 이름(index.md·log.md·.txt·.MD)과 무관하게 OKF concept(.md)이 되고,
# 접미사를 떼면 원문 경로로 되돌아가는 1:1 대응이 된다.
CARD_SUFFIX = ".card.md"
MD_SUFFIX = ".md"
# 날짜 그룹 헤딩(OKF §9) — ISO 날짜 길이
ISO_DATE_LEN = 10

_LINE_BREAK = re.compile(r"\r?\n")
_LABEL_UNSAFE = re.compile(r"[\[\]\n]")
_TRAILING_NEWLINES = re.compile(r"\n+\Z")
_LOG_SECTION = re.compile(f"^##[{JS_WS_CLASS}]")
_MS_PER_SECOND = 1000


class Wiki(TypedDict):
    root: str
    contract: Contract
    wikiDir: str


class Receipt(TypedDict):
    files: dict[str, str]


class _SourceRead(TypedDict):
    sha: str
    text: str
    decodeError: str | None


class _CardList(TypedDict):
    sources: list[str]
    unrecognized: list[str]


class _IndexCard(TypedDict):
    src: str
    card: Card


def _open_wiki(root: str) -> Wiki:
    r = canonical_root(root)
    found = find_contract(r)
    return {"root": r, "contract": found["contract"], "wikiDir": found["wikiDir"]}


def _in_wiki(w: Wiki, *parts: str) -> str:
    return posixpath.join(w["wikiDir"], *parts)


def _card_rel(w: Wiki, src: str) -> str:
    return _in_wiki(w, w["contract"]["layout"]["cards_dir"], src + CARD_SUFFIX)


def _archive_rel(w: Wiki, src: str) -> str:
    return _in_wiki(w, w["contract"]["layout"]["archive_dir"], src + CARD_SUFFIX)


def _cache_rel(w: Wiki, name: str) -> str:
    return _in_wiki(w, w["contract"]["layout"]["cache_dir"], name)


def _exists(root: str, rel: str) -> bool:
    return os.path.exists(os.path.join(root, rel))


def _split_lines(text: str) -> list[str]:
    return _LINE_BREAK.split(text)


def _read_source(root: str, rel: str) -> _SourceRead:
    """원문 읽기: 해시는 원 바이트 기준(모든 명령 공통). UTF-8이 아니면 사유를 돌려주고 손실 디코딩본으로 색인한다."""
    buf = read_regular(root, rel)
    return {"sha": sha256(buf), "text": decode_utf8(buf),
            "decodeError": None if is_utf8(buf) else "원문이 UTF-8이 아님(손실 디코딩으로 색인)"}


def _read_text(root: str, rel: str) -> str:
    return decode_utf8(read_regular(root, rel))


def _list_files(root: str, directory: str, skip: frozenset[str] = frozenset()) -> list[str]:
    """directory(루트 상대) 아래 파일의 directory 기준 상대 경로 목록(정렬). 없으면 빈 목록."""
    out: list[str] = []

    def walk(rel: str) -> None:
        for e in readdir(os.path.join(root, directory, rel)):
            child = e.name if rel == "" else f"{rel}/{e.name}"
            if child in skip:
                continue
            if e.is_symlink():
                raise WikiDeskError(f"위키 안 심볼릭링크 거부: {directory}/{child}")
            if e.is_dir(follow_symlinks=False):
                walk(child)
            elif e.is_file(follow_symlinks=False):
                out.append(child)

    if _exists(root, directory):
        walk("")
    return sorted(out, key=utf16_key)


def _list_cards(w: Wiki, dir_name: str) -> _CardList:
    """cards/archive 디렉터리의 카드 → 원문 경로. 접미사 규칙 밖 파일은 unrecognized로 따로 돌려준다."""
    directory = _in_wiki(w, dir_name)
    files = _list_files(w["root"], directory)
    return {
        "sources": [f[:-len(CARD_SUFFIX)] for f in files if f.endswith(CARD_SUFFIX)],
        "unrecognized": [f"{directory}/{f}" for f in files if not f.endswith(CARD_SUFFIX)],
    }


def _read_receipt(w: Wiki) -> Receipt:
    """receipt(추적 대상): 위키 생성물의 sha. 입력 계약 — 위키 밖 경로·잘못된 해시면 거부."""
    rel = _in_wiki(w, RECEIPT_FILE)
    if not _exists(w["root"], rel):
        raise WikiDeskError(f"receipt 없음({rel}) — 생성물 소유 근거가 없어 적용 거부. init으로 만든 위키인지 확인")
    raw = _parse_json_at(_read_text(w["root"], rel), rel)
    if raw is None:
        # TS는 `null.files`에서 TypeError로 멈춘다 — 같은 자리에서 멈춘다
        raise WikiDeskError(f"Cannot read properties of null (reading 'files') ({rel})")
    files = raw.get("files") if isinstance(raw, dict) else None
    if not isinstance(files, dict):
        raise WikiDeskError(f"receipt 형식 오류: files 객체 필요 ({rel})")
    for f, sha in js_items(files):
        if not is_safe_relative(f) or not is_below(f, w["wikiDir"]) or not isinstance(sha, str) \
                or SHA256_HEX.search(sha) is None:
            raise WikiDeskError(f"receipt 형식 오류: 위키 밖 경로이거나 해시가 아님 — {f} ({rel})")
    return {"files": files}


def _parse_json_at(text: str, rel: str) -> object:
    """JSON 문법 오류에 파일 경로를 붙여 다시 던진다(원래 오류는 __cause__로 보존 — 삼키지 않음)"""
    try:
        return parse_json(text)
    except ValueError as err:
        raise WikiDeskError(f"JSON 형식 오류({rel}): {err}") from err


def _gitignore_bytes(contract: Contract) -> bytes:
    return utf8(f"{contract['layout']['cache_dir']}/\n")


def _receipt_bytes(files: Mapping[str, str]) -> bytes:
    ordered = dict(sorted(js_items(files), key=lambda kv: utf16_key(kv[0])))
    return utf8(stringify({"files": ordered}, 1) + "\n")


def _commit(w: Wiki, writes: list[Write], receipt: Receipt, owners: Mapping[str, str | None] | None = None) -> None:
    """writes를 receipt 갱신과 함께 하나의 트랜잭션으로 계획·적용.

    owners: 쓴 바이트의 해시 대신 지정한 소유 기록을 남길 경로(None = 소유 기록 없음).
    보존 이동처럼 바이트를 옮기기만 할 때 원래 소유 상태(사람 수정 여부)를 그대로 넘기는 데 쓴다.
    """
    files = dict(receipt["files"])
    for wr in writes:
        if wr["data"] is None:
            files.pop(wr["rel"], None)
        else:
            files[wr["rel"]] = sha256(wr["data"])
    for rel, owned in (owners or {}).items():
        if owned is None:
            files.pop(rel, None)
        else:
            files[rel] = owned
    tx = Transaction(w["root"], [w["wikiDir"]])
    tx.apply(tx.plan([*writes, {"rel": _in_wiki(w, RECEIPT_FILE), "data": _receipt_bytes(files)}]))


class _Absent(TypedDict):
    state: Literal["absent"]


class _Present(TypedDict):
    state: Literal["owned", "owned-with-human-keys", "edited"]
    text: str
    card: Card | None


# 카드 소유 상태.
# - owned: receipt 해시와 바이트가 같다(도구가 마지막에 쓴 그대로)
# - owned-with-human-keys: 사람이 frontmatter에 OKF 키(verified 등)만 더했다 — 카드 키·본문은 도구 것 그대로.
#   receipt에는 사람 키를 뺀 렌더의 해시를 둔다. 원문이 바뀌면 갱신하되 사람 키는 다시 쓴다.
# - edited: 그 밖의 수정(본문·카드 키 변경·형식 오류) — 덮어쓰지 않는다(protected)
Ownership = Union[_Absent, _Present]


def _pure_sha(card: Card) -> str:
    return sha256(render_card({**card, "extra": {}}))


def _rerender_lossless(text: str, card: Card) -> bool:
    """사람이 더한 내용이 도구 렌더로 손실 없이 다시 쓰이는가.

    카드 frontmatter의 모든 줄이 도구 렌더(사람 키 포함)에 그대로 있어야 한다.
    주석·다른 따옴표·들여쓰기 등 도구가 재현하지 못하는 모양은 하나라도 있으면 False — 사람 글로 보고 보호한다.
    키의 위치는 상관없다(줄 집합 비교).
    """
    located = locate(text)
    if located["kind"] != "found":
        return False
    # 비교 대상은 도구 렌더의 frontmatter 줄만 — 본문 줄(`# 제목` 등)과 우연히 같은 주석이 통과하지 않도록
    rendered = locate(render_card(card))
    canon = set(rendered["raw"].split("\n")) if rendered["kind"] == "found" else set()
    return all(line in canon for line in located["raw"].split("\n"))


def _card_ownership(w: Wiki, receipt: Receipt, rel: str) -> Ownership:
    if not _exists(w["root"], rel):
        return {"state": "absent"}
    text = _read_text(w["root"], rel)
    parsed = try_parse_card(text, rel)
    card = parsed["card"] if "card" in parsed else None
    if receipt["files"].get(rel) == sha256(text):
        return {"state": "owned", "text": text, "card": card}
    # 사람 키만 더했는지: 사람 키를 뺀 렌더가 소유 기록과 같고, 본문(frontmatter 아래)이 도구 렌더와 같아야 한다
    # (키 위치는 어디에 더했든 상관없다 — 다시 쓸 때 도구 키 뒤로 정렬된다)
    same_body = card is not None and body_text(text, split_frontmatter(text)) == body_text(
        render_card(card), split_frontmatter(render_card(card)))
    if card is not None and len(card["extra"]) > 0 and same_body and _rerender_lossless(text, card) \
            and _pure_sha(card) == receipt["files"].get(rel):
        return {"state": "owned-with-human-keys", "text": text, "card": card}
    return {"state": "edited", "text": text, "card": card}


def _user_edited(w: Wiki, receipt: Receipt, rel: str) -> bool:
    """위키 생성물이 마지막 기록 이후 사람이 고쳤는가(receipt sha ≠ 현재 sha). 없는 파일은 False."""
    if not _exists(w["root"], rel):
        return False
    return receipt["files"].get(rel) != sha256(read_regular(w["root"], rel))


# ───────────────────────── init ─────────────────────────

class InitResult(TypedDict):
    applied: bool
    wiki_dir: str
    writes: list[str]


def init_wiki(root: str, contract_file: str, *, apply: bool, now: str) -> InitResult:
    with open(contract_file, "rb") as f:
        raw = f.read()
    return init_wiki_bytes(root, raw, contract_file, apply=apply, now=now)


def init_wiki_bytes(root: str, raw: bytes, label: str, *, apply: bool, now: str) -> InitResult:
    """계약 바이트로 위키를 만든다. label은 JSON 오류 메시지에 붙일 출처(파일 경로 등). 계약 바이트는 그대로 contract.json이 된다."""
    r = canonical_root(root)
    contract = validate_contract(_parse_json_at(decode_utf8(raw), label))
    present = [d for d in WIKI_DIRS if _exists(r, d)]
    if len(present) > 0:
        raise WikiDeskError(f"위키가 이미 존재한다(덮어쓰기 없음): {', '.join(present)}")
    w: Wiki = {"root": r, "contract": contract, "wikiDir": contract["wiki_dir"]}
    writes: list[Write] = [
        {"rel": _in_wiki(w, CONTRACT_FILE), "data": raw},
        {"rel": _in_wiki(w, GITIGNORE_FILE), "data": _gitignore_bytes(contract)},
        {"rel": _in_wiki(w, INDEX_FILE), "data": utf8(_render_index(w, []))},
        {"rel": _in_wiki(w, LOG_FILE), "data": utf8(_append_log(LOG_HEADER, now, ["init: 위키 생성"]))},
        # 기본 용어집(자동 추출 켬) — receipt 소유, 사람이 고치면 remove가 보존한다
        {"rel": _in_wiki(w, GLOSSARY_FILE), "data": utf8(DEFAULT_GLOSSARY)},
    ]
    if apply:
        _commit(w, writes, {"files": {}})
    return {"applied": apply, "wiki_dir": w["wikiDir"], "writes": [*(x["rel"] for x in writes), _in_wiki(w, RECEIPT_FILE)]}


# ───────────────────────── 카드 생성 공통 ─────────────────────────

def _build_for(w: Wiki, src: str, now: str) -> Card:
    s = _read_source(w["root"], src)
    return build_card({"path": src, "sha256": s["sha"], "text": s["text"]}, split_frontmatter(s["text"]),
                      w["contract"], authority_for(w["contract"], src), now, s["decodeError"])


class _Reconciled(TypedDict):
    text: str
    changed: bool


def _reconcile(built: Card, prev: Card | None, prev_text: str | None) -> _Reconciled:
    """기존 카드와 generated.at·사람 키(extra)를 제외하고 같으면 기존 바이트 유지(고정점 — 사람 키의 위치도 그대로).

    다르면 새로 렌더하며 기존 카드의 extra(사람이 더한 OKF 키)를 도구 키 뒤에 다시 쓴다.
    """
    if prev is None or prev_text is None:
        return {"text": render_card(built), "changed": True}
    same_tool_part = render_card({**built, "extra": {}, "generated": {**built["generated"], "at": prev["generated"]["at"]}}) \
        == render_card({**prev, "extra": {}})
    if same_tool_part:
        return {"text": prev_text, "changed": False}
    return {"text": render_card({**built, "extra": prev["extra"]}), "changed": True}


def _render_index(w: Wiki, cards: list[_IndexCard]) -> str:
    by_type: dict[str, list[_IndexCard]] = {}
    for c in cards:
        by_type.setdefault(c["card"]["type"], []).append(c)
    sections = []
    for t in sorted(by_type, key=utf16_key):
        items = []
        for c in by_type[t]:
            card = c["card"]
            label = _LABEL_UNSAFE.sub(" ", card["title"] if card["title"] is not None else card["resource"])
            href = posixpath.relpath(_card_rel(w, c["src"]), w["wikiDir"])
            description = "" if card["description"] is None else f" - {card['description'].replace(chr(10), ' ')}"
            items.append(f"* [{label}]({href}){description}")
        sections.append(f"# {t}\n\n" + "\n".join(items) + "\n")
    head = f"---\n{emit_yaml({'okf_version': OKF_VERSION})}---\n\n"
    return head + (f"# {w['contract']['project_name']}\n\n카드 없음\n" if len(sections) == 0 else "\n".join(sections))


def _append_log(current: str, now: str, entries: list[str]) -> str:
    """OKF §9: 최신 날짜 그룹이 위. 같은 날짜면 그 그룹 끝에 덧붙인다."""
    date = now[:ISO_DATE_LEN]
    lines = _TRAILING_NEWLINES.sub("", current).split("\n")
    bullets = [f"- {e}" for e in entries]
    first = next((i for i, line in enumerate(lines) if _LOG_SECTION.search(line)), -1)
    if first != -1 and trim(lines[first]) == f"## {date}":
        end = first + 1
        while end < len(lines) and not _LOG_SECTION.search(lines[end]):
            end += 1
        while end > first + 1 and trim(lines[end - 1]) == "":
            end -= 1
        lines[end:end] = bullets
    else:
        at = len(lines) if first == -1 else first
        lead = [""] if at > 0 and trim(lines[at - 1]) != "" else []
        trail = [] if first == -1 else [""]
        lines[at:at] = [*lead, f"## {date}", *bullets, *trail]
    return "\n".join(lines) + "\n"


# ───────────────────────── sync ─────────────────────────

def sync_wiki(root: str, *, apply: bool, now: str, accept_removed: list[str] | None = None,
              relocate: list[tuple[str, str]] | None = None) -> dict[str, object]:
    w = _open_wiki(root)
    receipt = _read_receipt(w)
    sources = list_sources(w["root"], w["contract"])
    source_set = set(sources)
    existing = dict.fromkeys(_list_cards(w, w["contract"]["layout"]["cards_dir"])["sources"])
    accept = [safe_relative(a) for a in (accept_removed if accept_removed is not None else [])]
    moves = [(safe_relative(a), safe_relative(b)) for a, b in (relocate if relocate is not None else [])]

    orphans = [s for s in existing if s not in source_set]
    resolved: dict[str, None] = {}
    for old in [*accept, *(o for o, _ in moves)]:
        if old in resolved:
            raise WikiDeskError(f"수용 지정 중복: {old}")
        if old not in orphans:
            raise WikiDeskError(f"수용 지정이 고아가 아님(원문 존재 또는 카드 없음): {old}")
        resolved[old] = None
    for _, neu in moves:
        if neu not in source_set:
            raise WikiDeskError(f"이동 목적지가 원문 범위에 없음: {neu}")
    blocked = [o for o in orphans if o not in resolved]

    writes: list[Write] = []
    created: list[str] = []
    updated: list[str] = []
    needs_review: list[str] = []
    protected_files: list[str] = []
    invalid: list[str] = []
    reverify: list[str] = []
    owners: dict[str, str | None] = {}
    index_cards: list[_IndexCard] = []
    for src in sources:
        built = _build_for(w, src, now)
        if built["needs_review"]:
            needs_review.append(src)
        rel = _card_rel(w, src)
        own = _card_ownership(w, receipt, rel)
        if own["state"] == "edited":
            # 사람이 본문·카드 키를 고친 카드는 덮어쓰지 않는다(원문이 바뀌었어도) — 보고만 한다
            protected_files.append(rel)
            if own["card"] is None:
                invalid.append(rel)
            index_cards.append({"src": src, "card": own["card"] if own["card"] is not None else built})
            continue
        prev = None if own["state"] == "absent" else own["card"]
        prev_text = None if own["state"] == "absent" else own["text"]
        reconciled = _reconcile(built, prev, prev_text)
        changed = reconciled["changed"]
        if changed and prev is not None and HUMAN_ATTESTATION_KEY in prev["extra"]:
            # 사람 확인(OKF §5.2 verified)은 확인한 내용에 묶인다 — 바뀐 원문에 옮기지 않고 재확인을 요청한다
            reverify.append(src)
            index_cards.append({"src": src, "card": prev})
            continue
        merged: Card = {**built, "extra": prev["extra"] if prev is not None else {}}
        if changed:
            writes.append({"rel": rel, "data": utf8(reconciled["text"])})
            # 사람 키가 실린 카드는 사람 키를 뺀 렌더 해시를 소유 기록으로 둔다(remove는 사람 키 카드를 보존)
            if len(merged["extra"]) > 0:
                owners[rel] = _pure_sha(merged)
            (created if prev_text is None else updated).append(src)
        index_cards.append({"src": src, "card": merged})

    archived: list[str] = []
    log_entries: list[str] = []

    def archive(old: str, note: str) -> None:
        target = _archive_rel(w, old)
        if _exists(w["root"], target):
            raise WikiDeskError(f"보존 위치에 이미 파일이 있다(덮어쓰기 없음): {target}")
        writes.extend([{"rel": target, "data": read_regular(w["root"], _card_rel(w, old))},
                       {"rel": _card_rel(w, old), "data": None}])
        # 옮긴 바이트를 새로 소유하지 않는다: 원래 카드의 소유 기록을 그대로 넘겨 사람 수정분이 계속 보호되게
        owners[target] = receipt["files"].get(_card_rel(w, old))
        archived.append(old)
        log_entries.append(f"보존이동: {note}")

    for old in accept:
        archive(old, f"{old} (원문 삭제 수용)")
    for old, neu in moves:
        archive(old, f"{old} → {neu} (이동)")

    log_rel = _in_wiki(w, LOG_FILE)
    if len(created) + len(updated) + len(archived) > 0:
        log_entries.insert(0, f"sync: 생성 {len(created)} · 갱신 {len(updated)} · 보존이동 {len(archived)}")
        if _user_edited(w, receipt, log_rel):
            protected_files.append(log_rel)
        else:
            current = _read_text(w["root"], log_rel) if _exists(w["root"], log_rel) else LOG_HEADER
            writes.append({"rel": log_rel, "data": utf8(_append_log(current, now, log_entries))})
    # remove 뒤에는 .gitignore가 없을 수 있다 → 캐시가 git에 드러나지 않도록 다시 만든다
    ignore_rel = _in_wiki(w, GITIGNORE_FILE)
    if not _exists(w["root"], ignore_rel):
        writes.append({"rel": ignore_rel, "data": _gitignore_bytes(w["contract"])})
    index_rel = _in_wiki(w, INDEX_FILE)
    index = _render_index(w, index_cards)
    # remove 뒤에는 index.md가 없을 수 있다 → 새로 만든다
    if not _exists(w["root"], index_rel) or index != _read_text(w["root"], index_rel):
        if _user_edited(w, receipt, index_rel):
            protected_files.append(index_rel)
        else:
            writes.append({"rel": index_rel, "data": utf8(index)})

    if apply:
        if len(blocked) > 0:
            raise WikiDeskError("원문 없는 고아 카드가 있어 적용 거부(--accept-removed 또는 --relocate로 명시 조정): "
                                + ", ".join(blocked))
        if len(writes) > 0:
            _commit(w, writes, receipt, owners)
    protected_cards = len([p for p in protected_files if p.endswith(CARD_SUFFIX)])
    return {
        "applied": apply, "sources": len(sources), "created": created, "updated": updated, "archived": archived,
        "unchanged": len(sources) - len(created) - len(updated) - len(reverify) - protected_cards,
        "protected": protected_files, "invalid": invalid, "reverify": reverify, "orphans_blocked": blocked,
        "needs_review": needs_review, "writes": [x["rel"] for x in writes],
    }


# ───────────────────────── query·read·tree ─────────────────────────

class _Loaded(TypedDict):
    doc: IndexDoc
    card: Card | None
    invalid: bool


def _scalars(v: object) -> list[str]:
    """메타 색인용: 중첩 값에서 스칼라만 문자열로 펼친다(None 제외)"""
    if v is None:
        return []
    if isinstance(v, list):
        return [s for x in v for s in _scalars(x)]
    if isinstance(v, dict):
        return [s for _, x in js_items(v) for s in _scalars(x)]
    if isinstance(v, bool):
        return ["true" if v else "false"]
    if is_number(v):
        return [num_to_str(v)]
    return [v]


def _load_docs(w: Wiki) -> list[_Loaded]:
    out: list[_Loaded] = []
    for src in list_sources(w["root"], w["contract"]):
        s = _read_source(w["root"], src)
        rel = _card_rel(w, src)
        parsed = try_parse_card(_read_text(w["root"], rel), rel) if _exists(w["root"], rel) else None
        card = parsed["card"] if parsed is not None and "card" in parsed else None
        # 카드 메타: type·tags·관례 키(source_meta)·미매핑 원문 키(source_meta_unknown) 값 — frontmatter에만 있는 식별자도 검색되게
        meta = [] if card is None else [card["type"], *card["tags"], *_scalars(card["source_meta"]),
                                        *_scalars(card["source_meta_unknown"])]
        inferred = infer_from_path(src, w["contract"]["filename_pattern"])
        if card is not None and card["title"] is not None:
            title = card["title"]
        else:
            title = inferred["koTitle"] if inferred["matches"] else posix_basename(src)
        out.append({
            "card": card,
            "invalid": parsed is not None and "error" in parsed,
            "doc": {
                "path": src, "sha256": s["sha"], "title": title, "metaText": " ".join(meta),
                # 질의에는 본문 시작 줄만 필요 — YAML 파싱 없이 구분선 위치만 찾는다
                "lines": _split_lines(s["text"]), "bodyStartLine": locate(s["text"])["bodyStartLine"],
                "authorityRank": authority_for(w["contract"], src)["authority_rank"],
            },
        })
    return out


def _glossary_bundles(w: Wiki, docs: list[IndexDoc]) -> list[list[str]] | None:
    """glossary.json이 있으면 묶음(수동 + auto_extract 시 말뭉치 괄호 병기 중 모호하지 않고 일반어가 아닌 쌍)을 돌려준다.

    없으면 None(확장 안 함).
    """
    rel = _in_wiki(w, GLOSSARY_FILE)
    if not _exists(w["root"], rel):
        return None
    g = parse_glossary(_read_text(w["root"], rel))
    if not g["auto_extract"]:
        return g["manual"]
    pairs = filter_unambiguous([p for d in docs for p in extract_pairs(d["lines"], d["bodyStartLine"])])
    texts = [normalize("\n".join(d["lines"])) for d in docs]

    def df(term: str) -> int:
        t = normalize(term)
        return len([x for x in texts if t in x])

    return [*g["manual"], *filter_common(pairs, df, len(docs))]


def query_wiki(root: str, term_groups: list[str], limit: float | None = None, *,
               with_text: bool = False) -> dict[str, object]:
    if limit is not None and not (is_integer(limit) and limit > 0):
        raise WikiDeskError(f"limit는 양의 정수: {num_to_str(limit)}")
    tokens = query_tokens(term_groups)
    if len(tokens) == 0:
        raise WikiDeskError(f"질의어가 색인 가능한 토큰을 만들지 못함(1글자 영숫자·기호만): {stringify(term_groups)}")
    w = _open_wiki(root)
    started = time.perf_counter()
    loaded = _load_docs(w)
    docs = [entry["doc"] for entry in loaded]
    bundles = _glossary_bundles(w, docs)
    expansion = None if bundles is None else expand_terms(term_groups, bundles)
    search_tokens = tokens if expansion is None else query_tokens(expansion["groups"])
    cache_file = _cache_rel(w, INDEX_CACHE_FILE)
    cached = _read_text(w["root"], cache_file) if _exists(w["root"], cache_file) else None
    rebuilt_index = load_or_rebuild(cached, docs)
    index = rebuilt_index["index"]
    if rebuilt_index["json"] != cached:
        # 파생 캐시 — 카드가 아니므로 --apply 대상이 아니다
        tx = Transaction(w["root"], [_in_wiki(w, w["contract"]["layout"]["cache_dir"])])
        tx.apply(tx.plan([{"rel": cache_file, "data": utf8(rebuilt_index["json"])}]))
    cfg = w["contract"]["search"]
    by_path = {d["path"]: d for d in docs}
    weights = term_weights(index, search_tokens)

    def date_of(p: str) -> str | None:
        inf = infer_from_path(p, w["contract"]["filename_pattern"])
        return inf["yymmddhh"] if inf["matches"] else None

    # 질의 그룹별 토큰(P4b 커버리지 판정) — 확장된 그룹 포함, 색인에 있는 토큰만
    group_tokens = [[t for t in query_tokens([g]) if t in weights]
                    for g in (term_groups if expansion is None else expansion["groups"])]
    results: list[QueryResult] = []
    shown = int(limit if limit is not None else cfg["result_limit"])
    for scored in score_query(index, weights, cfg)[:shown]:
        p = scored["path"]
        doc = by_path[p]
        tree = heading_tree(doc["lines"], doc["bodyStartLine"])
        spans = find_spans(doc, tree, weights, cfg, group_tokens)
        # 더 읽을 곳(P1a): 구간이 덮지 못한 일치 줄 — 에이전트가 '모른다' 전에 read할 범위를 고르게 한다
        outside = [n for n in matching_lines(doc, weights) if not any(sp["start"] <= n <= sp["end"] for sp in spans)]
        results.append({
            "path": p, "score": scored["score"], "authority_rank": doc["authorityRank"], "title": doc["title"],
            "lines_total": len(doc["lines"]),
            # ref 형식(path:N-N)으로 낸다 — 줄 번호만 주면 에이전트가 끝 줄 없는 `path:N`으로 인용한다(2차 봉인 평가 형식 오류의 출처)
            "match_lines": [f"{p}:{n}-{n}" for n in outside[:int(cfg["match_lines_max"])]],
            "spans": [{**sp, "text": read_span(doc["lines"], sp["start"], sp["end"])} for sp in spans]
            if with_text else spans,
        })
    # 관련·이후 문서(P2): 순위와 별도 칸. 결과 구간 원문의 식별자·명시 참조·사이클 ID로 결정론 계산
    links = build_link_index([{"path": d["path"], "date": date_of(d["path"]), "title": d["title"], "lines": d["lines"]}
                              for d in docs])
    related = related_for(links, [
        {"path": r["path"],
         "spanLines": [line for sp in r["spans"] for line in by_path[r["path"]]["lines"][sp["start"] - 1:sp["end"]]]}
        for r in results
    ], cfg["related_max"], search_tokens)
    out: dict[str, object] = {"terms": term_groups}
    # glossary.json이 있을 때만 키를 낸다(없는 프로젝트의 출력은 이전과 같다)
    if expansion is not None:
        out["expanded_terms"] = expansion["added"]
    out.update({
        "query_tokens": search_tokens, "unmatched_tokens": [t for t in search_tokens if t not in weights],
        "results": results, "related": related,
        "stale": [e["doc"]["path"] for e in loaded
                  if e["card"] is not None and e["card"]["source_sha256"] != e["doc"]["sha256"]],
        "missing_cards": [e["doc"]["path"] for e in loaded if e["card"] is None and not e["invalid"]],
        "invalid_cards": [e["doc"]["path"] for e in loaded if e["invalid"]],
        "corpus": len(docs), "index_rebuilt": len(rebuilt_index["rebuilt"]),
        "index_cache_reset": rebuilt_index["cacheReset"],
        "elapsed_ms": math.floor((time.perf_counter() - started) * _MS_PER_SECOND + 0.5),
    })
    return out


class _SourceLines(TypedDict):
    lines: list[str]
    bodyStartLine: int


def _source_lines(w: Wiki, rel: str) -> _SourceLines:
    src = safe_relative(rel)
    if src not in list_sources(w["root"], w["contract"]):
        raise WikiDeskError(f"원문 범위 밖 경로: {rel}")
    text = _read_source(w["root"], src)["text"]
    return {"lines": _split_lines(text), "bodyStartLine": locate(text)["bodyStartLine"]}


def read_ref(root: str, ref: str) -> dict[str, str]:
    w = _open_wiki(root)
    parsed = parse_ref(ref)
    return {"ref": ref, "text": read_span(_source_lines(w, parsed["path"])["lines"], parsed["start"], parsed["end"])}


def tree_of(root: str, rel: str) -> list[HeadingNode]:
    w = _open_wiki(root)
    found = _source_lines(w, rel)
    return heading_tree(found["lines"], found["bodyStartLine"])


# ───────────────────────── check·status ─────────────────────────

def check_wiki(root: str) -> dict[str, object]:
    w = _open_wiki(root)
    issues: list[CheckIssue] = []
    skip = frozenset([w["contract"]["layout"]["cache_dir"]])
    for rel in [f for f in _list_files(w["root"], w["wikiDir"], skip) if f.endswith(MD_SUFFIX)]:
        for i in check_concept(_read_text(w["root"], _in_wiki(w, rel)), rel):
            issues.append({**i, "path": _in_wiki(w, rel)})
    sources = list_sources(w["root"], w["contract"])
    listed = _list_cards(w, w["contract"]["layout"]["cards_dir"])
    for u in listed["unrecognized"]:
        issues.append({"code": "card.unrecognized", "path": u, "detail": f"카드 이름 규칙(*{CARD_SUFFIX}) 밖 파일"})
    cards = dict.fromkeys(listed["sources"])
    needs_review = 0
    for src in sources:
        if src not in cards:
            issues.append({"code": "card.missing", "path": src, "detail": "원문은 있으나 카드 없음"})
            continue
        parsed = try_parse_card(_read_text(w["root"], _card_rel(w, src)), _card_rel(w, src))
        if "error" in parsed:
            issues.append({"code": "card.invalid", "path": src, "detail": parsed["error"]})
            continue
        if parsed["card"]["needs_review"]:
            needs_review += 1
        if parsed["card"]["source_sha256"] != _read_source(w["root"], src)["sha"]:
            issues.append({"code": "card.stale", "path": src, "detail": "원문 해시가 카드와 다름"})
    src_set = set(sources)
    for c in cards:
        if c not in src_set:
            issues.append({"code": "card.orphan", "path": c, "detail": "카드는 있으나 원문 없음"})
    archived = len(_list_cards(w, w["contract"]["layout"]["archive_dir"])["sources"])
    return {"ok": len(issues) == 0, "issues": issues,
            "counts": {"sources": len(sources), "cards": len(cards), "archived": archived, "needs_review": needs_review}}


def status_wiki(root: str) -> dict[str, object]:
    w = _open_wiki(root)
    return {
        "wiki_dir": w["wikiDir"], "project_name": w["contract"]["project_name"],
        "sources": len(list_sources(w["root"], w["contract"])),
        "cards": len(_list_cards(w, w["contract"]["layout"]["cards_dir"])["sources"]),
        "archived": len(_list_cards(w, w["contract"]["layout"]["archive_dir"])["sources"]),
        "index_cache": _exists(w["root"], _cache_rel(w, INDEX_CACHE_FILE)),
    }


# ───────────────────────── remove ─────────────────────────

def remove_wiki(root: str, *, apply: bool) -> dict[str, object]:
    w = _open_wiki(root)
    receipt = _read_receipt(w)
    deletes: list[str] = []
    preserved: list[str] = []
    # 남는 receipt에 계속 둘 소유 기록: 사람 키만 더한 카드는 remove 뒤에도 원문 변경 시 갱신되게 순수 렌더 해시를 유지
    remaining: dict[str, str] = {}
    keep = _in_wiki(w, CONTRACT_FILE)
    # JS 기본 sort는 [rel, sha] 쌍을 "rel,sha" 문자열로 비교한다
    for rel, sha in sorted(js_items(receipt["files"]), key=lambda kv: utf16_key(f"{kv[0]},{kv[1]}")):
        if rel == keep or not _exists(w["root"], rel):
            continue
        if sha256(read_regular(w["root"], rel)) == sha:
            deletes.append(rel)
            continue
        preserved.append(rel)
        if rel.endswith(CARD_SUFFIX) and _card_ownership(w, receipt, rel)["state"] == "owned-with-human-keys":
            remaining[rel] = sha
    cache_file = _cache_rel(w, INDEX_CACHE_FILE)
    if _exists(w["root"], cache_file):
        deletes.append(cache_file)
    if apply:
        # 남는 receipt = 사람 키 카드의 소유 기록만. 이후 sync --apply가 위키를 다시 채우며, 그 밖의 남은 파일(사람 수정분)은 보호한다.
        tx = Transaction(w["root"], [w["wikiDir"]])
        tx.apply(tx.plan([*({"rel": rel, "data": None} for rel in deletes),
                          {"rel": _in_wiki(w, RECEIPT_FILE), "data": _receipt_bytes(remaining)}]))
        _prune_empty_ancestors(w, deletes)
    return {"applied": apply, "deletes": deletes, "preserved": preserved, "kept": [keep, _in_wiki(w, RECEIPT_FILE)]}


def _prune_empty_ancestors(w: Wiki, deleted: list[str]) -> None:
    """지운 파일의 상위 디렉터리 중 비게 된 것만 wiki_dir 경계 안에서 제거"""
    dirs: dict[str, None] = {}
    for rel in deleted:
        d = posixpath.dirname(rel)
        while d != w["wikiDir"] and is_below(d, w["wikiDir"]):
            dirs[d] = None
            d = posixpath.dirname(d)
    # 깊은 디렉터리부터
    for d in sorted(dirs, key=lambda x: -len(x.split("/"))):
        absolute = os.path.join(w["root"], d)
        if os.path.exists(absolute) and len(os.listdir(absolute)) == 0:
            os.rmdir(absolute)
