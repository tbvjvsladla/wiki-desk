"""문서 안에서 읽을 구간(span) 고르기. 순수 함수.

1) 본문을 블록으로 나눈다: 빈 줄로 구분된 문단, 펜스 코드는 통째로 한 블록.
   헤딩 줄은 항상 블록을 끊으며(섹션 경계를 넘지 않음), 헤딩은 바로 뒤 첫 블록에 붙는다
   (헤딩만 매칭돼도 그 섹션 첫 내용이 함께 나오도록).
2) 블록마다 창 1개를 고른다. 창 폭 = min(블록 길이, span_max_lines)로 블록 안에서는 모두 같고,
   블록이 더 길면 창을 미끄러뜨려 최고점 창을 고른다(블록 안 동점은 앞선 창).
3) 창 점수 = Σ_t idf(t) · tf(k1+1)/(tf+k1)  (질의 토큰별 포화 tf; 같은 토큰 반복보다 서로 다른
   질의 토큰을 많이 덮는 창이 이긴다).
4) 블록끼리는 겹치지 않으므로 블록별 창을 점수순으로 정렬해 상위 spans_per_result개를 반환한다.
   블록 간 동점이면 줄 수가 적은 창(밀도↑), 그다음 앞선 창.
   search.span_group_coverage = true면 첫 구간은 같고, 둘째부터는 아직 덮지 않은 질의 그룹을 더 많이 덮는 창을 먼저 고른다
   (같은 그룹만 반복해 덮는 창 대신 다른 대상의 근거 구간을 보여 준다). 그룹 = term group의 토큰 집합.
줄 번호는 원문 파일 기준 1-based(end 포함)이며 frontmatter 줄도 센다.

TS `src/query.ts`의 이식.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import NotRequired, TypedDict

from tokenize_ import normalize, tokenize
from tree import heading_path_at, scan_lines
from types_ import HeadingNode, IndexDoc, SearchConfig, Section, Span


class Block(TypedDict):
    start: int
    end: int


class Candidate(TypedDict):
    start: int
    end: int
    score: float
    tokens: NotRequired[set[str]]


class _OpenBlock(TypedDict):
    start: int
    last: int
    headingOnly: bool


LineMatch = dict[str, int] | None


def split_blocks(lines: list[str], body_start_line: int) -> list[Block]:
    """본문 블록 분할(1-based 줄 번호, 끝의 빈 줄 제외)"""
    kinds = scan_lines(lines, body_start_line)["kinds"]
    blocks: list[Block] = []
    cur: _OpenBlock | None = None
    in_fence = False

    def flush() -> None:
        nonlocal cur
        if cur is not None:
            blocks.append({"start": cur["start"], "end": cur["last"]})
        cur = None

    for i in range(body_start_line - 1, len(lines)):
        n = i + 1
        kind = kinds[i]
        if kind == "fence" and in_fence:
            # 닫는 펜스: 코드 블록 종료
            cur["last"] = n
            in_fence = False
            flush()
            continue
        if kind == "heading":
            flush()
            cur = {"start": n, "last": n, "headingOnly": True}
            continue
        if kind == "blank":
            if cur is not None and not cur["headingOnly"]:
                flush()
            continue
        if kind == "fence":
            # 여는 펜스: 앞 문단을 끊고(헤딩만 있으면 붙임) 코드 블록 시작
            if cur is not None and not cur["headingOnly"]:
                flush()
            in_fence = True
        if cur is None:
            cur = {"start": n, "last": n, "headingOnly": False}
        cur["last"] = n
        cur["headingOnly"] = False
    flush()
    return blocks


def _window_score(counts: Mapping[str, int], weights: Mapping[str, float], k1: float) -> float:
    s = 0
    for t, tf in counts.items():
        if tf > 0:
            s += weights[t] * ((tf * (k1 + 1)) / (tf + k1))
    return s


def _line_matches(line: str, weights: Mapping[str, float]) -> LineMatch:
    """줄별 질의 토큰 빈도. 질의 토큰이 부분 문자열로도 없는 줄은 토큰화를 건너뛴다(토큰은 정규화 문자열의 부분 문자열)."""
    norm = normalize(line)
    if not any(t in norm for t in weights):
        return None
    m: dict[str, int] = {}
    for t in tokenize(line):
        if t in weights:
            m[t] = m.get(t, 0) + 1
    return None if len(m) == 0 else m


def _add(counts: dict[str, int], m: LineMatch, sign: int) -> None:
    if m is None:
        return
    for t, c in m.items():
        counts[t] = counts.get(t, 0) + sign * c


def _best_window(block: Block, matches: list[LineMatch], weights: Mapping[str, float],
                 cfg: SearchConfig) -> Candidate | None:
    length = block["end"] - block["start"] + 1
    width = int(min(length, cfg["span_max_lines"]))
    counts: dict[str, int] = {}

    def at(n: int) -> LineMatch:
        return matches[n - block["start"]]

    for n in range(block["start"], block["start"] + width):
        _add(counts, at(n), 1)
    best: Candidate = {"start": block["start"], "end": block["start"] + width - 1,
                       "score": _window_score(counts, weights, cfg["bm25_k1"])}
    s = block["start"] + 1
    while s + width - 1 <= block["end"]:
        _add(counts, at(s - 1), -1)
        _add(counts, at(s + width - 1), 1)
        score = _window_score(counts, weights, cfg["bm25_k1"])
        if score > best["score"]:
            best = {"start": s, "end": s + width - 1, "score": score}
        s += 1
    return best if best["score"] > 0 else None


def _by_group_coverage(cands: list[Candidate], groups: list[list[str]], n: int) -> list[Candidate]:
    """탐욕 선택: 첫 구간은 최고점, 그다음부터 아직 덮지 않은 그룹 수가 가장 많은 것(동점이면 점수순). cands는 점수순 정렬 상태"""
    left = list(cands)
    covered: set[int] = set()
    out: list[Candidate] = []

    def gain(c: Candidate) -> int:
        return len([g for i, g in enumerate(groups) if i not in covered and any(t in c["tokens"] for t in g)])

    while len(out) < n and len(left) > 0:
        best = 0
        if len(out) > 0:
            for i in range(1, len(left)):
                if gain(left[i]) > gain(left[best]):
                    best = i
        c = left.pop(best)
        for i, g in enumerate(groups):
            if any(t in c["tokens"] for t in g):
                covered.add(i)
        out.append(c)
    return out


def section_at(tree: list[HeadingNode], line: int) -> Section:
    """줄이 속한 가장 깊은 헤딩 절. 트리 밖이면(빈 문서) 줄 하나짜리 절"""
    best: HeadingNode | None = None
    level = tree
    while True:
        hit = next((n for n in level if n["start"] <= line <= n["end"]), None)
        if hit is None:
            break
        best = hit
        level = hit["children"]
    if best is None:
        return {"heading": "", "start": line, "end": line}
    return {"heading": best["title"], "start": best["start"], "end": best["end"]}


def matching_lines(doc: IndexDoc, weights: Mapping[str, float]) -> list[int]:
    """본문에서 질의 토큰이 하나라도 나오는 줄 번호(1-based, 오름차순)"""
    return [n for n in range(doc["bodyStartLine"], len(doc["lines"]) + 1)
            if _line_matches(doc["lines"][n - 1], weights) is not None]


def find_spans(doc: IndexDoc, tree: list[HeadingNode], weights: Mapping[str, float], cfg: SearchConfig,
               groups: list[list[str]] | None = None) -> list[Span]:
    """질의에 가장 잘 맞는 구간들(최대 spans_per_result개, 점수순).

    weights = 질의 토큰 → idf(index.term_weights). 매칭 블록이 없으면 빈 목록.
    """
    if groups is None:
        groups = []
    cands: list[Candidate] = []
    for block in split_blocks(doc["lines"], doc["bodyStartLine"]):
        matches: list[LineMatch] = []
        hit = False
        for n in range(block["start"], block["end"] + 1):
            m = _line_matches(doc["lines"][n - 1], weights)
            hit = hit or m is not None
            matches.append(m)
        if not hit:
            continue
        c = _best_window(block, matches, weights, cfg)
        if c is None:
            continue
        tokens: set[str] = set()
        for n in range(c["start"], c["end"] + 1):
            m = matches[n - block["start"]]
            if m is not None:
                tokens.update(m)
        cands.append({**c, "tokens": tokens})
    cands.sort(key=lambda c: (-c["score"], c["end"] - c["start"], c["start"]))
    per_result = int(cfg["spans_per_result"])
    picked = _by_group_coverage(cands, groups, per_result) if cfg["span_group_coverage"] else cands[:per_result]
    return [
        {
            "ref": f"{doc['path']}:{c['start']}-{c['end']}",
            "heading_path": heading_path_at(tree, c["start"]),
            "start": c["start"],
            "end": c["end"],
            "section": section_at(tree, c["start"]),
        }
        for c in picked
    ]
