# 호스트별 안내 — Claude Code · Codex · agy

wiki-desk의 CLI·계약·위키 형식은 호스트와 무관하게 같다. 호스트마다 다른 것은 **스킬 폴더 위치·발견·호출·권한** 네 가지뿐이다. 이 문서는 그 차이만 다룬다. 공통 동작은 [SKILL.md](../SKILL.md)·[installation.md](installation.md)가 정본이다.

## 배치 — 정본 하나와 링크
- 정본은 하네스 중립 경로 `<프로젝트>/skills/wiki-desk/` 하나다.
- 하네스별 스킬 폴더는 정본을 가리키는 디렉터리 심볼릭 링크(상대 `../../skills/wiki-desk`)다. Claude Code는 `.claude/skills/wiki-desk`, Codex와 agy는 `.agents/skills/wiki-desk` 하나를 함께 쓴다.
- 링크를 만들 수 없는 환경(권한·파일시스템)에서만 그 자리에 같은 버전 **사본**을 둔다. 사본은 업그레이드 때 정본과 함께 바꾼다.
- 명령의 `<skill-dir>`는 정본 `skills/wiki-desk`를 권한다. 링크 경로로 실행해도 같은 파일이다.
- 위키(`__llm-wiki/`)는 하네스 수와 관계없이 프로젝트 루트에 **하나만** 둔다. 한 하네스를 지원하려고 다른 하네스의 설정 파일을 만들거나 고치지 않는다.

## 한눈에 보기
| 항목 | Claude Code | Codex | agy |
|---|---|---|---|
| 스킬 폴더 | `.claude/skills/wiki-desk/`(링크) | `.agents/skills/wiki-desk/`(링크) | `.agents/skills/wiki-desk/`(Codex와 같은 링크) |
| 진입 지침 | `CLAUDE.md`(초기화 추천은 `@AGENTS.md`) | `AGENTS.md` | `AGENTS.md` |
| 발견 | 프로젝트 스킬 목록에 `wiki-desk` | 저장소의 `.agents/skills`에서 `SKILL.md`의 `name`·`description`으로 발견 | 워크스페이스의 `.agents/skills`에서 발견 |
| 명시 호출 | `/wiki-desk` | `$wiki-desk` | `/wiki-desk`(목록은 `/skills`) |
| 자동 선택 | `description`과 호스트 정책에 따름 — 매 요청 선택을 보장하지 않음 | 같음 | 같음 |
| 명령 실행 위치 | 프로젝트 루트 | 프로젝트 루트(Codex를 프로젝트 루트에서 시작. 프로젝트가 git 저장소도 신뢰 폴더도 아니면 `codex exec`는 `--skip-git-repo-check` 없이 시작을 거부한다) | 프로젝트 루트(agy를 프로젝트 루트에서 시작) |
| 권한 | 프로젝트가 정한 명령 허용 규칙 | 세션의 sandbox·승인 정책 | 실행 모드(`--mode`)·사용자 설정 |

## 설치 — 정본과 링크만 만든다
- 설치는 정본 `skills/wiki-desk/`에 배포 태그를 풀고 쓰는 하네스의 링크를 만드는 일이다. `docs/`·`AGENTS.md`·`CLAUDE.md`·작업 규칙·`.gitignore`·위키는 [초기화](init.md)가 사용자의 답대로 만든다. `git init`은 설치 블록이 추천만 하고(실행하지 않는다), 사용자가 고르면 설치 직후 또는 초기화 ①에서 한다. hook·cron·전역/profile 설정은 어느 쪽도 만들지 않는다.
- 설치가 끝나면 사용자에게 초기화(추천안 질문)를 제안한다. 강제하지 않는다.
- 아래 블록은 정본이나 링크 자리 중 하나라도 이미 있으면 아무것도 쓰지 않고 멈춘다(exit 1). 이미 설치돼 있다면 [업그레이드](upgrade.md) 절차를 따른다.
- 준비물: Python 3.12 이상, 이 저장소의 git clone(`SOURCE`). Python이 없으면 차단 사유를 보고하고 자동 설치하지 않는다.
- 첫 하네스 세션 전에 프로젝트가 자체 git 루트인 것을 권장한다(특히 Codex). 블록은 가드 뒤·첫 쓰기 앞에서 자체 git 루트 여부(`확인:`/`권장:`)와 상위 경로의 같은 이름 스킬(`보고:`)을 출력한다. 이 점검은 아무것도 쓰지 않는다.

```bash
(
  set -euo pipefail
  SOURCE="/absolute/path/to/wiki-desk"     # 이 저장소를 받은 폴더(git clone)
  VERSION="v3.4.0-py"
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
  python3 -B scripts/package-manifest.py --check   # 파일 집합·sha256 대조
  python3 -B -m unittest discover -s tests
)
```

기존 스킬이 있어 멈췄다면, 그 폴더 `SKILL.md`의 `metadata.version`을 보고하고 사용자에게 업그레이드·중단 중 무엇을 할지 묻는다. 묻지 않고 지우거나 덮어쓰지 않는다.

블록이 `권장:`·`보고:` 줄을 냈다면 에이전트는 그 줄을 사용자에게 그대로 전하고, 첫 하네스 세션 전에 프로젝트 루트에서 로컬 `git init`을 할지 묻는다(강제하지 않는다). 사용자가 고르면 에이전트나 사용자가 프로젝트 루트에서 `git init`을 실행한다. sandbox가 `.git` 생성을 막는 세션(예: Codex workspace-write)에서는 사용자가 직접 실행하거나(Claude Code에서는 `! git init`) 권한 상승을 승인한다. 무응답·거절은 승인이 아니며 설치는 그대로 성공이다. 설치 때 `git init`을 했으면 초기화 ①은 `git init`이 필요 없다고 계획한다.

## 상위 동명 스킬과 git 루트
하네스는 작업 폴더 밖의 스킬·지침도 함께 발견할 수 있다. 예를 들어 Codex는 저장소 루트까지 올라가며 `.agents/skills`를 찾는다. 프로젝트가 다른 저장소 안에 있으면 상위 폴더의 `wiki-desk`가 이 프로젝트의 것 대신 불릴 수 있다.

- 설치 블록은 첫 하네스 세션 전에 같은 판정(심볼릭 링크 `.git`은 따라가 판정)으로 자체 git 루트 여부(`확인:`/`권장:`)와 상위 폴더의 같은 이름 스킬(`보고:`)을 출력한다. 자체 git 루트가 아니면 로컬 `git init`을 추천만 한다([설치](#설치--정본과-링크만-만든다)).
- 초기화 계획은 상위 폴더의 같은 이름 스킬을 `parent_skills`·`warnings`로 항상 보고한다.
- 초기화 ①의 추천은 프로젝트가 자체 git 저장소가 아니면 로컬 `git init`을 하는 것이다(강제하지 않는다).
- 자체 git 저장소는 루트의 `.git`이 파일(worktree·submodule)이거나 `HEAD`가 있는 디렉터리인 경우다. sandbox가 보여 주는 빈 `.git`은 저장소가 아니다. `.git`이 심볼릭 링크면 링크를 따라가 판정한다(따라갈 수 없는 링크나 `.git/HEAD`는 저장소가 아니다. 다만 git과 같게 내용이 `refs/`로 시작하는 `.git/HEAD` 링크는 대상 ref가 없어도 저장소다). ①=1이고 `exclude`로 ①을 빼지 않았는데 링크가 저장소가 아닌 곳을 가리키거나 실제 `.git` 디렉터리의 `HEAD`를 따라갈 수 없으면 초기화는 그곳에 `git init`하지 않고 멈춘다. ①=2·3이면 멈추지 않고 자체 git 저장소가 아니라고 경고만 한다. sandbox가 `.git` 생성을 막으면 초기화는 다른 쓰기 없이 멈춘다([init.md](init.md#계획--확인--적용)).
- 상위 스킬이 보고되면 세션을 프로젝트 루트에서 시작하고, 호출된 스킬의 경로가 이 프로젝트의 `skills/wiki-desk`(또는 그 링크)인지 확인한다.

## 권한
- **Claude Code**: 서브에이전트가 CLI를 쓰게 하려면 프로젝트가 명령 허용 규칙을 둘 수 있다(예: `Bash(python3 skills/wiki-desk/src/cli.py:*)`). 규칙은 명령 문자열 앞부분으로 맞춰지므로, 링크 경로(`.claude/skills/wiki-desk/…`)로 실행한다면 그 경로의 규칙이 따로 필요하다. SKILL.md의 명령은 한 줄씩 그대로 실행한다. 규칙 추가는 프로젝트 소유자의 결정이며 설치가 대신 넣지 않는다.
- **Codex**: 세션의 sandbox·승인 정책을 그대로 따른다. 막히면 차단 사실을 보고하고 정책을 임의로 완화하지 않는다. workspace-write sandbox는 `.git` 생성을 막아 Codex 세션 안의 `git init`(설치 블록의 권장·초기화 ①)이 실패한다. 그래서 Codex로 초기화하려면 첫 Codex 세션 전에 프로젝트를 자체 git 루트로 만들어 두는 것(사용자가 직접 `git init`하거나 권한 상승을 승인)이 사실상 선행 조건이다.
- **agy**: 실행 모드(`--mode`)와 사용자 설정을 그대로 따른다. 막히면 차단 사실을 보고하고 모드·설정을 임의로 완화하지 않는다. print 모드(`agy -p`)에서는 허용 목록 밖 명령과 `echo`·`;`·`|`를 쓴 명령이 확인 없이 거절(soft-deny)되어 세션이 멈출 수 있다. 명령은 한 줄에 하나씩 실행하고, 프로젝트 루트가 아닌 곳에서는 `cd … &&` 대신 `--root`를 쓴다([다른 디렉터리에서 실행할 때](#다른-디렉터리에서-실행할-때)).

명령별 쓰기 범위(호스트 공통):

| 명령 | 쓰기 |
|---|---|
| `read`·`tree`·`status`·`check`·`sync`(계획)·`init`(계획)·`remove`(계획) | 없음 — 쓰기 금지 환경에서도 동작 |
| `query` | 색인 캐시(`<wiki_dir>/<cache_dir>/`)가 없거나 원문보다 오래되면 캐시를 다시 쓴다. 쓰기 금지 환경에서는 캐시가 최신일 때만 동작하고, 아니면 접근 오류로 멈춘다. 캐시는 파생물이며 원문·카드는 쓰지 않는다 |
| `init --answers … --apply` | 응답대로 정본·링크·문서 폴더·`example.md`·헌장·`.gitignore` 블록·위키·`git init`. 프로젝트 쓰기가 허용된 세션에서만 실행한다 |
| `init --contract … --apply`·`sync --apply`·`remove --apply` | 위키 파일(계약·receipt·카드·index·log). 프로젝트 쓰기가 허용된 세션에서만 실행한다 |

## 다른 디렉터리에서 실행할 때
CLI는 `--root`가 없으면 **현재 디렉터리**를 프로젝트 루트로 본다. 프로젝트 루트가 아닌 곳(스킬 폴더 안 포함)에서 실행하면 그 위치를 프로젝트로 오인한다. 그러므로 다른 위치에서는 세 가지를 모두 절대경로로 준다.

```bash
python3 /abs/project/skills/wiki-desk/src/cli.py status --root /abs/project
python3 /abs/project/skills/wiki-desk/src/cli.py init --answers /abs/path/answers.json --root /abs/project
python3 /abs/project/skills/wiki-desk/src/cli.py init --contract /abs/path/contract.json --root /abs/project
python3 /abs/project/skills/wiki-desk/src/cli.py query --terms "질의할 개념" --with-text --limit 5 --root /abs/project
```

- `init --answers <파일>`·`init --contract <파일>`의 상대경로는 **명령을 실행한 디렉터리** 기준으로 풀린다(`--root` 기준이 아니다). 헷갈리면 절대경로를 쓴다.
- `read`·`tree`의 원문 경로는 `--root` 기준 상대경로다.

## 인식 확인 — CLI 성공과 따로 본다
파일 존재·`python3 -B -m unittest discover -s tests`·`status` 성공은 호스트가 스킬을 **읽었다는 증거가 아니다**. 프로젝트 루트에서 시작한 새 세션에서 따로 확인한다.
- Claude Code: 새 세션의 스킬 목록에 `wiki-desk`가 보이는가, `/wiki-desk`로 호출했을 때 SKILL.md 지침(질의 루프)을 따르는가.
- Codex: `$wiki-desk`로 호출했을 때 SKILL.md 지침을 읽고 `<skill-dir>` 명령을 실행하는가. 예: `codex exec "\$wiki-desk 로 status 를 실행하고 SKILL.md 의 질의 루프 첫 단계를 그대로 인용해줘"`.
- agy: `/skills` 목록에 `wiki-desk`가 보이는가, `/wiki-desk`로 호출했을 때 SKILL.md 지침을 따르는가. headless 예: `agy -p "/wiki-desk 로 status 를 실행하고 SKILL.md 의 질의 루프 첫 단계를 그대로 인용해줘"`.

## 보고할 네 상태
설치 결과는 아래 네 상태를 **따로** 보고한다. 확인하지 않은 상태를 성공으로 합치지 않는다.

| 상태 | 확인 방법 | 예 |
|---|---|---|
| 1. 패키지 설치 | 설치 블록 exit 0(manifest·테스트 통과), 링크가 정본을 가리킴 | 성공 / 기존 스킬 보존으로 중단 / 링크 대신 사본 |
| 2. 호스트 발견·로드 | 위 인식 확인 | 확인 / 미확인(NOT_RUN) |
| 3. 초기화·계약 준비 | [초기화](init.md) 적용 또는 `<wiki_dir>/contract.json` 존재·`check` 실행 가능 | 초기화 전·계약 없음은 **설치 실패가 아니다** — 사용자가 답하기 전 정상 상태 |
| 4. 입고·질의 | `sync --apply` 뒤 `check` ok, `query`→`read` 회수 | 성공 / 미실행 |

계약이 없으면 `status`·`check`·`query` 등 데이터 명령은 `계약 파일은 정확히 하나여야 한다(__llm-wiki, __llm_wiki): 발견 0개` 오류로 멈춘다. 이는 상태 3이 아직 아니라는 신호이며 설치 실패가 아니다. 상태 1·2와 구분해 보고한다.
