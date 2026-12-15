"""결정론 용어집: `<wiki_dir>/glossary.json`(선택 파일) 검증, 말뭉치 괄호 병기 쌍 추출, 질의 확장. 순수 함수.

파일이 없으면 호출자가 확장하지 않는다(no-op). 파일이 있으면 형식을 엄격히 검증하고 위반은 예외로 낸다.
묶음(bundle) = 같은 개념의 표기 목록. 질의 term group에 한 표기가 토큰 단위로 들어 있으면
같은 묶음의 다른 표기를 추가 term group으로 붙인다(그룹 간 OR — query_tokens 규칙 그대로).

TS `src/glossary.ts`의 이식.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import TypedDict

from jscompat import JS_WS_CLASS, js_items, parse_json, strict_equal, stringify, trim
from tokenize_ import normalize, tokenize
from tree import scan_lines
from types_ import WikiDeskError

GLOSSARY_FILE = "glossary.json"
_SCHEMA_VERSION = 1
_KEYS = ("schema_version", "auto_extract", "manual")
# 한 묶음의 최소 표기 수(자기 자신 + 다른 표기 하나 이상)
_MIN_BUNDLE = 2


class Glossary(TypedDict):
    auto_extract: bool
    manual: list[list[str]]


# init --apply가 만드는 기본 용어집: 자동 추출을 켜고 수동 묶음은 비운다(프로젝트가 필요하면 manual을 편집).
DEFAULT_GLOSSARY = stringify({"schema_version": _SCHEMA_VERSION, "auto_extract": True, "manual": []}) + "\n"

# 자동 추출 쌍에서 예시 괄호("서버(vLLM)"처럼 일반어 뒤에 예시를 단 괄호)를 걸러내는 기준.
# 값은 개발 분할에서 사전등록 격자로 고른다(plan_26102420 설계 §5.4) — 조정 대상이 아니라 고정 상수다.
# 한글 쪽 최소 음절 수: 2음절 일반어(없음·서버·채점)는 예시 괄호가 대부분이다
MIN_KO_SYLLABLES = 3
# 한글 쪽이 말뭉치 문서의 이 비율보다 많이 나오면 일반어로 본다
DF_RATIO_MAX = 0.05
# 문서 빈도 판정의 하한: 이 문서 수 미만이면 비율과 무관하게 일반어로 보지 않는다(작은 말뭉치 보호)
DF_FLOOR = 5


class CommonFilter(TypedDict):
    minKoSyllables: int
    dfRatioMax: float
    dfFloor: int


COMMON_FILTER: CommonFilter = {"minKoSyllables": MIN_KO_SYLLABLES, "dfRatioMax": DF_RATIO_MAX, "dfFloor": DF_FLOOR}

# 괄호 병기 쌍. 괄호 바로 앞(공백 없이)에 붙은 표기와 괄호 안 표기가 서로 다른 문자 체계일 때만 쌍으로 본다.
# 영문 쪽은 글자·'_'·'-'만 허용한다: 숫자·'.'·'/'가 든 괄호(버전·모델명·경로·단계 번호)는 번역어가 아니라 예시다.
# 한글(English): 한글 2자 이상 + 영문 1~4단어
_KO_EN = re.compile(r"([가-힣]{2,})\(([A-Za-z][A-Za-z_-]+(?: [A-Za-z][A-Za-z_-]*){0,3})\)")
# English(한글): 단어 경계에서 시작하는 영문 2자 이상 + 한글 1~3어절
_EN_KO = re.compile(r"(?<![A-Za-z0-9_\-./])([A-Za-z][A-Za-z_-]+)\(([가-힣]{2,}(?: [가-힣]+){0,2})\)")
_HANGUL = re.compile("[가-힣]")
_WS_RUN = re.compile(f"[{JS_WS_CLASS}]+")


def _fail(why: str) -> WikiDeskError:
    return WikiDeskError(f"glossary.json: {why}")


def parse_glossary(text: str) -> Glossary:
    try:
        raw = parse_json(text)
    except ValueError as err:
        # 외부 입력 오류에 파일명을 붙여 다시 던진다(삼키지 않음).
        raise WikiDeskError(f"glossary.json: JSON 문법 오류 — {err}") from err
    if not isinstance(raw, dict):
        raise _fail("JSON 객체여야 한다")
    for key, _ in js_items(raw):
        if key not in _KEYS:
            raise _fail(f"알 수 없는 키 {key}")
    if not strict_equal(raw.get("schema_version"), _SCHEMA_VERSION):
        raise _fail(f"schema_version은 {_SCHEMA_VERSION}이어야 한다")
    if not isinstance(raw.get("auto_extract"), bool):
        raise _fail("auto_extract는 true/false여야 한다")
    manual = raw.get("manual")
    if not isinstance(manual, list):
        raise _fail("manual은 목록이어야 한다")
    for i, bundle in enumerate(manual):
        if not isinstance(bundle, list) or len(bundle) < _MIN_BUNDLE:
            raise _fail(f"manual[{i}]은 표기 {_MIN_BUNDLE}개 이상의 목록이어야 한다")
        for v in bundle:
            if not isinstance(v, str) or trim(v) == "":
                raise _fail(f"manual[{i}]에 비어 있지 않은 문자열만 둔다")
    return {"auto_extract": raw["auto_extract"], "manual": manual}


def extract_pairs(lines: list[str], body_start_line: int) -> list[list[str]]:
    """본문(펜스 코드·frontmatter 제외)의 괄호 병기 쌍. 정규화 기준으로 처음 나온 쌍만, 처음 표기 그대로."""
    kinds = scan_lines(lines, body_start_line)["kinds"]
    seen: set[str] = set()
    out: list[list[str]] = []

    def keep(a: str, b: str) -> None:
        key = f"{normalize(a)}\u0000{normalize(b)}"
        if key in seen:
            return
        seen.add(key)
        out.append([a, b])

    for i, line in enumerate(lines):
        kind = kinds[i]
        if kind is None or kind in ("fence", "code"):
            continue
        for m in _KO_EN.finditer(line):
            keep(m.group(1), m.group(2))
        for m in _EN_KO.finditer(line):
            keep(m.group(1), m.group(2))
    return out


def filter_unambiguous(pairs: list[list[str]]) -> list[list[str]]:
    """말뭉치 전체의 쌍에서 모호한 것을 버린다: 한 표기(정규화)가 둘 이상의 상대 표기와 짝지어지면 그 표기가 든 쌍은 모두 제외.

    괄호가 번역 대신 예시·설명으로 쓰인 경우("모델(…)"이 여러 이름과 짝)를 걸러낸다. 같은 쌍은 처음 표기로 합친다.
    """
    partners: dict[str, set[str]] = {}
    for a, b in pairs:
        na = normalize(a)
        nb = normalize(b)
        partners.setdefault(na, set()).add(nb)
        partners.setdefault(nb, set()).add(na)
    seen: set[str] = set()
    out: list[list[str]] = []
    for a, b in pairs:
        na = normalize(a)
        nb = normalize(b)
        if len(partners[na]) > 1 or len(partners[nb]) > 1:
            continue
        key = f"{na}\u0000{nb}"
        if key in seen:
            continue
        seen.add(key)
        out.append([a, b])
    return out


def filter_common(pairs: list[list[str]], df: Callable[[str], int], n_docs: int,
                  opt: CommonFilter = COMMON_FILTER) -> list[list[str]]:
    """일반어 쌍 제거(P4d). 쌍의 한글 쪽(한글이 든 표기)이 짧거나(음절 수 < minKoSyllables)
    말뭉치 문서 빈도가 하한·비율을 모두 넘으면 번역 쌍이 아니라 예시 괄호로 보고 버린다.
    df: 한글 표기 → 그 표기가 나오는 문서 수, n_docs: 말뭉치 문서 수.
    """
    def keep(pair: list[str]) -> bool:
        ko = next((v for v in pair if _HANGUL.search(v)), None)
        if ko is None:
            return True
        if len(_WS_RUN.sub("", ko)) < opt["minKoSyllables"]:
            return False
        n = df(ko)
        return not (n >= opt["dfFloor"] and n / n_docs > opt["dfRatioMax"])

    return [pair for pair in pairs if keep(pair)]


class Expanded(TypedDict):
    groups: list[str]
    added: list[str]


def expand_terms(groups: list[str], bundles: list[list[str]]) -> Expanded:
    """term group 집합을 묶음으로 확장. 표기의 모든 토큰이 그룹 토큰에 있으면 일치로 본다(부분 문자열 우연 일치 배제)."""
    group_tokens = [set(tokenize(g)) for g in groups]
    present = {normalize(g) for g in groups}
    added: list[str] = []

    def matches(variant: str) -> bool:
        toks = tokenize(variant)
        return len(toks) > 0 and any(all(t in tokens for t in toks) for tokens in group_tokens)

    for bundle in bundles:
        if not any(matches(v) for v in bundle):
            continue
        for v in bundle:
            key = normalize(v)
            # 질의가 이미 덮는 표기(일치한 표기 자신 포함)는 다시 붙이지 않는다
            if key in present or matches(v):
                continue
            present.add(key)
            added.append(v)
    return {"groups": [*groups, *added], "added": added}
