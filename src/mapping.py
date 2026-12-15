"""원문 frontmatter → OKF 포인터 카드 매핑. 값은 원문 복사만 하며 생성·요약하지 않는다.

TS `src/mapping.ts`의 이식.
"""
from __future__ import annotations

from typing import TypedDict, Union

from jscompat import compile_js_regex, deep_strict_equal, js_regex_groups, js_items, stringify, trim
from okf import ISO_DATETIME_OFFSET_RE
from types_ import AuthorityClass, Card, Contract, Frontmatter, SourceDoc, WikiDeskError

# 카드 최상위 슬롯으로 올라가는 정본 키(별칭은 계약 frontmatter_aliases가 정한다)
_TITLE_KEY = "title"
_DESCRIPTION_KEY = "description"
_DOC_TYPE_KEY = "document_type"
_SLOT_KEYS = (_TITLE_KEY, _DESCRIPTION_KEY, _DOC_TYPE_KEY)
# 원문 tags 정본 키: 문자열 원소를 카드 tags에 합친다
_TAGS_KEY = "tags"
# 파일명 규칙 정규식이 가져야 할 named group(contract도 로드 시 검사)
FILENAME_GROUPS = ("prefix", "yymmddhh", "title")
# 카드 생산자 actor(OKF §7: 자동 처리는 process: 접두, human: 금지).
# 카드 바이트가 TS 구현과 같아야 하므로 TS와 같은 값을 쓴다(py-port §12).
PRODUCER_ACTOR = "process:wiki-desk-ts"


class MappedFrontmatter(TypedDict):
    source_meta: dict[str, object]
    source_meta_unknown: dict[str, object]
    title: str | None
    description: str | None
    docType: str | None
    # 같은 정본 키에 서로 다른 값이 온 원문 키(또는 비문자열 슬롯 값) — 값은 source_meta_unknown에 원형 보존
    conflicts: list[str]
    # 빈/공백 문자열이라 None으로 본 슬롯의 원문 키
    blanks: list[str]


def build_alias_map(aliases: dict[str, list[str]]) -> dict[str, str]:
    """별칭 → 정본 역맵(슬롯 키·정본 키는 자기 자신). 한 이름이 두 정본에 걸리면 계약 오류."""
    rev: dict[str, str] = {}

    def claim(name: str, canonical: str) -> None:
        prev = rev.get(name)
        if prev is not None and prev != canonical:
            raise WikiDeskError(f"frontmatter_aliases 중복 별칭: {name} ({prev}, {canonical})")
        rev[name] = canonical

    for k in _SLOT_KEYS:
        claim(k, k)
    for canonical, names in js_items(aliases):
        claim(canonical, canonical)
        for n in names:
            claim(n, canonical)
    return rev


def map_frontmatter(data: dict[str, object], aliases: dict[str, list[str]]) -> MappedFrontmatter:
    rev = build_alias_map(aliases)
    slots: dict[str, str | None] = {_TITLE_KEY: None, _DESCRIPTION_KEY: None, _DOC_TYPE_KEY: None}
    source_meta: dict[str, object] = {}
    source_meta_unknown: dict[str, object] = {}
    conflicts: list[str] = []
    blanks: list[str] = []
    for key, value in js_items(data):
        canonical = rev.get(key)
        if canonical is None:
            source_meta_unknown[key] = value
            continue
        if canonical in _SLOT_KEYS:
            if value is None:
                continue  # None = 값 없음
            if isinstance(value, str) and trim(value) == "":
                blanks.append(key)
                continue
            current = slots[canonical]
            if isinstance(value, str) and (current is None or current == value):
                slots[canonical] = value
                continue
            source_meta_unknown[key] = value
            conflicts.append(key)
            continue
        if canonical not in source_meta:
            source_meta[canonical] = value
        elif not deep_strict_equal(source_meta[canonical], value):
            source_meta_unknown[key] = value
            conflicts.append(key)
    return {
        "source_meta": source_meta,
        "source_meta_unknown": source_meta_unknown,
        "title": slots[_TITLE_KEY],
        "description": slots[_DESCRIPTION_KEY],
        "docType": slots[_DOC_TYPE_KEY],
        "conflicts": conflicts,
        "blanks": blanks,
    }


class PathMismatch(TypedDict):
    matches: bool  # False


class PathMatch(TypedDict):
    matches: bool  # True
    prefix: str
    yymmddhh: str
    koTitle: str


PathInference = Union[PathMismatch, PathMatch]


def infer_from_path(rel: str, filename_pattern: str) -> PathInference:
    """파일명(경로의 마지막 조각)을 계약 정규식으로 해석. 필수 group이 빠진 매치는 불일치. 한글제목의 `_`는 공백으로."""
    name = rel[rel.rfind("/") + 1:]
    groups = js_regex_groups(compile_js_regex(filename_pattern), name)
    if groups is None:
        return {"matches": False}
    missing = [g for g in FILENAME_GROUPS if g not in groups]
    if missing:
        raise WikiDeskError(f"filename_pattern에 named group 필요: {', '.join(missing)}")
    prefix, yymmddhh, title = groups["prefix"], groups["yymmddhh"], groups["title"]
    if prefix is None or yymmddhh is None or title is None:
        return {"matches": False}
    return {"matches": True, "prefix": prefix, "yymmddhh": yymmddhh, "koTitle": title.replace("_", " ")}


def _non_empty(v: str | None) -> bool:
    return v is not None and trim(v) != ""


class _Tags(TypedDict):
    tags: list[str]
    problem: str | None


def _read_tags(v: object) -> _Tags:
    """원문 tags 값 → 문자열 tag 목록 + 문제 사유(없으면 None). None·부재(None으로 넘어온다)는 값 없음."""
    if v is None:
        return {"tags": [], "problem": None}
    if not isinstance(v, list):
        return {"tags": [], "problem": f"tags가 리스트가 아님: {stringify(v)}"}
    tags = [t for t in v if isinstance(t, str)]
    bad = [t for t in v if not isinstance(t, str)]
    problem = None if not bad else f"tags 원소가 문자열이 아님: {', '.join(stringify(t) for t in bad)}"
    return {"tags": tags, "problem": problem}


def build_card(
    src: SourceDoc,
    fm: Frontmatter,
    contract: Contract,
    authority: AuthorityClass,
    now_iso: str,
    decode_error: str | None,
) -> Card:
    if ISO_DATETIME_OFFSET_RE.search(now_iso) is None:
        raise WikiDeskError(f"nowIso는 UTC offset 포함 ISO 8601이어야 함: {now_iso}")
    inferred = infer_from_path(src["path"], contract["filename_pattern"])
    reasons: list[str] = []
    if decode_error is not None:
        reasons.append(f"원문 UTF-8 디코딩 불가: {decode_error}")
    if not inferred["matches"]:
        reasons.append(f"파일명 규칙 위반: {src['path']}")
    if fm["kind"] == "error":
        reasons.append(f"frontmatter 파싱 불가: {fm['error']}")

    # 파싱 불가·frontmatter 없음이면 빈 data → source_meta/source_meta_unknown 빈 객체, 제목은 파일명 추론
    data = fm["data"] if fm["kind"] == "ok" else {}
    mapped = map_frontmatter(data, contract["frontmatter_aliases"])
    for key in mapped["conflicts"]:
        reasons.append(f"frontmatter 키 충돌(원형은 source_meta_unknown): {key}")
    for key in mapped["blanks"]:
        reasons.append(f"frontmatter 값이 비어 있음: {key}")
    # tags는 별칭 등록 여부와 무관: 등록됐으면 source_meta(별칭 흡수 결과), 아니면 원문 키
    tag_source = mapped["source_meta"] if _TAGS_KEY in mapped["source_meta"] else data
    source_tags = _read_tags(tag_source.get(_TAGS_KEY))
    if source_tags["problem"] is not None:
        reasons.append(source_tags["problem"])

    # OKF type: 원문 document_type → 파일명 접두사 → 계약 authority.document_type
    candidates = [mapped["docType"], inferred["prefix"] if inferred["matches"] else None, authority["document_type"]]
    card_type = next((v for v in candidates if _non_empty(v)), None)
    if card_type is None:
        raise WikiDeskError(f"type 도출 불가(계약 authority.document_type 비어 있음): {src['path']}")

    title = mapped["title"]
    if title is None and inferred["matches"] and trim(inferred["koTitle"]) != "":
        title = inferred["koTitle"]
    return {
        "type": card_type,
        "title": title,
        "description": mapped["description"],
        "resource": src["path"],
        "tags": list(dict.fromkeys([card_type, *source_tags["tags"]])),
        "generated": {"by": PRODUCER_ACTOR, "at": now_iso},
        "authority": {"document_type": authority["document_type"], "authority_rank": authority["authority_rank"],
                      "role": authority["role"]},
        "source_meta": mapped["source_meta"],
        "source_meta_unknown": mapped["source_meta_unknown"],
        "needs_review": len(reasons) > 0,
        "review_reasons": reasons,
        "source_sha256": src["sha256"],
        "extra": {},
    }
