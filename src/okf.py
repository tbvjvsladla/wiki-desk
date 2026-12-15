"""OKF 0.2 규칙 검사·무손실 왕복·포인터 카드 렌더/파싱. 원문은 읽기만 한다.

TS `src/okf.ts`의 이식.
"""
from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from typing import Literal, TypedDict, Union

from frontmatter import body_text, emit_yaml, split_frontmatter
from jscompat import JS_DOT, JS_WS_CLASS, is_safe_integer, js_items, trim
from types_ import Card, CheckIssue, WikiDeskError

# §3.1 예약 파일명
_INDEX_FILE = "index.md"
_LOG_FILE = "log.md"
# §8: 번들 루트 index.md에 허용되는 유일한 frontmatter 키(§12)
_ROOT_INDEX_KEYS = frozenset(["okf_version"])
# §10.2: runtime이 필수인 type
_ATTESTED_TYPE = "Attested Computation"
# §7 actor: 사람 확인은 `human:` 접두
_HUMAN_PREFIX = "human:"
# §9 로그 날짜 헤딩(ATX 2단계)
_LOG_HEADING_RE = re.compile(rf"^##[ \t]+({JS_DOT}*?)[ \t]*#*[ \t]*\Z")
_ISO_DATE_RE = re.compile(r"^([0-9]{4})-([0-9]{2})-([0-9]{2})\Z")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# OKF §5: 명시 UTC offset을 가진 ISO 8601 datetime
ISO_DATETIME_OFFSET_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})\Z")
# JS Date.UTC는 연도 0~99를 1900년대로 바꾸므로 그 범위의 날짜 문자열은 왕복하지 않는다
_DATE_UTC_FIRST_YEAR = 100

TrustTier = Literal["unverified", "machine-confirmed", "human-reviewed"]


def _is_mapping(v: object) -> bool:
    return isinstance(v, dict)


def _non_empty_string(v: object) -> bool:
    return isinstance(v, str) and trim(v) != ""


def _issue(code: str, path: str, detail: str) -> CheckIssue:
    return {"code": code, "path": path, "detail": detail}


def _base_name(rel: str) -> str:
    return rel[rel.rfind("/") + 1:]


def verified_events(data: dict[str, object]) -> list:
    """§5.2: verified 이벤트 목록. bare mapping은 1원소 리스트, 부재는 빈 리스트."""
    if "verified" not in data:
        return []
    v = data["verified"]
    return list(v) if isinstance(v, list) else [v]


def trust_tier(data: dict[str, object]) -> TrustTier:
    """§5.3: 신뢰 계층(권고 신호, 접근 제어 아님)."""
    events = verified_events(data)
    if not events:
        return "unverified"
    human = any(_is_mapping(e) and isinstance(e.get("by"), str) and e["by"].startswith(_HUMAN_PREFIX)
                for e in events)
    return "human-reviewed" if human else "machine-confirmed"


def _valid_iso_date(s: str) -> bool:
    m = _ISO_DATE_RE.search(s)
    if m is None:
        return False
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return y >= _DATE_UTC_FIRST_YEAR and 1 <= mo <= 12 and 1 <= d <= calendar.monthrange(y, mo)[1]


def _level2_headings(body: str) -> list[str]:
    """펜스 코드 밖의 `## ` 헤딩 텍스트 목록."""
    out: list[str] = []
    fence: str | None = None
    for raw in body.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        f = _FENCE_RE.search(line)
        if fence is not None:
            if (f is not None and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence)
                    and trim(line) == f.group(1)):
                fence = None
            continue
        if f is not None:
            fence = f.group(1)
            continue
        h = _LOG_HEADING_RE.search(line)
        if h is not None:
            out.append(h.group(1))
    return out


def _check_index(rel: str, data: dict[str, object] | None) -> list[CheckIssue]:
    if data is None:
        return []
    is_root = "/" not in rel
    extra = [k for k, _ in js_items(data) if not (is_root and k in _ROOT_INDEX_KEYS)]
    if not extra:
        return []
    return [_issue("okf.index_frontmatter", rel, f"index.md frontmatter 금지 키: {', '.join(extra)}")]


def _check_log(rel: str, body: str) -> list[CheckIssue]:
    return [_issue("okf.log_date", rel, f"로그 날짜 헤딩은 YYYY-MM-DD여야 함: {h}")
            for h in _level2_headings(body) if not _valid_iso_date(h)]


def _check_families(rel: str, data: dict[str, object]) -> list[CheckIssue]:
    out: list[CheckIssue] = []
    if not _non_empty_string(data.get("type")):
        out.append(_issue("okf.missing_type", rel, "type(비어있지 않은 문자열) 필수"))
    if "generated" in data:
        g = data["generated"]
        if not _is_mapping(g) or not _non_empty_string(g.get("by")):
            out.append(_issue("okf.generated_by", rel, "generated.by(actor) 필수"))
    for i, e in enumerate(verified_events(data)):
        if not _is_mapping(e) or not _non_empty_string(e.get("by")):
            out.append(_issue("okf.verified_by", rel, f"verified[{i}].by(actor) 필수"))
    if "sources" in data:
        sources = data["sources"]
        if not isinstance(sources, list):
            out.append(_issue("okf.sources_shape", rel, "sources는 리스트여야 함"))
        else:
            for i, s in enumerate(sources):
                if not _is_mapping(s) or not _non_empty_string(s.get("resource")):
                    out.append(_issue("okf.source_resource", rel, f"sources[{i}].resource 필수"))
    if data.get("type") == _ATTESTED_TYPE and not _non_empty_string(data.get("runtime")):
        out.append(_issue("okf.runtime_missing", rel, "Attested Computation은 runtime 필수"))
    return out


def check_concept(text: str, rel: str) -> list[CheckIssue]:
    """OKF 0.2 규칙 검사. unknown 키·type, 선택 필드 부재, 깨진 링크는 문제로 보지 않는다."""
    fm = split_frontmatter(text)
    if fm["kind"] == "error":
        return [_issue("okf.frontmatter_parse", rel, fm["error"])]
    data = fm["data"] if fm["kind"] == "ok" else None
    name = _base_name(rel)
    if name == _INDEX_FILE:
        return _check_index(rel, data)
    if name == _LOG_FILE:
        return _check_log(rel, body_text(text, fm))
    if data is None:
        return [_issue("okf.missing_frontmatter", rel, "concept 문서는 YAML frontmatter 필요")]
    return _check_families(rel, data)


def round_trip(text: str) -> str:
    """파싱→재출력. frontmatter는 의미 동등, 본문은 바이트 동일. frontmatter 없으면 원문 그대로."""
    fm = split_frontmatter(text)
    if fm["kind"] == "none":
        return text
    if fm["kind"] == "error":
        raise WikiDeskError(f"YAML 파싱 실패: {fm['error']}")
    return "---\n" + emit_yaml(fm["data"]) + "---\n" + body_text(text, fm)


# ---------------------------------------------------------------- 카드

# 카드 frontmatter 키 순서(설계 §6). 이 밖의 최상위 키는 Card.extra.
_CARD_KEYS = (
    "type", "title", "description", "resource", "tags", "generated", "authority",
    "source_meta", "source_meta_unknown", "needs_review", "review_reasons", "source_sha256",
)
_CARD_KEY_SET = frozenset(_CARD_KEYS)
_HEADING_BREAK_RE = re.compile(f"[{JS_WS_CLASS}]*\n[{JS_WS_CLASS}]*")


def render_card(card: Card) -> str:
    clash = [k for k, _ in js_items(card["extra"]) if k in _CARD_KEY_SET]
    if clash:
        raise WikiDeskError(f"extra 키가 카드 키와 겹침: {', '.join(clash)}")
    data: dict[str, object] = {k: card[k] for k in _CARD_KEYS}
    for k, v in js_items(card["extra"]):
        data[k] = v
    # 제목이 없으면 원문 경로를 표시용 헤딩으로 쓴다(값 생성 아님)
    title = card["title"]
    heading = _HEADING_BREAK_RE.sub(" ", title if title is not None else card["resource"])
    return f"---\n{emit_yaml(data)}---\n\n# {heading}\n\n- 원문: `{card['resource']}`\n"


def _is_string(v: object) -> bool:
    return isinstance(v, str)


def _is_string_or_null(v: object) -> bool:
    return v is None or _is_string(v)


def _is_string_list(v: object) -> bool:
    return isinstance(v, list) and all(_is_string(x) for x in v)


def _is_boolean(v: object) -> bool:
    return isinstance(v, bool)


def _is_iso_offset(v: object) -> bool:
    return isinstance(v, str) and ISO_DATETIME_OFFSET_RE.search(v) is not None


Shape = list[tuple[str, Callable[[object], bool]]]

_CARD_SHAPE: Shape = [
    ("type", _non_empty_string), ("title", _is_string_or_null), ("description", _is_string_or_null),
    ("resource", _non_empty_string), ("tags", _is_string_list), ("generated", _is_mapping),
    ("authority", _is_mapping), ("source_meta", _is_mapping), ("source_meta_unknown", _is_mapping),
    ("needs_review", _is_boolean), ("review_reasons", _is_string_list), ("source_sha256", _non_empty_string),
]
_GENERATED_SHAPE: Shape = [("by", _non_empty_string), ("at", _is_iso_offset)]
_AUTHORITY_SHAPE: Shape = [("document_type", _non_empty_string), ("authority_rank", is_safe_integer),
                           ("role", _non_empty_string)]


def _shape_violation(data: dict[str, object], shape: Shape, prefix: str) -> str | None:
    """형식에 어긋난 첫 키(prefix 포함). 모두 맞으면 None. 없는 키는 어느 검사도 통과하지 않는다."""
    bad = next((key for key, ok in shape if (key not in data or not ok(data[key]))), None)
    return None if bad is None else prefix + bad


def _card_invariant_violation(c: Card) -> str | None:
    """형식은 맞지만 있을 수 없는 카드인가(불변식). 사유 또는 None."""
    if c["needs_review"] != (len(c["review_reasons"]) > 0):
        shown = "true" if c["needs_review"] else "false"
        return f"카드 불변식 위반: needs_review({shown})와 review_reasons({len(c['review_reasons'])}건) 불일치"
    if c["type"] not in c["tags"]:
        return f"카드 불변식 위반: type({c['type']})이 tags에 없음"
    return None


def _to_card(data: dict[str, object]) -> Card:
    """형식 검사를 통과한 data → Card(복사)."""
    generated = data["generated"]
    authority = data["authority"]
    return {
        "type": data["type"],
        "title": data["title"],
        "description": data["description"],
        "resource": data["resource"],
        "tags": data["tags"],
        "generated": {"by": generated["by"], "at": generated["at"]},
        "authority": {
            "document_type": authority["document_type"],
            "authority_rank": authority["authority_rank"],
            "role": authority["role"],
        },
        "source_meta": data["source_meta"],
        "source_meta_unknown": data["source_meta_unknown"],
        "needs_review": data["needs_review"],
        "review_reasons": data["review_reasons"],
        "source_sha256": data["source_sha256"],
        "extra": {k: v for k, v in js_items(data) if k not in _CARD_KEY_SET},
    }


class CardOk(TypedDict):
    card: Card


class CardError(TypedDict):
    error: str


CardResult = Union[CardOk, CardError]


def try_parse_card(text: str, rel: str) -> CardResult:
    """카드 파싱(결과형). 모든 오류 메시지는 `{rel}: `로 시작한다."""
    def fail(detail: str) -> CardResult:
        return {"error": f"{rel}: {detail}"}

    fm = split_frontmatter(text)
    if fm["kind"] == "none":
        return fail("카드에 frontmatter 없음")
    if fm["kind"] == "error":
        return fail(f"카드 frontmatter 파싱 불가: {fm['error']}")
    data = fm["data"]
    bad = _shape_violation(data, _CARD_SHAPE, "")
    if bad is None:
        bad = _shape_violation(data["generated"], _GENERATED_SHAPE, "generated.")
    if bad is None:
        bad = _shape_violation(data["authority"], _AUTHORITY_SHAPE, "authority.")
    if bad is not None:
        return fail(f"카드 필드 형식 오류: {bad}")
    card = _to_card(data)
    broken = _card_invariant_violation(card)
    return {"card": card} if broken is None else fail(broken)


def parse_card(text: str, rel: str) -> Card:
    result = try_parse_card(text, rel)
    if "error" in result:
        raise WikiDeskError(result["error"])
    return result["card"]
