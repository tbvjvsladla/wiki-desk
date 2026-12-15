"""필드별 BM25 역색인 + 증분 캐시(JSON 문자열). 파일 시스템 접근 없음(순수 함수).

점수(문서 d, 질의 가중치 W = 토큰 → idf):
  score(d) = Σ_{t∈W} W(t) · Σ_f boost_f · tf_f(k1+1) / (tf_f + k1·(1 − b + b·len_f/avglen_f))
             + authorityRank(d) · authority_weight      (매칭 문서에만 가산)
- W는 호출자가 term_weights(index, query_tokens(groups))로 1회 계산해 score_query·find_spans에 함께 넘긴다.
  query_tokens가 모든 term group 토큰의 합집합(중복 제거)이므로 그룹 간 OR이며, 여러 그룹에 같은
  토큰이 나와도 1번만 센다 → 말바꿈 변형을 여러 그룹으로 보내도 공통 토큰이 부풀지 않는다.
- idf는 문서 단위 df(어느 필드든 등장)로 계산한다(BM25F 관례).

TS `src/index.ts`의 이식. TS의 `Map`은 삽입 순서 dict로 옮겼다(순회 순서가 float 합의 순서를 정한다).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TypedDict, Union

from fs_safety import SHA256_HEX
from jscompat import is_integer, js_items, parse_json, stringify, strict_equal, utf16_key
from tokenize_ import tokenize
from tree import scan_lines
from types_ import IndexDoc, SearchConfig, WikiDeskError

# 색인 필드 순서. tf·len 배열의 인덱스가 이 순서를 따른다.
FIELDS = ("title", "heading", "meta", "body")
F_TITLE = 0
F_HEADING = 1
F_META = 2
F_BODY = 3

# 캐시 포맷 버전. 토크나이저·필드 규칙이 바뀌면 올린다(불일치 시 전량 재색인).
INDEX_FORMAT_VERSION = 1

# BM25 idf의 표준 0.5 보정(Robertson–Spärck Jones). 조정 대상 아님.
IDF_SMOOTHING = 0.5

TermFreq = dict[str, int]


class TextPostings(TypedDict):
    """원문 텍스트에서만 파생되는 필드(heading·body). sha256가 같으면 재사용한다."""
    sha256: str
    heading: TermFreq
    body: TermFreq
    headingLen: int
    bodyLen: int


class IndexEntry(TypedDict):
    path: str
    sha256: str
    title: str
    authorityRank: int
    # FIELDS 순서의 필드별 토큰 수
    lens: list[int]


class Posting(TypedDict):
    """문서 1건의 토큰 1개 등장 정보. tf는 FIELDS 순서."""
    doc: int
    tf: list[int]


class Index(TypedDict):
    docs: list[IndexEntry]
    postings: dict[str, list[Posting]]
    avgLens: list[float]
    # 직렬화용 텍스트 파생 색인(docs와 같은 순서)
    text: list[TextPostings]


class Assembled(TypedDict):
    index: Index
    rebuilt: list[str]


class Scored(TypedDict):
    path: str
    score: float


class Loaded(TypedDict):
    index: Index
    json: str
    rebuilt: list[str]
    cacheReset: str | None


class _CacheOk(TypedDict):
    cache: dict[str, TextPostings]


class _CacheReset(TypedDict):
    reset: str


_CacheRead = Union[_CacheOk, _CacheReset]

# 캐시 dict에서 키가 없음을 나타내는 값(JS undefined)
_UNDEFINED = object()


def _count_into(tf: TermFreq, tokens: list[str]) -> int:
    for t in tokens:
        tf[t] = tf.get(t, 0) + 1
    return len(tokens)


def _index_text(doc: IndexDoc) -> TextPostings:
    scan = scan_lines(doc["lines"], doc["bodyStartLine"])
    kinds = scan["kinds"]
    headings = scan["headings"]
    heading: TermFreq = {}
    body: TermFreq = {}
    heading_len = 0
    body_len = 0
    for i in range(doc["bodyStartLine"] - 1, len(doc["lines"])):
        if kinds[i] == "heading":
            heading_len += _count_into(heading, tokenize(headings[i + 1]["title"]))
        else:
            body_len += _count_into(body, tokenize(doc["lines"][i]))
    return {"sha256": doc["sha256"], "heading": heading, "body": body, "headingLen": heading_len, "bodyLen": body_len}


def _assemble(docs: list[IndexDoc], cache: Mapping[str, TextPostings]) -> Assembled:
    rebuilt: list[str] = []
    entries: list[IndexEntry] = []
    texts: list[TextPostings] = []
    postings: dict[str, list[Posting]] = {}
    seen: set[str] = set()
    len_sums = [0 for _ in FIELDS]
    for doc in docs:
        if doc["path"] in seen:
            raise WikiDeskError(f"색인 입력 경로 중복: {doc['path']}")
        seen.add(doc["path"])
        cached = cache.get(doc["path"])
        if cached is not None and cached["sha256"] == doc["sha256"]:
            text = cached
        else:
            text = _index_text(doc)
            rebuilt.append(doc["path"])
        # title·meta는 카드/계약에서 오므로(원문 sha와 무관) 매번 새로 센다
        title: TermFreq = {}
        meta: TermFreq = {}
        lens = [0 for _ in FIELDS]
        lens[F_TITLE] = _count_into(title, tokenize(doc["title"]))
        lens[F_META] = _count_into(meta, tokenize(doc["metaText"]))
        lens[F_HEADING] = text["headingLen"]
        lens[F_BODY] = text["bodyLen"]
        doc_no = len(entries)
        merged: dict[str, list[int]] = {}
        field_tfs = ((F_TITLE, title), (F_HEADING, text["heading"]), (F_META, meta), (F_BODY, text["body"]))
        for f, tf in field_tfs:
            for t, c in tf.items():
                row = merged.get(t)
                if row is None:
                    row = [0 for _ in FIELDS]
                    merged[t] = row
                row[f] = c
        for t, row in merged.items():
            postings.setdefault(t, []).append({"doc": doc_no, "tf": row})
        for f in range(len(FIELDS)):
            len_sums[f] += lens[f]
        entries.append({"path": doc["path"], "sha256": doc["sha256"], "title": doc["title"],
                        "authorityRank": doc["authorityRank"], "lens": lens})
        texts.append(text)
    avg_lens = [0 if len(entries) == 0 else s / len(entries) for s in len_sums]
    return {"index": {"docs": entries, "postings": postings, "avgLens": avg_lens, "text": texts}, "rebuilt": rebuilt}


def build_index(docs: list[IndexDoc]) -> Index:
    """전량 색인"""
    return _assemble(docs, {})["index"]


def _idf(n: int, df: int) -> float:
    """BM25 idf(문서 단위 df)"""
    return math.log(1 + (n - df + IDF_SMOOTHING) / (df + IDF_SMOOTHING))


def term_weights(index: Index, tokens: list[str]) -> dict[str, float]:
    """질의 토큰 → idf. 색인에 없는 토큰은 빠진다(어디에도 매칭될 수 없음). score_query·find_spans 공용 가중치."""
    out: dict[str, float] = {}
    for t in tokens:
        postings = index["postings"].get(t)
        if postings is not None:
            out[t] = _idf(len(index["docs"]), len(postings))
    return out


def score_query(index: Index, weights: Mapping[str, float], cfg: SearchConfig) -> list[Scored]:
    """매칭 문서 전체를 점수 내림차순(동점은 경로 오름차순)으로. 개수 제한은 호출자가 한다."""
    k1 = cfg["bm25_k1"]
    b = cfg["bm25_b"]
    boosts = [cfg["field_boost"][f] for f in FIELDS]
    scores: dict[int, float] = {}
    for t, w in weights.items():
        for p in index["postings"][t]:
            lens = index["docs"][p["doc"]]["lens"]
            s = 0
            for f in range(len(FIELDS)):
                tf = p["tf"][f]
                if tf == 0:
                    continue
                norm = 1 - b + (b * lens[f]) / index["avgLens"][f]
                s += boosts[f] * w * ((tf * (k1 + 1)) / (tf + k1 * norm))
            scores[p["doc"]] = scores.get(p["doc"], 0) + s
    ranked: list[Scored] = [
        {"path": index["docs"][d]["path"], "score": s + index["docs"][d]["authorityRank"] * cfg["authority_weight"]}
        for d, s in scores.items()
    ]
    return sorted(ranked, key=lambda r: (-r["score"], utf16_key(r["path"])))


def serialize_index(index: Index) -> str:
    """텍스트 파생 색인만 담은 압축 JSON. title·meta·authority는 매 로드 시 다시 계산하므로 넣지 않는다."""
    file = {
        "v": INDEX_FORMAT_VERSION,
        "docs": [
            {"p": d["path"], "h": t["sha256"], "l": [t["headingLen"], t["bodyLen"]], "t": [t["heading"], t["body"]]}
            for d, t in zip(index["docs"], index["text"])
        ],
    }
    return stringify(file)


def _is_non_neg_int(v: object) -> bool:
    return is_integer(v) and v >= 0


def _is_tf_record(v: object) -> bool:
    return isinstance(v, dict) and all(_is_non_neg_int(c) for _, c in js_items(v))


def _sum_of(tf: Mapping[str, int]) -> int:
    s = 0
    for _, c in js_items(tf):
        s += c
    return s


def _read_cache(json: str) -> _CacheRead:
    """캐시 JSON 형태 검사. 위반은 예외가 아니라 재색인 사유(reset)로 돌려준다."""
    try:
        file = parse_json(json)
    except ValueError as err:
        # 캐시는 원문에서 언제든 다시 만들 수 있는 파생물이다. 이 한 곳만 복구 경계로 두고, 사유를 cacheReset으로 표면화한다.
        return {"reset": f"캐시 JSON 문법 오류: {err}"}
    if not isinstance(file, dict):
        return {"reset": "캐시 최상위가 객체가 아니다"}
    version = file.get("v", _UNDEFINED)
    if not strict_equal(version, INDEX_FORMAT_VERSION):
        shown = "undefined" if version is _UNDEFINED else stringify(version)
        return {"reset": f"캐시 포맷 버전 불일치: {shown} ≠ {INDEX_FORMAT_VERSION}"}
    docs = file.get("docs")
    if not isinstance(docs, list):
        return {"reset": "캐시 docs가 배열이 아니다"}
    cache: dict[str, TextPostings] = {}
    for i, d in enumerate(docs):
        at = f"캐시 docs[{i}]"
        if not isinstance(d, dict):
            return {"reset": f"{at}: 객체 필요"}
        p, h, lens, t = d.get("p"), d.get("h"), d.get("l"), d.get("t")
        if not isinstance(p, str):
            return {"reset": f"{at}.p: 문자열 필요"}
        if p in cache:
            return {"reset": f"{at}.p: 경로 중복 {p}"}
        if not isinstance(h, str) or SHA256_HEX.search(h) is None:
            return {"reset": f"{at}.h: 64자리 16진수 필요"}
        if not isinstance(t, list) or len(t) != 2 or not all(_is_tf_record(x) for x in t):
            return {"reset": f"{at}.t: 비음수 정수 tf 객체 2개 필요"}
        if not isinstance(lens, list) or len(lens) != 2 or not all(_is_non_neg_int(x) for x in lens):
            return {"reset": f"{at}.l: 비음수 정수 2개 필요"}
        heading_tf, body_tf = t
        if not strict_equal(lens[0], _sum_of(heading_tf)) or not strict_equal(lens[1], _sum_of(body_tf)):
            return {"reset": f"{at}.l: tf 합계와 다르다"}
        cache[p] = {
            "sha256": h,
            "heading": dict(js_items(heading_tf)),
            "body": dict(js_items(body_tf)),
            "headingLen": lens[0],
            "bodyLen": lens[1],
        }
    return {"cache": cache}


def load_or_rebuild(cached_json: str | None, docs: list[IndexDoc]) -> Loaded:
    """캐시 JSON(없으면 None)으로 색인 복원.

    sha256가 같은 문서는 캐시 posting을 재사용하고, 변경·신규 문서만 재색인(rebuilt), 사라진 문서는 버린다.
    코퍼스 통계(df·avglen)는 항상 새로 계산. 캐시가 깨졌거나 형태가 틀리면 전량 재색인하고
    그 사유를 cacheReset에 담는다(정상이면 None).
    """
    read: _CacheRead = {"cache": {}} if cached_json is None else _read_cache(cached_json)
    cache_reset = read["reset"] if "reset" in read else None
    cache = read["cache"] if "cache" in read else {}
    assembled = _assemble(docs, cache)
    rebuilt = assembled["rebuilt"]
    # 재색인·삭제·리셋이 없으면 캐시 문서 집합이 그대로다 → 재직렬화(질의 시간의 대부분)를 생략하고 기존 JSON을 돌려준다
    unchanged = cached_json is not None and cache_reset is None and len(rebuilt) == 0 and len(cache) == len(docs)
    json = cached_json if unchanged else serialize_index(assembled["index"])
    return {"index": assembled["index"], "json": json, "rebuilt": rebuilt, "cacheReset": cache_reset}
