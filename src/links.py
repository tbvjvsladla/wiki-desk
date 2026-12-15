"""결정론 문서 연결(P2a 식별자 등장 색인 + P2b 명시 참조 그래프). 순수 함수. LLM·입고 변경 없음.

query 결과마다 "같은 식별자를 다룬 이후 문서·참조하는/받는 문서·같은 사이클 문서"를 별도 칸(related)으로 알려 준다.
순위는 바꾸지 않는다 — 에이전트가 '당시 값 → 이후 값'이나 두 번째 근거 문서를 스스로 찾지 않아도 되게 하는 안내다.
연결은 원문에서 매 질의 다시 계산한다(카드 형식 불변, 원문 외 저장 없음).

TS `src/links.ts`의 이식. TS의 `Set`은 삽입 순서를 지키는 `dict[str, None]`으로 옮겼다.
"""
from __future__ import annotations

import functools
import re
from typing import Literal, NotRequired, TypedDict

from jscompat import JS_WS_CLASS, utf16_key, utf16_len

# 삽입 순서를 지키는 문자열 집합(TS Set<string>)
OrderedSet = dict[str, None]


class LinkDoc(TypedDict):
    """연결 계산 입력 1건. date = 파일명 YYMMDDHH(없으면 None)"""
    path: str
    date: str | None
    title: str
    lines: list[str]


RelatedReason = Literal["later_same_identifier", "refers_to", "referred_by", "same_cycle"]


class Related(TypedDict):
    path: str
    date: str | None
    title: str
    reason: RelatedReason
    via: str
    shared: NotRequired[list[str]]


class LinkIndex(TypedDict):
    docs: dict[str, LinkDoc]
    ids: dict[str, OrderedSet]
    # 연결에 쓰는 식별자(문서 빈도가 2 이상이고 흔하지 않은 것) → 등장 문서
    idDocs: dict[str, OrderedSet]
    refsOut: dict[str, OrderedSet]
    refsIn: dict[str, OrderedSet]
    cycleDocs: dict[str, OrderedSet]
    docCycles: dict[str, OrderedSet]


class Hit(TypedDict):
    path: str
    spanLines: list[str]


# 식별자 길이 범위: 2글자 이하는 우연 일치, 60자 초과는 문장·해시 조각
_ID_MIN_LEN = 3
_ID_MAX_LEN = 60
# 흔한 식별자 제외: 문서 수가 하한을 넘고 말뭉치의 이 비율보다 많이 나오면 연결 신호가 아니다(frontmatter 키·공통 명령 등)
_ID_DF_RATIO_MAX = 0.2
_ID_DF_FLOOR = 5
# 이후 문서 항목에 보여 줄 공유 식별자 최대 수(출력 길이 억제)
_SHARED_SHOWN = 3
_REASON_ORDER: tuple[RelatedReason, ...] = ("later_same_identifier", "refers_to", "referred_by", "same_cycle")

_BACKTICK = re.compile(f"`([^`{JS_WS_CLASS}]+)`")
# 구분자(. _ -)가 하나 이상 든 영문 시작 식별자. 앞뒤가 경로(/)·단어 문자면 제외(경로·URL 조각)
_BARE_ID = re.compile(r"(?<![A-Za-z0-9_./\-])([A-Za-z][A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)+)(?![A-Za-z0-9_/])")
_CYCLE_ID = re.compile(r"(?<![A-Za-z0-9_])(seed_[0-9a-f]{12}|interview_[0-9]{8}_[0-9]{6})(?![A-Za-z0-9])")
# 문서 파일명 줄기: prefix_YYMMDDHH (예: plan_26072715)
_DOC_STEM = re.compile(r"(?<![A-Za-z0-9])([a-z][a-z_]*_[0-9]{8})(?![0-9])")
_LETTER = re.compile("[A-Za-z]")
_STEM_TOKEN = re.compile(r"^[a-z][a-z_]*_[0-9]{8}\Z")
_CYCLE_TOKEN = re.compile(r"^(seed_[0-9a-f]{12}|interview_[0-9]{8}_[0-9]{6})\Z")
_TRAILING_PUNCT = re.compile(r"[.,:;]+\Z")
_STEM_FILE = re.compile(r"^([a-z][a-z_]*_[0-9]{8})(?:_|\.md\Z)")


def _is_reference_token(t: str) -> bool:
    """문서 줄기·사이클 ID는 식별자가 아니라 따로 다루는 참조다"""
    return _STEM_TOKEN.search(t) is not None or _CYCLE_TOKEN.search(t) is not None


def _keep_id(raw: str) -> str | None:
    t = _TRAILING_PUNCT.sub("", raw, count=1).lower()
    n = utf16_len(t)
    if n < _ID_MIN_LEN or n > _ID_MAX_LEN or _LETTER.search(t) is None:
        return None
    if "/" in t or "://" in t or _is_reference_token(t):
        return None
    return t


def extract_identifiers(lines: list[str]) -> OrderedSet:
    out: OrderedSet = {}
    for line in lines:
        for m in _BACKTICK.finditer(line):
            t = _keep_id(m.group(1))
            if t is not None:
                out[t] = None
        for m in _BARE_ID.finditer(line):
            t = _keep_id(m.group(1))
            if t is not None:
                out[t] = None
    return out


def extract_cycle_ids(lines: list[str]) -> OrderedSet:
    out: OrderedSet = {}
    for line in lines:
        for m in _CYCLE_ID.finditer(line):
            out[m.group(1)] = None
    return out


def _basename(p: str) -> str:
    return p[p.rfind("/") + 1:]


def _stem_map(paths: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for p in paths:
        m = _STEM_FILE.search(_basename(p))
        if m is None:
            continue
        out.setdefault(m.group(1), []).append(p)
    return out


def _doc_refs(lines: list[str], paths: list[str], stems: dict[str, list[str]], self_path: str) -> OrderedSet:
    text = "\n".join(lines)
    out: OrderedSet = {}
    for p in paths:
        if p != self_path and p in text:
            out[p] = None
    for m in _DOC_STEM.finditer(text):
        for p in stems.get(m.group(1), []):
            if p != self_path:
                out[p] = None
    return out


def extract_doc_refs(lines: list[str], paths: list[str], self_path: str) -> OrderedSet:
    """본문이 가리키는 다른 문서: 저장소 상대 경로 그대로, 또는 파일명 줄기(prefix_YYMMDDHH)"""
    return _doc_refs(lines, paths, _stem_map(paths), self_path)


def _push(m: dict[str, OrderedSet], k: str, v: str) -> None:
    m.setdefault(k, {})[v] = None


def build_link_index(docs: list[LinkDoc]) -> LinkIndex:
    paths = [d["path"] for d in docs]
    stems = _stem_map(paths)
    ids: dict[str, OrderedSet] = {}
    all_id_docs: dict[str, OrderedSet] = {}
    refs_out: dict[str, OrderedSet] = {}
    refs_in: dict[str, OrderedSet] = {}
    cycle_docs: dict[str, OrderedSet] = {}
    doc_cycles: dict[str, OrderedSet] = {}
    for d in docs:
        own = extract_identifiers(d["lines"])
        ids[d["path"]] = own
        for t in own:
            _push(all_id_docs, t, d["path"])
        refs = _doc_refs(d["lines"], paths, stems, d["path"])
        refs_out[d["path"]] = refs
        for r in refs:
            _push(refs_in, r, d["path"])
        cycles = extract_cycle_ids(d["lines"])
        doc_cycles[d["path"]] = cycles
        for c in cycles:
            _push(cycle_docs, c, d["path"])
    id_docs: dict[str, OrderedSet] = {}
    for t, found in all_id_docs.items():
        common = len(found) > _ID_DF_FLOOR and len(found) / len(docs) > _ID_DF_RATIO_MAX
        if len(found) >= 2 and not common:
            id_docs[t] = found
    return {"docs": {d["path"]: d for d in docs}, "ids": ids, "idDocs": id_docs, "refsOut": refs_out,
            "refsIn": refs_in, "cycleDocs": cycle_docs, "docCycles": doc_cycles}


def related_for(idx: LinkIndex, hits: list[Hit], max_items: int, query_tokens: list[str] | None = None) -> list[Related]:
    """결과 문서들의 관련 문서(최대 max_items개). 이유 우선순위: 이후 같은 식별자 → 참조 → 피참조 → 같은 사이클.

    이후 문서는 결과의 근거 구간(spanLines)에 나온 식별자를 공유하고 날짜가 더 늦은 문서만, 공유 식별자 수·최신순.
    구간 식별자 중 질의 토큰과 같은 것이 있으면 그것만 쓴다(질의 대상과 무관한 공통 설정 키로 엮이지 않게).
    결과에 이미 있는 문서는 넣지 않는다.
    """
    asked = set(query_tokens if query_tokens is not None else [])
    if max_items == 0:
        return []
    in_results = {h["path"] for h in hits}
    by_reason: dict[RelatedReason, list[Related]] = {r: [] for r in _REASON_ORDER}

    def item(path: str, reason: RelatedReason, via: str, shared: list[str] | None = None) -> Related:
        d = idx["docs"][path]
        out: Related = {"path": path, "date": d["date"], "title": d["title"], "reason": reason, "via": via}
        if shared is not None:
            out["shared"] = shared
        return out

    def date_of(p: str) -> bytes:
        return utf16_key(idx["docs"][p]["date"])

    def later_order(a: tuple[str, list[str]], b: tuple[str, list[str]]) -> int:
        # TS 비교 함수 그대로(동점 날짜는 1을 돌려 정렬기의 동작까지 같게 둔다)
        by_count = len(b[1]) - len(a[1])
        if by_count != 0:
            return by_count
        return -1 if date_of(b[0]) < date_of(a[0]) else 1

    for h in hits:
        self_doc = idx["docs"].get(h["path"])
        if self_doc is None:
            continue
        if self_doc["date"] is not None:
            own = idx["ids"][h["path"]]
            usable = [t for t in extract_identifiers(h["spanLines"]) if t in own and t in idx["idDocs"]]
            asked_ids = [t for t in usable if t in asked]
            span_ids = asked_ids if asked_ids else usable
            later: dict[str, list[str]] = {}
            self_date = utf16_key(self_doc["date"])
            for t in span_ids:
                for p in idx["idDocs"][t]:
                    d = idx["docs"][p]
                    if p == h["path"] or d["date"] is None or utf16_key(d["date"]) <= self_date:
                        continue
                    later[p] = [*later.get(p, []), t]
            ordered = sorted(later.items(), key=functools.cmp_to_key(later_order))
            for p, shared in ordered:
                by_reason["later_same_identifier"].append(
                    item(p, "later_same_identifier", h["path"], sorted(shared, key=utf16_key)[:_SHARED_SHOWN]))
        for p in sorted(idx["refsOut"].get(h["path"], {}), key=utf16_key):
            by_reason["refers_to"].append(item(p, "refers_to", h["path"]))
        for p in sorted(idx["refsIn"].get(h["path"], {}), key=utf16_key):
            by_reason["referred_by"].append(item(p, "referred_by", h["path"]))
        cycle: OrderedSet = {}
        for c in idx["docCycles"].get(h["path"], {}):
            for p in idx["cycleDocs"].get(c, {}):
                if p != h["path"]:
                    cycle[p] = None
        for p in sorted(cycle, key=utf16_key):
            by_reason["same_cycle"].append(item(p, "same_cycle", h["path"]))
    seen: set[str] = set()
    out: list[Related] = []
    for r in _REASON_ORDER:
        for it in by_reason[r]:
            if it["path"] in in_results or it["path"] in seen:
                continue
            seen.add(it["path"])
            out.append(it)
            if len(out) == max_items:
                return out
    return out
