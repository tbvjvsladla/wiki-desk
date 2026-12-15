"""한영 혼용 기술 문서 토크나이저. 순수 함수.

규칙(NFKC → 소문자화 후):
1) 한글 음절 연속 구간 → 문자 bigram(겹침). 1글자 구간은 unigram.
   예) "임베딩을" → 임베·베딩·딩을. 조사가 붙어도 어간 bigram이 남아 매칭된다.
2) 그 외 문자/숫자 단어는 `_ - . /`로 이어진 식별자를 하나로 본다.
   - 구분자로 나뉜 각 부분(part) 토큰을 낸다.
   - 부분이 2개 이상이면 원형(joined) 토큰도 낸다.
   예) "agent_config.yaml" → agent·config·yaml·agent_config.yaml
       "gemini-embedding-2" → gemini·embedding·gemini-embedding-2 ("2"는 길이 미달로 버림)
   원형 토큰은 희소해 idf가 커지므로 식별자 정확 일치를 우대하고,
   부분 토큰은 "structured output"처럼 띄어 쓴 질의와도 맞물리게 한다.
3) 비한글 토큰은 길이 MIN_WORD_LEN 미만이면 버린다.
모든 토큰은 normalize(text)의 부분 문자열이다(query의 줄 사전 필터가 이 성질에 의존).

TS `src/tokenize.ts`의 이식. stdlib `tokenize`와 이름이 겹쳐 `tokenize_.py`다.
TS의 TOKEN_RUN(`/v` 집합 차 `[[\\p{L}\\p{N}]--[가-힣]]`)은 `re`로 쓸 수 없어 같은 순서로 자르는 스캐너로 옮겼다.
"""
from __future__ import annotations

import re
import unicodedata

from jscompat import utf16_len

# 비한글 토큰 최소 길이. 1글자 영숫자(a, x, 2)는 변별력이 없어 색인 잡음만 늘린다.
MIN_WORD_LEN = 2

# 한글 bigram 폭
_HANGUL_NGRAM = 2

_HANGUL_FIRST = "가"
_HANGUL_LAST = "힣"
_PART_SEPS = "_-./"
_PART_SEP = re.compile(r"[_\-./]")


def _is_hangul(c: str) -> bool:
    return _HANGUL_FIRST <= c <= _HANGUL_LAST


def _is_word(c: str) -> bool:
    """한글 음절을 뺀 문자·숫자(\\p{L}·\\p{N})"""
    return unicodedata.category(c)[0] in "LN" and not _is_hangul(c)


def _runs(text: str) -> list[tuple[str | None, str | None]]:
    """TOKEN_RUN 일치 목록: (한글 음절 구간, None) 또는 (None, 식별자 구간)."""
    out: list[tuple[str | None, str | None]] = []
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if _is_hangul(c):
            j = i + 1
            while j < n and _is_hangul(text[j]):
                j += 1
            out.append((text[i:j], None))
            i = j
            continue
        if not _is_word(c):
            i += 1
            continue
        j = i + 1
        while j < n and _is_word(text[j]):
            j += 1
        # 구분자 하나 + 단어 글자 구간이 이어질 때만 식별자에 붙인다
        while j + 1 < n and text[j] in _PART_SEPS and _is_word(text[j + 1]):
            j += 2
            while j < n and _is_word(text[j]):
                j += 1
        out.append((None, text[i:j]))
        i = j
    return out


def normalize(text: str) -> str:
    """토큰화 전 정규화: NFKC + 소문자화(JS에 casefold가 없어 toLowerCase로 근사)"""
    return unicodedata.normalize("NFKC", text).lower()


def tokenize(text: str) -> list[str]:
    """토큰 스트림(중복 포함, 등장 순서). 빈도 계산용."""
    out: list[str] = []
    for hangul, word in _runs(normalize(text)):
        if hangul is not None:
            if len(hangul) < _HANGUL_NGRAM:
                out.append(hangul)
                continue
            for i in range(len(hangul) - _HANGUL_NGRAM + 1):
                out.append(hangul[i:i + _HANGUL_NGRAM])
            continue
        parts = _PART_SEP.split(word)
        for p in parts:
            if utf16_len(p) >= MIN_WORD_LEN:
                out.append(p)
        if len(parts) > 1:
            out.append(word)
    return out


def query_tokens(term_groups: list[str]) -> list[str]:
    """질의 term group들을 토큰화해 중복 제거한 합집합(첫 등장 순서). 그룹 간 OR."""
    seen: dict[str, None] = {}
    for g in term_groups:
        for t in tokenize(g):
            seen[t] = None
    return list(seen)
