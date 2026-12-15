# 설치·초기화·제거 (PY판)

## 전제
- Python 3.12 이상. 표준 라이브러리만 쓴다. 외부 패키지(pip) 의존성은 없다. `respect_gitignore: true` 계약은 Git 실행 파일과 Git 작업트리도 필요하다. 없으면 차단 사유를 보고하고 자동 설치하지 않는다.
- 스킬은 **폴더 전체**가 한 단위다. `SKILL.md`만 복사하는 것은 설치가 아니다.
- 스킬은 정본 `skills/wiki-desk/` 하나에 두고, 하네스별 스킬 폴더(Claude Code `.claude/skills/wiki-desk/`, Codex·agy `.agents/skills/wiki-desk/`)는 정본을 가리키는 링크로 둔다. 링크를 만들 수 없을 때만 같은 버전 사본을 둔다. 설치 블록·권한·인식 확인은 [hosts.md](hosts.md). 쓰지 않는 하네스의 경로·전역/profile 설정은 건드리지 않는다.

## 스킬 설치(코드)
1. 배포 태그 커밋을 `git archive <태그> | tar -x -C skills/wiki-desk/`로 풀고 쓰는 하네스의 링크를 만든다([hosts.md](hosts.md)의 설치 블록). 정본이나 링크 자리에 기존 스킬이 있으면 덮어쓰지 않고 멈춘 뒤 [upgrade.md](upgrade.md)로 차이를 먼저 검토한다. 블록은 쓰기 전에 자체 git 루트 여부와 상위 경로의 같은 이름 스킬을 출력하고, 자체 git 루트가 아니면 첫 하네스 세션 전에 로컬 `git init`을 추천만 한다(실행은 사용자 선택).
2. 설치본에서 `python3 -B scripts/package-manifest.py --check`(파일 집합·sha256)와 `python3 -B -m unittest discover -s tests`(결정론 회귀·위생·manifest 게이트 포함)를 확인한다.
3. 설치는 정본과 링크만 만든다. `docs/`·헌장·`AGENTS.md`·`CLAUDE.md`·`.gitignore`·위키는 아래 초기화가 사용자의 답대로 만든다. 설치 블록은 `git init`을 실행하지 않는다 — 설치 뒤 사용자가 고르면 실행하거나 초기화 ①에서 한다. hook·전역 설정은 어느 쪽도 만들지 않는다. 커밋·다른 브랜치 반영은 프로젝트 규칙을 따른다.

## 프로젝트 초기화(추천안)
설치 뒤 사용자에게 초기화를 제안한다(강제하지 않는다). 질문 문구·응답 파일·충돌 처리는 [init.md](init.md)를 따른다.

| 명령 | 쓰기 |
|---|---|
| `python3 <skill-dir>/src/cli.py init --answers <응답 파일>` | 없음 — 계획 JSON 출력 |
| 위 명령 + `--apply` | 응답대로 정본·링크·문서 루트·`example.md`·헌장·`.gitignore` 블록·위키·`git init` 생성 |
| `--apply`인데 계획의 `blocked`가 `null`이 아님(미정 충돌·중단·적용 보류·위키 원문 루트 없음·git 실행 불가·링크 `.git`·따라갈 수 없는 `.git/HEAD`) | 없음 — JSON을 낸 뒤 exit 1 |
| `--apply` 중 `git init`이 실패(`blocked: "git-init"`)하거나 다른 쓰기가 실패(`blocked: "apply-failed"`) | 이번 실행이 만든 것을 지우거나 되돌린 뒤 JSON을 내고 exit 1. `git init` 실패에서 새로 생긴 `.git`을 지우지 못하면 남은 `.git`과 사유를 `warnings`에 낸다. 시스템 오류가 아닌 실패와 `apply-failed`의 되돌리기 자체가 실패하면 JSON 없이 exit 1이다. 이미 있던 `.git` 안의 변경 등 되돌리지 않는 범위는 [init.md](init.md#계획--확인--적용) 4 |

- 헌장·문서 폴더는 초기화 ④·⑧에서 추천하며 강제하지 않는다. 사용자가 고르지 않은 항목은 만들지 않는다. 이미 헌장이 있는 프로젝트가 항목 단위로 옮겨 적을 내용은 [charter.md](charter.md).
- `--answers`와 `--contract`는 함께 쓸 수 없다.

## 위키만 초기화(계약 직접 지정)
| 명령 | 쓰기 |
|---|---|
| `python3 <skill-dir>/src/cli.py init --contract <합의 계약 파일>` | 없음 — 생성 계획 출력 |
| 위 명령 + `--apply` | `<wiki_dir>/contract.json`·`receipt.json`·`.gitignore`(캐시 제외)·`index.md`·`log.md`·`glossary.json`(자동 추출 켬) 생성 |
| `… sync` → `… sync --apply` | 카드 생성 |
| `… check` | 없음 |

- 기존 위키(`__llm-wiki/`·`__llm_wiki/` 어느 쪽이든)가 있으면 `init`은 거부한다(덮어쓰기 없음).
- `wiki_dir`는 계약의 리터럴 그대로다(`__llm-wiki`와 `__llm_wiki`는 다른 값).
- 적용 후 `status`·`check`·원문 불변(`git diff --diff-filter=MD -- <source_roots>` 공집합)을 확인한다.

- `--contract`의 상대경로는 명령을 실행한 디렉터리 기준이다. 다른 위치에서 실행할 때는 [hosts.md](hosts.md#다른-디렉터리에서-실행할-때).

## 업그레이드
이미 설치된 스킬을 새 버전으로 바꾸는 절차와 버전별 도서관 조치는 [upgrade.md](upgrade.md)를 따른다.

## 제거
| 명령 | 동작 |
|---|---|
| `… remove` | 계획만 |
| `… remove --apply` | receipt에 기록되고 **변경되지 않은** wiki-desk 생성물(카드·보존 카드·`index.md`·`log.md`·`.gitignore`)과 색인 캐시를 제거. `contract.json`·`receipt.json`(사람 키만 더한 카드의 소유 기록만 남음)·사용자가 수정하거나 추가한 파일·원문은 보존. receipt가 없거나 위키 밖 경로를 담고 있으면 거부 |

거부되면 차이를 보고하고 파일을 보존한다. 원문은 어떤 제거 모드에서도 대상이 아니다. `remove`는 위키 생성물만 다룬다. 초기화가 만든 `docs/`·헌장·`.gitignore` 블록·링크·정본은 대상이 아니며, 되돌리려면 git으로 되돌린다.

remove 뒤 `sync --apply`를 실행하면 위키가 다시 채워진다(`index.md`·`log.md`·`.gitignore` 재생성. 사람 키만 더한 카드는 원문 변경 시 갱신, 그 밖의 사람 수정 카드는 `protected`). 위키를 완전히 없애려면 남은 `contract.json`·`receipt.json`·사람 파일을 확인한 뒤 직접 지운다.

## 인식 확인
파일 존재나 `status` 성공은 host가 스킬을 인식했다는 뜻이 아니다. 새 세션에서 스킬 목록·실제 로드를 따로 확인하고 결과를 분리해 기록한다.
