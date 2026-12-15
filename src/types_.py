"""wiki-desk 공통 타입. 모든 모듈이 이 파일의 계약을 공유한다(런타임 코드는 오류형 하나뿐).

TS `src/types.ts`의 이식. stdlib `types`와 이름이 겹쳐 `types_.py`다.
"""
from __future__ import annotations

from typing import Literal, NotRequired, TypedDict, Union


class WikiDeskError(Exception):
    """TS `throw new Error(msg)`에 대응하는 wiki-desk 오류. 메시지는 TS와 글자 그대로 같다."""


class AuthorityClass(TypedDict):
    document_type: str
    authority_rank: int
    role: str


class AuthorityRule(AuthorityClass):
    pattern: str


class FieldBoost(TypedDict):
    title: float
    heading: float
    meta: float
    body: float


class SearchConfig(TypedDict):
    bm25_k1: float
    bm25_b: float
    field_boost: FieldBoost
    # authority_rank 1점당 가산 점수(동점 처리·가중)
    authority_weight: float
    span_max_lines: int
    result_limit: int
    spans_per_result: int
    # 결과마다 보여 줄 문서 안 질의어 일치 줄 번호 최대 수(0 = 끔)
    match_lines_max: int
    # 응답의 관련·이후 문서 칸 최대 수(0 = 끔)
    related_max: int
    # 둘째 이후 구간은 아직 덮지 않은 질의 그룹을 우선
    span_group_coverage: bool


class Layout(TypedDict):
    cards_dir: str
    cache_dir: str
    archive_dir: str


class Contract(TypedDict):
    """`__llm-wiki/contract.json` — 원 wiki-desk 1.x 필드를 계승하고 TS판 확장 필드를 더한다.

    알 수 없는 확장 키는 보존한다(dict에 그대로 남는다).
    """
    schema_version: Literal[1]
    project_name: str
    # 리터럴 그대로 사용. `__llm-wiki`와 `__llm_wiki`는 서로 다른 값이며 암묵 교정하지 않는다.
    wiki_dir: Literal["__llm-wiki", "__llm_wiki"]
    source_roots: list[str]
    excluded_roots: list[str]
    # true이면 Git ignore 정책을 원문 열거·조회·검사에 적용한다. Git 실패는 오류다.
    respect_gitignore: NotRequired[bool]
    source_suffixes: list[str]
    authority_rules: list[AuthorityRule]
    fallback: AuthorityClass
    copy_policy: Literal["path_reference"]
    # 원문 frontmatter 키 별칭(계약 frontmatter_aliases): 정본 키 → 동의 키 목록
    frontmatter_aliases: dict[str, list[str]]
    # 파일명 규칙(문서구분_YYMMDDHH_한글제목.md) 검사용 정규식 원문
    filename_pattern: str
    # wiki_dir 기준 상대 경로. 세 디렉터리는 서로 같거나 포함 관계일 수 없다(validate_contract).
    # archive_dir: 원문 삭제·이동을 수용한 카드의 보존 위치
    layout: Layout
    search: SearchConfig


class SourceDoc(TypedDict):
    """원문 1건(불변)"""
    path: str  # 프로젝트 루트 상대, '/' 구분
    sha256: str
    text: str


class FrontmatterNone(TypedDict):
    kind: Literal["none"]
    bodyStartLine: int


class FrontmatterOk(TypedDict):
    kind: Literal["ok"]
    raw: str
    data: dict[str, object]
    bodyStartLine: int


class FrontmatterError(TypedDict):
    kind: Literal["error"]
    raw: str | None
    error: str
    bodyStartLine: int


# frontmatter 위치·파싱 결과. 판정 불가는 예외가 아니라 kind="error"로 표면화한다(카드 needs_review).
# bodyStartLine: 본문 시작 줄(1-based). none·닫힘 없음 error는 1.
Frontmatter = Union[FrontmatterNone, FrontmatterOk, FrontmatterError]


class HeadingNode(TypedDict):
    """헤딩 트리 노드. 줄 번호는 1-based, end 포함"""
    level: int  # 0..6, 0 = 첫 헤딩 이전 서문
    title: str
    start: int
    end: int
    children: list[HeadingNode]


class Generated(TypedDict):
    by: str
    at: str


class Card(TypedDict):
    """OKF 0.2 포인터 카드(파싱된 형태)"""
    type: str
    title: str | None
    description: str | None
    resource: str  # 원문 상대 경로
    tags: list[str]
    generated: Generated
    authority: AuthorityClass
    source_meta: dict[str, object]
    source_meta_unknown: dict[str, object]
    # review_reasons가 비어 있지 않음과 항상 같다(parse_card가 불일치를 거부)
    needs_review: bool
    review_reasons: list[str]
    source_sha256: str
    # 카드에 사람이 추가한 OKF 키(verified 등) — 원형 보존, 재렌더 시 그대로 다시 쓴다(OKF §4.1)
    extra: dict[str, object]


class IndexDoc(TypedDict):
    """색인 입력 1건"""
    path: str
    sha256: str
    title: str
    # 카드 메타 값(type·tags·source_meta·source_meta_unknown 스칼라)을 공백으로 이은 문자열
    metaText: str
    lines: list[str]
    bodyStartLine: int
    authorityRank: int


class Section(TypedDict):
    """구간이 속한 헤딩 절(서문이면 heading = ""). 줄 번호 1-based, end 포함"""
    heading: str
    start: int
    end: int


class Span(TypedDict):
    """text는 query --with-text일 때만 붙는 구간 원문"""
    ref: str
    heading_path: list[str]
    start: int
    end: int
    section: Section
    text: NotRequired[str]


class QueryResult(TypedDict):
    path: str
    score: float
    authority_rank: int
    title: str
    # 원문 총 줄 수(read 범위를 정할 때 쓴다)
    lines_total: int
    # 구간 밖에서 질의 토큰이 나온 줄의 인용 가능한 ref(`path:N-N`, 줄 순서, 최대 search.match_lines_max개)
    match_lines: list[str]
    spans: list[Span]


class CheckIssue(TypedDict):
    code: str  # okf.* (okf.py) · card.missing · card.orphan · card.stale · card.invalid · card.unrecognized
    path: str
    detail: str
