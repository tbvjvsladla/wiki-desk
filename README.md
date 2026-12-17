# wiki-desk

> **에이전트가 기억에 기대어 답하지 않고, 프로젝트 원문의 위치와 근거 줄범위로 돌아가 읽게 하는 지식 사서 스킬입니다.**
>
> 패키지 버전 **4.0.0 (TypeScript)** · 브랜치 `wiki-desk_TS` · Node.js 24 · Claude Code·Codex·agy 프로젝트 스킬용 전체 폴더 패키지

## 배포 수신자 고지 — 헌장 개정·폴더 신설을 제안하는 초기화가 들어 있습니다

이 패키지에는 스킬 사용법 외에, 설치한 프로젝트의 **헌장(`CLAUDE.md`·`AGENTS.md`·작업 규칙 문서) 신설**, **`docs/` 아래 문서 폴더 신설**, `.gitignore` 블록, `git init`을 *제안하는* 초기화가 들어 있습니다. 3.4.0에서 이전의 선택형 운영 권고를 이 초기화의 질문과 헌장 템플릿으로 옮겼습니다. 이 항목들은 **초기화 때 추천하며 강제하지 않습니다.**

- 초기화 안내: [`references/init.md`](references/init.md)(질문 ①→⑨→끝, 응답 파일, 계획→적용, 충돌 처리), [`references/charter.md`](references/charter.md)(기존 헌장에 옮겨 적을 항목 예시)
- **설치·업그레이드가 하는 일은 스킬 폴더(정본 `skills/wiki-desk/`와 하네스 링크)를 만들거나 교체하는 것뿐입니다.** `docs/`·헌장·`AGENTS.md`·`CLAUDE.md`·`.gitignore`·hook·전역 설정은 건드리지 않습니다. 위키(`__llm-wiki/`)도 초기화(`init --answers` 또는 `init --contract`)를 `--apply`로 따로 실행해야 생깁니다.
- 초기화는 먼저 계획(쓰기 0)을 보이고, 사용자가 고른 항목만 적용합니다. 이미 있는 파일은 덮어쓰지 않고 충돌로 보고해 파일마다 처리를 묻습니다. CLI는 커밋하지 않습니다.

**알고 받으셔야 할 위험**

| 위험 | 어떻게 생기나 |
|---|---|
| 추천을 지시로 오해 | 에이전트가 초기화 안내를 읽고 "해야 할 일"로 받아들여, 요청하지 않은 헌장·폴더 생성을 할 수 있습니다. |
| 기존 구조와 충돌 | 이미 쓰는 문서 폴더·파일명 규칙·작업 규칙이 있는데 추천 이름으로 새로 만들거나 옮기면 문서가 둘로 갈라집니다. |
| 헌장 비대화 | 규칙 전문을 진입점 파일에 복사하면 매 세션 읽는 양이 늘고 규칙끼리 어긋나기 쉽습니다. |
| 자동 로드 오해 | 하위 폴더에 둔 규칙 파일은 호스트가 자동으로 읽지 않을 수 있습니다. 적었다고 지켜지는 것이 아닙니다. |

**받는 분이 할 일**

1. 스킬만 쓰려면 설치를 맡길 때 "초기화는 하지 말 것"이라고 함께 말하세요. 말하지 않아도 무응답은 승인이 아니지만, 명시하면 오해 여지가 줄어듭니다.
2. 초기화를 하려면 에이전트가 보이는 질문에 답하고 **계획을 먼저 확인**하세요 — 만들 파일·링크, 충돌, 경고. 승인한 범위만 적용하게 합니다.
3. 적용한 뒤에는 `git diff`·`git status`로 바뀐 파일이 승인한 범위와 같은지 확인하세요.
4. 추천을 하나도 채택하지 않아도 wiki-desk는 그대로 동작합니다. 일부만 채택해도 됩니다(예: 문서 폴더만, 헌장은 그대로).

![설치는 정본과 하네스 링크만 만들고, 초기화는 질문에 답한 응답 파일로 계획을 본 뒤 충돌을 묻고 적용·확인하며 초기 커밋은 에이전트가 사용자 확인 뒤에 한다](assets/install-init-flow.svg)

## 브랜치 안내 — 같은 사서, 두 구현

| 브랜치 | 구현 | 대상 | 상태 |
|---|---|---|---|
| `wiki-desk_TS` (이 브랜치) | TypeScript (Node.js 24, 런타임 의존성 0) | Claude Code·Codex·agy 프로젝트 스킬, 포인터 카드(OKF 0.3) + RRF 결정론 검색 | 4.0.0 |
| `wiki-desk_PY` | Python 표준 라이브러리 | TS와 같은 구조·기능·CLI·출력. 명령은 `python3 <skill-dir>/src/cli.py` | 3.4.0 |

3.x는 Python 1.1.0을 TypeScript로 **재설계**한 판이고, PY 3.4.0은 이 TS 판을 같은 구조·기능으로 이식한 것입니다. Python 1.1.0과는 카드 형식·검색 알고리즘·소유권 기록 위치·계약 파일·위키 배치·명령이 달라 **1.1.0 설치본을 3.x 명령으로 관리할 수 없습니다.** 1.1.0에서 옮기려면 새로 설치하고 위키를 다시 만듭니다. PY 3.4.0의 세부는 `wiki-desk_PY` 브랜치의 README에 있습니다.

### 4.0.0에서 바뀐 것 (3.4.0 설치본은 스킬 폴더만 교체, 기존 계약·카드 하위 호환)

- **OKF 0.3 지원 (0.2 하위 호환)**: `assessTrust`/`trustTier`(`generated.at` 대비 `verified` 만료 판정 `verified_stale`), 라이프사이클(`status`: `draft`/`stable`/`deprecated` 및 `superseded_by`), 신선도(`stale_after` 만료 시 `check`가 `okf.stale_after_expired` 보고), RFC 3339·`YYYY-MM-DD` 타임스탬프 검증, 루트 `index.md` 번들 메타(`title`·`description`·`license`·`x-*`) 보존, `log.md` frontmatter 금지(`okf.log_frontmatter`).
- **ICM 계약 구조 검사 및 `guide` 명령**: `authority_rules[]`에 선택 필드 `guide`·`required_frontmatter`·`required_headings`를 지원합니다. `sync`는 누락을 `needs_review`로 표면화하고, `check`는 `structure.guide_missing`·`structure.missing_frontmatter`·`structure.missing_headings`를 보고하며, `guide [문서유형]` 명령으로 역할별 작성 규칙을 읽기 전용 조회합니다.
- **Hindsight 무서버 RRF·필터·시간 검색**: `query`에 BM25 + 1-hop 링크 확장(`task_id`·`relatedRefs`·참조·식별자) + 시간 근접도의 RRF(Reciprocal Rank Fusion) 융합을 추가했습니다(`search.rrf_*` 선택 설정, `rrf_enabled: false`로 BM25 단일 순위 전환 가능). `--type`·`--role`·`--status`·`--include-deprecated`·`--since`·`--until` 필터를 지원하며 `deprecated` 문서는 기본 제외하고 `deprecated_excluded`로 후속 문서를 안내합니다.

### 3.4.0에서 바뀐 것 (3.3.x 설치본은 스킬 폴더만 교체)

- **추천안 초기화**: `init --answers <응답 파일>`. 질문 ①→⑨→끝(루트·스킬 배치·문서 루트·하위 폴더·파일명 규칙·git 추적·위키 입고·헌장·적용·초기 커밋)에 답하면 계획(쓰기 0)을 보이고 `--apply`로 고른 것만 만듭니다. 기존 파일은 충돌로 보고해 덮어쓰기·혼합·유지·중단을 묻습니다. 절차는 [`references/init.md`](references/init.md).
- **정본 + 링크 배치와 agy**: 정본은 하네스 중립 경로 `skills/wiki-desk/` 하나이고, Claude Code는 `.claude/skills/wiki-desk`, Codex와 agy는 `.agents/skills/wiki-desk` 링크를 씁니다. 링크를 만들 수 없으면 같은 버전 사본을 둡니다([`references/hosts.md`](references/hosts.md)).
- 이전의 선택형 운영 권고 문서는 초기화 질문과 헌장 템플릿(`assets/init/`)으로 옮기고 지웠습니다.
- 기존 명령·검색 알고리즘·계약 키·카드 형식은 그대로입니다(계약 `schema_version` 1, OKF 0.2). 도서관 조치 없음. 추천안 초기화는 새 설치용이며 기존 프로젝트에 강제하지 않습니다.

### 3.3.2 (Git 제외 정책을 사용하는 설치본과의 호환)

- 선택 계약 키 `respect_gitignore: true`를 지원합니다. 중첩 `.gitignore`, negation, 로컬 excludes를 Git으로 해석해 원문 열거·입고·조회·검사에 일관 적용하며, 무시된 디렉터리는 열지 않습니다. Git 실행/작업트리 오류는 실패로 보고합니다.
- 옵션 부재·false는 기존 동작을 유지합니다. 기존 true를 사용하는 설치본도 기능을 잃지 않고 공통 배포본으로 옮길 수 있습니다. 원문·카드 형식 변경이나 재생성은 없습니다.
- 이전 계약의 검색 키 이관은 [업그레이드 안내](references/upgrade.md)를 따릅니다.

### 3.3.1 (3.3.0 설치본은 스킬 폴더만 교체)

- 업그레이드 안내의 결함 수정: 이전 스킬 폴더를 같은 스킬 디렉터리 안에 이름만 바꿔 두라고 안내해, 호스트가 같은 이름의 스킬을 두 개 발견할 수 있었습니다. 백업은 스킬 탐색 경로 밖에 두도록 고쳤습니다. 코드 변경 없음.

### 3.3.0에서 바뀐 것 (3.2.0 설치본은 스킬 폴더만 교체)

- **Codex 지원**: 프로젝트 로컬 `.agents/skills/wiki-desk/`에 설치하고 `$wiki-desk`로 호출합니다. 명령은 호스트와 무관하게 `node <skill-dir>/src/cli.ts …` 한 벌이며, 호스트별 설치·권한·인식 확인은 [`references/hosts.md`](references/hosts.md)에 모았습니다. Claude Code 경로(`.claude/skills/wiki-desk/`)·명령·동작은 그대로입니다.
- **업그레이드 절차 명문화**: [`references/upgrade.md`](references/upgrade.md) — 임시 폴더에 풀기 → 차이 보고 → 승인 후 교체(이전 폴더는 보존 이동) → 버전별 도서관 조치. 릴리스 호환표와 배포자용 호환 원칙(도서관을 조용히 고쳐 쓰지 않음)을 담았습니다.
- **선택형 운영 권고**: 헌장 개정·문서 폴더 신설을 제안하는 문서를 추가했습니다(3.4.0에서 초기화 질문과 헌장 템플릿으로 옮겨 지웠습니다).
- 검색 알고리즘·계약 키·카드 형식은 바뀌지 않았습니다(계약 `schema_version` 1, OKF 0.2). 도서관 조치 없음.

### 3.2.0에서 바뀐 것 (3.0.x 설치본은 계약 이관 필요)

- `query`에 더 읽을 곳(`match_lines` ref·`section`·`lines_total`)과 관련 문서 칸(`related`), 용어집(`glossary.json`) 자동 확장. 계약 `search`에 필수 키 3개가 늘었습니다 — 절차는 [`references/upgrade.md`](references/upgrade.md).

### 3.0.0에서 바뀐 것 (2.0.0 설치본은 재구축 필요)

- **카드 키 변경(breaking)**: 원문 frontmatter 보존 키가 2.0.0의 프로젝트 전용 namespace 키(번호 접두 키와 그 `_unknown` 짝)에서 프로젝트 중립 이름 `source_meta`/`source_meta_unknown`으로 바뀌었습니다. 호환 분기는 두지 않았으므로 2.0.0으로 만든 카드는 3.0.0에서 `card.invalid`로 보고됩니다.
- **배포 위생**: 특정 프로젝트 식별자를 코드·문서·시험에서 제거했고, `scripts/sanitize-check.ts`(사이트명·개인 경로·사설 IP·프로젝트 식별자 0건)와 `PACKAGE_MANIFEST.json`(파일별 sha256)을 추가했습니다. 예제 계약은 합성 예시입니다.
- **2.0.0 설치본 이행**: 스킬 폴더를 3.0.0으로 교체한 뒤 `remove --apply` → `sync --apply`로 카드를 다시 만듭니다. `remove`는 사람이 고친 카드·`contract.json`을 보존하므로, 남은 카드에 이전 키가 있으면 수정분을 옮긴 뒤 직접 지우고 다시 sync합니다.

## 해결하려는 문제 — "아마 그렇게 결정했을 것"과 "이 문서 41~58줄에 그렇게 적혀 있다"는 다릅니다

프로젝트가 길어지면 결정·승인·결과가 여러 문서에 흩어집니다. 에이전트에게 "예전에 이거 어떻게 정했지?"라고 물으면 그럴듯한 답이 나오지만, 어느 원문에 근거했는지, 그 결정이 나중에 뒤집혔는지는 따로 확인해야 합니다.

wiki-desk는 그 확인을 돕는 **사서**입니다. 원문을 복사하거나 LLM으로 요약해 새 정답지를 만들지 않습니다. 원문은 제자리에 두고, 원문마다 "어디 있고 어떤 종류·권위인지"만 적은 **포인터 카드**를 만듭니다. 질의하면 후보 문서와 함께 **근거 구간 `경로:시작줄-끝줄`**을 돌려주고, 에이전트는 그 구간을 직접 읽고 답합니다.

## 큰 그림 — 원문은 불변, 카드는 주소, 검색은 결정론

```text
질문 → 에이전트 → wiki-desk query(후보 문서 + 근거 span) → read(원문 구간) → 근거 경로와 함께 답변
```

- **스킬 폴더(`<skill-dir>` — 정본 `skills/wiki-desk/` 권장. Claude Code `.claude/skills/wiki-desk`, Codex·agy `.agents/skills/wiki-desk`는 정본을 가리키는 링크)**: `SKILL.md`(사서 계약·질의 루프), `src/`(CLI와 모듈), `references/`(호스트·설치·초기화·헌장·업그레이드·OKF·권위·유지보수), `tests/`(node:test), `assets/`(계약 예제, 초기화 질문·스키마·템플릿 `assets/init/`, README 그림). 여러 하네스를 함께 써도 정본은 하나입니다.
- **위키(`__llm-wiki/`, 프로젝트 루트)**: 브랜치마다 따로 갖는 지식층입니다.
  - `contract.json` — 프로젝트와 합의한 계약. git 추적 여부는 초기화 ⑥ `git_policy`가 정합니다(추천안은 위키 전체 비추적).
  - `receipt.json` — wiki-desk가 만든 파일과 그 hash. 사람이 고친 카드를 덮어쓰지 않기 위한 소유권 기록입니다. 추적 여부는 `contract.json`과 같이 ⑥을 따릅니다.
  - `cards/<원문 경로>.card.md` — 원문 1건당 OKF 0.3 카드 1장(0.2 하위 호환). frontmatter 값은 원문 것을 그대로 옮기고, `description`은 원문에 있으면 복사·없으면 null입니다.
  - `index.md`, `log.md` — OKF 예약 파일
  - `.cache/index.json` — 파생 검색 색인(추적 제외, 질의 때 바뀐 원문만 재색인)
- **검색**: RRF(BM25 + 1-hop 링크 확장 + 시간 근접도) + 마크다운 헤딩 트리. 한국어는 2글자 조각, 영문은 식별자 단위로 색인합니다. 임베딩·LLM 호출이 없어 같은 질의는 같은 결과를 냅니다.

경로·hash가 맞는다는 사실은 **원문 내용을 사람이 검토·승인했다는 뜻이 아닙니다.** 검색 점수와 권위 순위는 읽는 순서일 뿐 정답 판정이 아닙니다.

### 1.1.0(Python)과 무엇이 다른가요?

| 항목 | 1.1.0 | 3.x |
|---|---|---|
| 실행 | Python 3.10+ · PyYAML | Node.js 24+, `.ts` 직접 실행, npm 설치 없음 |
| 위키 내용 | OKF 위키 문서 + 원문 registry | 원문 1건당 포인터 카드 |
| 질의 결과 | 일치 후보·경로·coverage | 후보 + 헤딩 경로가 붙은 근거 span |
| 계약·소유권 위치 | 스킬 안 `project/` (receipt 추적 제외) | 위키 안 `contract.json`·`receipt.json` (추적 여부는 초기화 ⑥, 추천안은 비추적) |
| 사람 수정 보호 | receipt sticky 보호 | 카드별 `protected`, 사람 확인(`verified`) 카드는 `reverify` |
| 범위 | 설치기·adopt·rebuild·1.0 이관·format | init(`--answers`·`--contract`)·sync·query·guide·read·tree·check·status·remove (1.0 이관·format 없음) |

## 사용자와 에이전트의 대화로 보는 사용법

아래는 사용 흐름을 설명하는 **예시 대화이며 실제 실행 기록은 아닙니다.**

> **사용자**: 멀티턴 기본값을 어디서 끄기로 정했는지 근거 문서 찾아줘.
>
> **에이전트**: wiki-desk로 "멀티턴 기본값", "multi-turn default" 두 표현을 함께 질의하겠습니다. 결과는 후보일 뿐이라, 상위 span을 원문에서 직접 읽어 확인하겠습니다.
>
> **에이전트**: `docs/plan/…_설계.md:41-58`에 기본값 OFF 결정이 있고, 이후 devlog에서 그대로 유지됐습니다. 두 문서의 해당 줄을 근거로 답합니다. 카드 메타가 원문보다 오래됐다는 `stale` 표시는 없었습니다.

## 설치 여정 1 — 스킬 폴더 넣기

준비물은 Node.js 24 이상이며, `respect_gitignore: true` 계약은 Git 실행 파일과 Git 작업트리도 필요합니다. 없으면 차단 사유를 보고하고 자동 설치하지 않습니다.

**폴더 전체가 한 단위입니다.** `SKILL.md`만 복사하면 CLI가 빠집니다. 설치는 정본 `<프로젝트>/skills/wiki-desk/`에 배포 태그를 풀고, 쓰는 하네스의 링크(Claude Code `.claude/skills/wiki-desk`, Codex·agy `.agents/skills/wiki-desk`, 상대 링크 `../../skills/wiki-desk`)를 만듭니다. 아래 블록은 **정본과 링크 자리만** 검사해서, 하나라도 이미 있으면 아무것도 쓰지 않고 멈춥니다(docs·헌장·위키는 읽지도 쓰지도 않습니다). 이미 설치돼 있다면 [업그레이드 여정](#업그레이드-여정--새-버전으로-바꾸기)을 따르세요.

설치 블록의 정본은 [`references/hosts.md`](references/hosts.md)이며 아래는 그 사본입니다. 호스트별 권한·다른 디렉터리에서 실행하는 법도 그 문서에 있습니다.

배포 단위는 **태그된 커밋**입니다. `git archive`로 받으면 `PACKAGE_MANIFEST.json`과 바이트 단위로 같은 트리가 설치됩니다.

```bash
(
  set -euo pipefail
  SOURCE="/absolute/path/to/wiki-desk"     # 이 저장소를 받은 폴더(git clone)
  VERSION="v3.4.0"
  PROJECT="/absolute/path/to/project"      # 설치할 프로젝트 루트
  case "$PROJECT" in /*) ;; *) PROJECT="$PWD/$PROJECT" ;; esac   # 상대 경로도 절대 경로로(상위 경로 확인이 / 에서 끝난다)
  if [ -d "$PROJECT" ]; then PROJECT=$(cd "$PROJECT" && pwd -P); fi
  LINKS=".claude/skills/wiki-desk"         # Claude Code. Codex·agy는 ".agents/skills/wiki-desk". 여럿이면 공백으로 나열
  CANON="$PROJECT/skills/wiki-desk"
  if [ -e "$CANON" ] || [ -L "$CANON" ]; then
    printf '중단: 기존 스킬을 보존합니다: %s (업그레이드는 references/upgrade.md)\n' "$CANON" >&2
    exit 1
  fi
  for L in $LINKS; do
    if [ -e "$PROJECT/$L" ] || [ -L "$PROJECT/$L" ]; then
      printf '중단: 기존 스킬을 보존합니다: %s (업그레이드는 references/upgrade.md)\n' "$PROJECT/$L" >&2
      exit 1
    fi
  done
  if [ -f "$PROJECT/.git" ] || [ -e "$PROJECT/.git/HEAD" ]; then
    printf '확인: 프로젝트가 자체 git 루트입니다: %s\n' "$PROJECT"
  else
    TOP=""
    if [ -d "$PROJECT" ]; then TOP=$(git -C "$PROJECT" rev-parse --show-toplevel 2>/dev/null || true); fi
    printf '권장: 프로젝트가 자체 git 루트가 아닙니다: %s%s. 첫 하네스 세션 전에 로컬 git init을 권장합니다(강제 아님) — Codex 등은 git 루트까지 상위 .agents/skills를 탐색해 상위의 같은 이름 스킬과 섞일 수 있습니다.\n' "$PROJECT" "${TOP:+ (상위 저장소 $TOP)}"
  fi
  D=$(dirname "$PROJECT")
  while :; do
    for S in .agents/skills/wiki-desk .claude/skills/wiki-desk; do
      if [ -e "${D%/}/$S" ] || [ -L "${D%/}/$S" ]; then
        printf '보고: 상위 경로에 같은 이름 스킬이 있습니다: %s\n' "${D%/}/$S"
      fi
    done
    if [ "$D" = / ]; then break; fi
    D=$(dirname "$D")
  done
  mkdir -p "$CANON"
  git -C "$SOURCE" archive "$VERSION" | tar -x -C "$CANON"
  for L in $LINKS; do
    mkdir -p "$(dirname "$PROJECT/$L")"
    if ! ln -s ../../skills/wiki-desk "$PROJECT/$L"; then
      cp -R "$CANON" "$PROJECT/$L"
      printf '링크를 만들 수 없어 같은 버전 사본을 두었습니다: %s\n' "$PROJECT/$L"
    fi
  done
  cd "$CANON"
  node scripts/package-manifest.ts --check   # 파일 집합·sha256 대조
  node --test
)
```

블록이 `권장:`(자체 git 루트가 아님)·`보고:`(상위 경로의 같은 이름 스킬) 줄을 내면 에이전트는 그 줄을 그대로 전하고 첫 하네스 세션 전에 로컬 `git init`을 할지 묻습니다. 블록은 `git init`을 실행하지 않으며 강제하지 않습니다.

테스트 통과는 패키지 회귀 확인일 뿐입니다. 호스트가 스킬을 실제로 인식하는지는 프로젝트 루트에서 시작한 새 세션에서 따로 확인합니다 — Claude Code는 스킬 목록과 `/wiki-desk`, Codex는 `$wiki-desk`, agy는 `/skills` 목록과 `/wiki-desk`. 설치 결과는 **패키지 설치·호스트 인식·초기화·계약 준비·입고/질의** 네 상태를 나눠 보고합니다(초기화 전·계약이 아직 없는 것은 설치 실패가 아닙니다).

설치가 끝나면 에이전트는 초기화(추천안 질문)를 제안합니다. 강제하지 않으며, 답하지 않으면 아무것도 만들지 않습니다.

## 업그레이드 여정 — 새 버전으로 바꾸기

이미 쓰고 있는 프로젝트가 새 버전을 받는 경우입니다. 자세한 절차와 버전별 표는 [`references/upgrade.md`](references/upgrade.md)입니다.

1. 새 버전을 **임시 폴더**에 풀고 manifest·테스트를 확인합니다. 기존 스킬 폴더는 그대로 둡니다.
2. 기존 폴더와 `diff -r`로 비교한 결과, 두 버전 번호, 릴리스 호환표의 **도서관 조치**(없음·재생성·이관)를 보고합니다.
3. 승인하면 기존 폴더를 **스킬 탐색 경로 밖**에 보존하고(git으로 추적 중이면 git이 백업, 아니면 프로젝트 밖 임시 폴더) 새 폴더로 바꿉니다. `.claude/skills/`·`.agents/skills/` 아래에 이름만 바꿔 남기면 같은 이름의 스킬이 두 개 발견됩니다. 승인이 없으면 아무것도 바꾸지 않습니다.
4. 도서관 조치가 있으면 계획(쓰기 0)을 먼저 보고 승인 뒤 적용, 마지막에 `check`.

3.3.x → 3.4.0은 도서관 조치가 **없습니다**(스킬 폴더 교체만, 재입고 없음). 추천안 초기화(`init --answers`)와 정본 + 링크 배치는 새 설치용이며 기존 프로젝트에 강제하지 않습니다. 3.2.0 → 3.3.x도 조치가 없고, 3.0.x에서 오면 계약에 키 3개를 더하는 이관이 먼저입니다.

## 설치 여정 2 — 프로젝트 초기화

두 갈래가 있습니다. 어느 쪽이든 `--apply` 없이는 계획만 출력하고(쓰기 0), 커밋은 하지 않습니다.

| 갈래 | 명령 | 만드는 것 |
|---|---|---|
| 가. 추천안 초기화 | `init --answers <응답 파일>` | 사용자가 고른 것만: 정본·링크, 문서 루트·하위 폴더·`example.md`, 헌장, `.gitignore` 블록, 위키, `git init` |
| 나. 위키만 초기화 | `init --contract <계약 파일>` | 위키 골격(`__llm-wiki/`)만 |

### 가. 추천안 초기화 — 질문에 답하고 계획을 본 뒤 적용

에이전트가 [`references/init.md`](references/init.md)대로 질문 ①→⑨→끝을 순서대로 묻습니다. 질문마다 네 선택지(1 추천·2 간소·3 최소 또는 나중에·4 직접 입력)를 모두 보이고, 사용자가 고르지 않은 항목은 만들지 않습니다.

![초기화 질문 열 개를 순서대로 나열하고 질문마다 1번 추천의 요지를 적은 표. 문서 루트를 나중으로 미루면 하위 폴더·파일명 규칙·위키 입고는 묻지 않는다](assets/init-questions.svg)

답은 응답 파일(형식 `assets/init/answers.schema.json`, 모두 추천을 고른 예 `assets/init/recommended.answers.json`)에 적고, 적용할 응답이면 프로젝트 **밖**에 둡니다. 프로젝트 루트에서 한 줄씩 실행합니다.

```bash
node <skill-dir>/src/cli.ts init --answers /absolute/path/to/answers.json           # 계획(쓰기 0)
node <skill-dir>/src/cli.ts init --answers /absolute/path/to/answers.json --apply   # 적용
```

- 계획 JSON의 `create`·`link`·`contract`·`git_init`·`conflicts`·`deferred`·`warnings`·`parent_skills`를 사용자에게 요약합니다. 상위 폴더의 같은 이름 스킬(`parent_skills`)이 보고되면 세션을 프로젝트 루트에서 시작하라는 뜻입니다.
- `conflicts[]`에 처리 미정(`resolution: null`)이 있으면 CLI는 아무것도 쓰지 않습니다. 파일마다 허용된 처리(덮어쓰기·혼합·유지·중단) 중 하나를 묻고 응답 파일의 `conflicts`에 적은 뒤 다시 계획합니다. 혼합은 `.gitignore`·`AGENTS.md`·`CLAUDE.md`만 됩니다.
- 같은 응답을 다시 적용하면 변경이 0건입니다. 적용 뒤 `status`·`check`로 확인하고, 초기 커밋은 에이전트가 `git status`를 보이고 사용자 확인을 받은 뒤 합니다.

모든 질문에 추천을 고르면 프로젝트가 아래처럼 됩니다.

![추천안 적용 뒤 프로젝트 트리와 하네스 배치. 정본 skills/wiki-desk를 Claude Code는 .claude 링크로, Codex와 agy는 .agents 링크로 함께 가리키고, 위키 __llm-wiki는 하나다](assets/project-layout.svg)

### 나. 위키만 초기화 — 계약을 합의하고 위키 만들기

헌장·문서 폴더를 이미 갖춘 프로젝트라면 위키 계약만 합의해 위키를 만듭니다.

#### 계약

[`assets/project-contract.example.json`](assets/project-contract.example.json)은 **합성 예시**입니다. 그대로 승인된 계약으로 쓰지 말고, 아래 항목을 사용자와 합의해 바꾸세요.

| key | 뜻 |
|---|---|
| `wiki_dir` | `__llm-wiki` 또는 `__llm_wiki`. 리터럴 그대로 쓰고 서로 바꾸지 않습니다. |
| `source_roots`, `excluded_roots`, `source_suffixes` | 원문 범위(예: `docs`, `letter`, `.md`). 심볼릭링크·특수 파일 원문은 거부합니다. |
| `authority_rules`, `fallback` | 파일명 패턴별 문서 종류·권위 순위·역할. 첫 일치 규칙을 적용합니다. |
| `frontmatter_aliases` | 원문 frontmatter 키의 별칭(예: `related_plan` ← `plan`) |
| `filename_pattern` | 파일명 규칙 정규식. named group `prefix`·`yymmddhh`·`title`이 필요하고, 어긋나면 카드에 `needs_review` |
| `layout` | `cards_dir`·`cache_dir`·`archive_dir`. 서로 겹치거나 예약 이름을 쓰면 거부합니다. |
| `search` | BM25 `k1`·`b`, 필드 가중치, 권위 가중, span 최대 줄 수, 결과 수 |
| `copy_policy` | `path_reference`만 지원 |
| `respect_gitignore` | 선택 boolean. true는 Git ignore 정책을 적용하고 Git 실패 시 중단. 부재·false는 기존 범위 유지 |

알 수 없는 확장 키는 보존합니다.

#### 계획 → 적용

프로젝트 루트에서 실행합니다(`<skill-dir>`는 자기 호스트의 스킬 폴더 경로). 모든 쓰기 명령은 `--apply` 없이 계획만 출력합니다. `--contract`의 상대경로는 명령을 실행한 디렉터리 기준입니다.

```bash
node <skill-dir>/src/cli.ts init --contract <합의한 계약 파일>            # 계획
node <skill-dir>/src/cli.ts init --contract <합의한 계약 파일> --apply    # 위키 골격 생성
node <skill-dir>/src/cli.ts sync                                         # 카드 생성 계획
node <skill-dir>/src/cli.ts sync --apply                                 # 카드 생성
node <skill-dir>/src/cli.ts check                                        # OKF 0.2 MUST·누락·고아·stale
```

위키(`__llm-wiki/`·`__llm_wiki/` 어느 쪽이든)가 이미 있으면 `init`은 거부합니다. 적용 뒤 `git diff --diff-filter=MD -- <source_roots>`가 비어 있는지로 원문 불변을 확인하세요.

## 실제 작업 여정 — 질의 → 원문 읽기 → 입고

### 1. 질의하고 근거 구간을 직접 읽습니다

```bash
node <skill-dir>/src/cli.ts query --terms "멀티턴 기본값" --terms "multi-turn default"
node <skill-dir>/src/cli.ts read docs/devlog/<file>.md:41-58
node <skill-dir>/src/cli.ts tree docs/devlog/<file>.md
```

- `--terms`를 여러 번 주면 OR 검색입니다. 동의어·한영 표현을 함께 넘기세요.
- 결과에는 `results[].spans[].ref`(근거 구간)와 함께 `unmatched_tokens`·`stale`·`missing_cards`·`invalid_cards`가 나옵니다. 색인할 토큰이 하나도 없으면 거부합니다.
- **명령은 한 줄에 하나씩** 실행합니다. 셸 변수(`W=...; $W`)나 `cd ... &&`로 묶으면 호스트의 명령 허용 규칙에 걸려 거부될 수 있습니다(Claude Code 허용 규칙 예시·Codex sandbox 정책은 [`references/hosts.md`](references/hosts.md)).

### 2. 문서를 발행할 때 입고합니다

자동 hook은 없습니다. 작업 기록 문서를 발행하는 절차 안에서 사람이나 에이전트가 직접 실행합니다.

```bash
node <skill-dir>/src/cli.ts sync            # 계획
node <skill-dir>/src/cli.ts sync --apply
```

| 보고 | 뜻 | 조치 |
|---|---|---|
| `protected` | 사람이 고친 카드·`index.md`·`log.md` | 덮어쓰지 않습니다. 수정분을 옮긴 뒤 카드를 지우고 다시 sync하면 재생성됩니다. |
| `reverify` | 사람 확인(`verified`)이 있는 카드의 원문이 바뀜 | 확인 기록을 새 내용에 옮기지 않습니다. `verified`를 따로 보관·삭제 → sync → 새 원문 확인 후 다시 기록합니다. |
| `orphans_blocked` | 원문이 지워지거나 옮겨짐 | 검토 후 `--accept-removed <경로>` 또는 `--relocate OLD=NEW`. 카드는 `archive_dir`에 보존됩니다. |

### 3. 제거해도 사람 것은 남깁니다

```bash
node <skill-dir>/src/cli.ts remove            # 계획
node <skill-dir>/src/cli.ts remove --apply
```

receipt에 기록되고 **바뀌지 않은** 생성물과 색인 캐시만 지웁니다. `contract.json`·사람이 고치거나 추가한 파일·원문은 보존합니다. receipt가 없거나 위키 밖 경로를 담고 있으면 거부합니다.

## 성능 메모

- 색인과 질의는 결정론이며 LLM·임베딩 호출이 없습니다. 바뀐 원문만 재색인합니다.
- 수백 건 규모의 문서 모음에서는 응답 시간이 색인보다 **에이전트의 대화 턴 수**에 좌우되기 쉽습니다. 이 도구의 주된 가치는 속도보다 **근거 위치를 남기고 다시 찾게 하는 것**과 입고 규율에 있습니다.
- 자기 코퍼스로 재려면 `node tests/perf.probe.ts <git 저장소> <커밋> <원문 루트(쉼표 구분)> <질의>...`를 실행합니다(`node --test` 대상 아님).

## 안전 경계와 검증 방법

- 원문은 어떤 명령에서도 쓰기 대상이 아닙니다. 쓰기는 `--apply`가 있을 때만, 트랜잭션(사전 이미지 기록·원자적 교체·실패 시 rollback)으로 수행합니다.
- daemon·cron·hook·자동 갱신·전역 설정 편집은 없습니다.
- 확인한 실행 환경은 Linux/WSL입니다. 3.3.x에서 Claude Code는 기존 사용·회귀 테스트로, Codex(CLI 0.166.0)는 격리 샘플 프로젝트에서 `.agents/skills` 발견·`$wiki-desk` 호출·CLI 실행을 실측했습니다. 3.4.0은 2026-12-13에 Claude Code(2.1.346, 모델 claude-opus-5-5), Codex(codex-cli 0.177.3, gpt-6.2-sol), agy(1.5.30, claude-opus-5-5-low)를 headless로 실행해 샘플 프로젝트에서 실측했습니다. 상위 폴더에 같은 이름의 미끼 스킬을 둔 상태에서 세 호스트 모두 프로젝트의 정본 + 링크 스킬을 쓰고 미끼를 상위 스킬로 보고했습니다. 추천안 초기화 결과는 기대 트리와 같았고, 기존 `AGENTS.md`와 충돌하면 아무것도 쓰지 않고 처리 방법을 물었으며, 시험 문서 입고 뒤 `check`가 ok였습니다. Codex·agy는 설치 블록의 `권장:` 줄대로 첫 세션 전에 사용자가 `git init`한 프로젝트에서 실측했습니다(Codex sandbox는 `.git` 생성을 막습니다). agy는 적용 명령이 print 모드에서 거절(soft-deny)되어 멈춘 세션을 사용자 역할로 한 번 재개한 뒤 완료했습니다. Hermes 등 다른 호스트, 다른 모델·버전, Windows·macOS는 미검증입니다.
- 1.0.x 이관과 OKF 형식 교정(`format`)은 범위 밖입니다. 이 두 기능은 Python 1.1.0(`wiki-desk_PY` 브랜치 이력의 커밋 `7d951ad`)에만 있고, PY 3.4.0에도 없습니다.
- 알려진 미수정 사항: sync가 소유를 판정한 뒤 쓰기까지 약 0.1초 사이에 사람이 같은 카드를 저장하면 덮어쓸 수 있음, 계약 JSON의 중복 키를 거부하지 않음, 상시 타입 검사 단계 없음(TypeScript strict 점검은 개발 중 1회 통과).

```bash
cd <skill-dir> && node --test                  # 결정론 회귀(LLM·네트워크 없음)
node scripts/sanitize-check.ts                  # 배포 위생 0건
node scripts/package-manifest.ts --check        # manifest 대조
```

개발 중 추가로 OKF 공식 예제 81건 round-trip 무손실, 코드 리뷰 6종 5라운드(치명·주요 결함 0)를 확인했습니다. 시험 통과는 실제 프로젝트에서의 인식·사용 성공을 뜻하지 않습니다.

## 더 읽을 문서

| 파일 | 읽는 이유 |
|---|---|
| [SKILL.md](SKILL.md) | 에이전트가 따르는 질의 루프와 명령 |
| [OKF](references/okf.md) | 카드 형식과 OKF 0.2 MUST 조항 |
| [권위](references/authority.md) | 권위 순서와 승인·검토의 경계 |
| [호스트별 안내](references/hosts.md) | Claude Code·Codex·agy 정본 + 링크 배치·설치 블록·호출·권한·인식 확인 |
| [초기화](references/init.md) | 추천안 질문 ①→⑨→끝·응답 파일·계획 JSON·충돌 처리 |
| [설치와 초기화](references/installation.md) | 설치·초기화·제거 세부 |
| [업그레이드](references/upgrade.md) | 버전 패치 절차·릴리스 호환표·도서관 호환 원칙 |
| [헌장 항목](references/charter.md) | 기존 헌장에 옮겨 적을 항목 예시(채택은 선택, 설치에 필요 없음) |
| [유지보수](references/maintenance.md) | sync·protected·reverify·고아 처리 |

라이선스: [MIT](LICENSE).
