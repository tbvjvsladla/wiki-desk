# 초기화 — 추천안 질문과 `init --answers`

사용자가 wiki-desk 초기화나 설치 직후의 프로젝트 준비를 요청하면 이 문서대로 질문하고, 답을 응답 파일에 적어 CLI로 계획을 본 뒤 적용한다. 질문을 보일 때 이 문서(`references/init.md`)를 따른다고 밝힌다.

## 원칙
- 추천안은 **초기화 때 추천하며 강제하지 않는다.** 사용자가 고르지 않은 항목은 만들지 않는다. 설치 요청은 초기화 적용 요청이 아니다. 무응답·거절은 승인이 아니다.
- 기존 프로젝트의 문서 폴더·명명·헌장을 존중한다. 기존 파일은 묻지 않고 덮어쓰지 않는다(아래 "충돌").
- CLI는 응답 파일대로 결정론으로 만들기만 한다. 계획(쓰기 0)과 적용(`--apply`)을 나누고, 커밋·스테이징은 하지 않는다. hook·cron·전역 설정은 만들지 않는다.
- 위키만 만드는 기존 `init --contract <계약 파일>`은 그대로 있다([installation.md](installation.md)).

## 질문 공통 형식
1. 질문 순서는 ①→⑨→끝으로 고정한다.
2. 질문마다 네 선택지를 모두 보인다: 1번 추천(Recommended), 2번 1번의 축소·간소판, 3번 최소 적용 또는 나중에, 4번 직접 입력.
3. 순서를 지키면 여러 질문을 묶어 물어도 된다. "질문을 모두 보여 달라"는 요청이면 ①부터 끝까지 한 번에 보이고 답을 기다린다.
4. 표시 수단(선택지 UI·번호 목록)은 하네스가 고른다.
5. 답은 응답 파일에 적고 CLI로 계획을 본 뒤 `--apply`로 적용한다.

질문·선택지 문구의 정본은 `assets/init/questions.json`이다. 아래 문구는 그 파일과 글자까지 같다.

## 질문

### ① 프로젝트 루트 — `root`

어느 폴더를 이 프로젝트의 루트로 삼고 git 저장소는 어떻게 둘까요?

1. 현재 폴더를 루트로. 상위 동명 스킬을 보고하고, 자체 git 저장소가 아니면 로컬 `git init` (Recommended)
2. 현재 폴더를 루트로, `git init` 없이 상위 동명 스킬 경고만
3. 루트·git은 나중에(경고만 출력)
4. 직접 입력
   - `note`: 원하는 루트·git 처리를 서술한다. CLI는 이 서술을 실행하지 않고 계획에 그대로 보고한다.

### ② 스킬 배치 — `skill_layout`

wiki-desk 스킬을 어디에 두고 어떤 하네스에서 쓰게 할까요?

1. 정본 `skills/wiki-desk/` + `.claude/skills/wiki-desk`·`.agents/skills/wiki-desk` 링크(Claude Code·Codex·agy). 링크 불가 시 같은 버전 사본 (Recommended)
2. 정본 + 쓰는 하네스의 링크만
3. 정본만, 링크는 나중에
4. 직접 입력
   - `hosts`: 링크를 만들 하네스 목록(claude·codex·agy 중 하나 이상).

### ③ 문서 루트 — `docs_root`

원문 문서를 둘 문서 루트를 어떻게 할까요?

1. `docs/` 새로 생성 (Recommended)
2. 기존 문서 폴더를 원문 루트로 지정
3. 나중에(원문 루트 없이 스킬만)
4. 직접 입력
   - `path`: 문서 루트로 쓸 프로젝트 상대 경로.

### ④ 하위 폴더 — `doc_folders`

문서 루트 아래에 어떤 하위 폴더를 만들까요?

1. 7개(interview·plan·devlog·checklist·report·request·response) + 각 `example.md` (Recommended)
2. 작업 절차 4개 + 각 `example.md`
3. 만들지 않음(나중에 직접)
4. 직접 입력
   - `folders`: 만들 폴더 이름 목록. 추천 7개에 없는 이름은 종류를 사용자가 채울 `example.md`로 만들고, ⑦에서 입고 여부·권위를 함께 묻는다.

### ⑤ 파일명 규칙 — `filename_rule`

문서 파일명 규칙을 무엇으로 할까요?

1. `<접두>_<YYMMDDHH>_<한글제목>.md`, 같은 HH 충돌 시 `<접두>_<YYMMDDHH>_<MM_SS>_<한글제목>.md`. 접두=문서·폴더 패키지 종류(영문 소문자) (Recommended)
2. 접두 없이 `<YYMMDDHH>[_<MM_SS>]_<제목>.md`
3. 규칙 없음(파일명 검사 끔)
4. 직접 입력
   - `pattern`: 파일명 정규식. named group `prefix`·`yymmddhh`·`title`이 모두 있어야 한다.
   - PY 제한: `pattern`과 계약 `filename_pattern`은 JavaScript 정규식(플래그 없음)으로 읽는다. 가변 폭 뒤보기(`(?<=ab|c)`·`(?<=a+)`)는 Python `re`로 옮길 수 없어 PY에서만 정규식 오류가 된다(TS는 받는다).
   - PY 제한(그룹 값): Python `re`로 옮긴 패턴은 JavaScript와 그룹 값이 다를 수 있다. 빈 내용을 잡는 선택 그룹(`^(?<a>)?x$`)은 JS에서 값 없음, PY에서 빈 문자열이다. 반복 안의 캡처는 JS가 반복마다 비우지만 PY는 앞 반복 값을 유지한다(`^(?:(?<a>x)|y)+$`를 `xy`에 쓰면 JS는 값 없음, PY는 `x`). 뒤보기 안의 역참조(`(?<=(a)\1)`)는 PY에서 정규식 오류다. `prefix`·`yymmddhh`·`title`을 선택 그룹이나 반복 안에 넣는 직접 입력 패턴만 영향을 받고, 추천안 규칙 1~3의 패턴은 TS·PY 그룹 값이 같다.

### ⑥ docs·위키 git — `git_policy`

문서와 위키를 git에서 어떻게 추적할까요?

1. `example.md`·헌장·스킬만 추적, 발행 문서와 `__llm-wiki/` 전체 비추적 (Recommended)
2. 위키 캐시(`.cache/`)만 제외, 문서·위키 추적
3. `.gitignore`를 건드리지 않음
4. 직접 입력
   - `lines`: `# wiki-desk init` 표식 블록에 넣을 `.gitignore` 규칙 목록.

### ⑦ 위키 입고·권위 — `wiki_ingest`

어떤 폴더를 위키에 입고하고 권위를 어떻게 줄까요?

1. 작업 절차 4개만 입고, devlog 100 > checklist 85 > plan 55 > interview 45. report·request·response·`example.md` 제외 (Recommended)
2. `docs/` 전체 입고, 권위 없음(모두 0)
3. 위키 계약·초기화는 나중에
4. 직접 입력
   - `rules`: 폴더별 입고 규칙 목록: `folder`, `ingest`(참/거짓), 입고하면 `authority_rank`(0~100)·`document_type`·`role`.

### ⑧ 헌장 — `charter`

프로젝트 헌장 문서를 어떻게 만들까요?

1. `rules/workflow.md`(작업수행규칙)·`rules/docs.md`(문서발행규칙) + `AGENTS.md`(두 규칙·wiki-desk 위치 참조) + `CLAUDE.md`=`@AGENTS.md` (Recommended)
2. `AGENTS.md` 단일 헌장 + `CLAUDE.md`=`@AGENTS.md`
3. 헌장 없음(`example.md`만)
4. 직접 입력
   - `files`: 만들 헌장 파일 목록(`rules/workflow.md`·`rules/docs.md`·`AGENTS.md`·`CLAUDE.md` 중에서).

### ⑨ 적용 — `apply`

초기화 계획을 어떻게 적용할까요?

1. 계획을 보여 준 뒤 그대로 적용 (Recommended)
2. 일부 항목을 빼고 적용
   - `exclude`: 적용에서 뺄 질문 id 목록(①~⑧).
3. 응답 파일만 남기고 적용은 나중에
4. 직접 입력
   - `note`: 원하는 적용 방식을 서술한다. CLI는 이 서술을 실행하지 않고 계획에 그대로 보고한다.

### 끝 초기 커밋 — `initial_commit`

초기화가 끝나면 초기 커밋을 할까요?

1. 에이전트가 확인 후 초기 커밋 (Recommended)
2. 스테이징만
3. 커밋하지 않음
4. 직접 입력
   - `note`: 원하는 커밋 처리를 서술한다.

CLI는 어떤 답이든 커밋·스테이징하지 않고 답을 계획에 기록만 한다. 커밋은 에이전트가 사용자 확인 뒤에 한다.

### 질문 사이 종속
- ③=3이면 ④·⑤·⑦은 묻지 않고 3으로 둔다.
- ④에서 직접 입력한 폴더(추천 7개에 없는 이름)는 ⑦에서 폴더별 입고 여부·권위를 함께 묻고 `rules`에 적는다.

## 응답 파일
형식의 정본은 `assets/init/answers.schema.json`, 모든 질문에 추천을 고른 예는 `assets/init/recommended.answers.json`이다.

- 최상위: `schema_version`(1), `answers`(질문 id마다 `{ "choice": 1~4, … }`), 선택 키 `project_name`(없으면 루트 폴더 이름), `conflicts`(아래 "충돌").
- 질문 id: ①`root` ②`skill_layout` ③`docs_root` ④`doc_folders` ⑤`filename_rule` ⑥`git_policy` ⑦`wiki_ingest` ⑧`charter` ⑨`apply` 끝`initial_commit`.
- 선택별 필수 필드: ①4 `note`, ②2·4 `hosts`, ③2·4 `path`, ④4 `folders`, ⑤4 `pattern`, ⑥4 `lines`, ⑦4 `rules`, ⑧4 `files`, ⑨2 `exclude`, ⑨4 `note`, 끝4 `note`. 그 밖의 질문은 `note`를 덧붙일 수 있다.
- 직접 입력 예(④4 + ⑦4, 나머지는 추천):

```json
{
  "schema_version": 1,
  "answers": {
    "root": { "choice": 1 },
    "skill_layout": { "choice": 2, "hosts": ["claude", "agy"] },
    "docs_root": { "choice": 1 },
    "doc_folders": { "choice": 4, "folders": ["plan", "devlog", "minutes"] },
    "filename_rule": { "choice": 1 },
    "git_policy": { "choice": 1 },
    "wiki_ingest": { "choice": 4, "rules": [
      { "folder": "devlog", "ingest": true, "authority_rank": 100, "document_type": "devlog", "role": "execution-narrative" },
      { "folder": "plan", "ingest": true, "authority_rank": 55, "document_type": "plan", "role": "intent" },
      { "folder": "minutes", "ingest": false }
    ] },
    "charter": { "choice": 1 },
    "apply": { "choice": 1 },
    "initial_commit": { "choice": 1 }
  }
}
```

**응답 파일 위치**: ⑨=1·2이면 프로젝트 **밖**(하네스의 임시 폴더 등)에 쓴다. 초기화가 계획하지 않은 파일을 프로젝트 트리에 남기지 않는다. ⑨=3·4(적용을 미룸)이면 보관 위치를 사용자에게 묻고, 기본으로 프로젝트 루트의 `wiki-desk.answers.json`을 제안한다. `--answers`의 상대경로는 명령을 실행한 디렉터리 기준이므로 절대경로로 넘긴다.

## 계획 → 확인 → 적용
프로젝트 루트에서 한 줄씩 실행한다.

```bash
python3 <skill-dir>/src/cli.py init --answers /absolute/path/to/answers.json           # 계획(쓰기 0)
python3 <skill-dir>/src/cli.py init --answers /absolute/path/to/answers.json --apply   # 적용
```

1. 계획을 실행하고 `create`·`link`·`contract`·`git_init`·`conflicts`·`deferred`·`warnings`·`parent_skills`를 사용자에게 요약한다. `parent_skills`가 있으면 그 상위 스킬은 이 프로젝트가 쓰지 않는다는 점과 ①(자체 git 루트)을 함께 설명한다([hosts.md](hosts.md#상위-동명-스킬과-git-루트)).
2. ⑨에 따라 진행한다. 1=같은 명령에 `--apply`. 2=`exclude`를 응답에 적고 계획을 다시 보인 뒤 적용. 3·4=적용하지 않는다(CLI도 `blocked: "apply-choice"`로 거절한다). `exclude`로 ③·④를 빼서 ⑦의 원문 루트(입고 폴더 또는 문서 루트)가 적용 뒤에도 없으면 CLI는 `blocked: "source-roots"`로 거절하고 없는 루트를 `warnings`에 적는다. `exclude`를 줄이거나 ⑦을 3으로 하거나 `wiki_ingest`도 빼도록 다시 묻는다.
3. 충돌이 있으면 아래 "충돌"대로 묻고 다시 계획→적용한다.
4. `git init`은 적용의 첫 쓰기다. ①=1이고 `exclude`로 ①을 빼지 않았을 때, 계획에서 git을 실행할 수 없거나 `.git`이 git 저장소가 아닌 곳을 가리키는(따라갈 수 없는 곳 포함) 심볼릭 링크이거나 실제 `.git` 디렉터리의 `HEAD`를 따라갈 수 없으면 `blocked: "git-init"`이다(링크 대상과 그 `.git`에는 `git init`하지 않는다). ①=2·3이면 막지 않고 자체 git 저장소가 아니라고 경고만 한다.
   - 적용 때 `git init`이 실패하면 다른 쓰기는 하지 않고 `blocked: "git-init"`과 git의 오류를 `warnings`에 낸다. 이번 실행 전에 `.git`이 없었으면 `git init`이 만든 `.git`을 지우고 그 사실을 `warnings`에 낸다(지우지 못하면 남은 `.git`과 사유). 이번 실행 전부터 있던 `.git`(HEAD 없는)은 지우지 않고, `git init`이 그 안의 일부를 바꿨을 수 있다고 `warnings`에 낸다.
   - 그 뒤의 쓰기(파일·정본 복사·링크·위키)가 시스템 오류(errno가 있는 오류)로 실패하면 이번 적용에서 쓴 것을 되돌리고 `blocked: "apply-failed"`와 실패한 경로·오류 코드를 `warnings`에 낸다. 되돌리기는 이번 실행이 만든 `.git`과, 이미 있던 `.git` 안에 새로 생긴 항목을 지운다. 이미 있던 `.git`이 비어 있지 않았으면 그 안의 기존 항목(config·hooks 등)을 `git init`이 바꾼 것은 되돌리지 않고, 경고가 "모두 되돌렸다" 대신 그 사실을 적는다.
   - 시스템 오류가 아닌 실패와 되돌리기 자체의 실패는 JSON 없이 오류로 exit 1이다.
   - 모든 쓰기가 끝난 뒤 교체 전 자리(`.wiki-desk-aside-*`)를 지우지 못해도 적용은 성공이다(`applied: true`, exit 0). 남은 경로를 `warnings`에 내므로 확인 후 직접 지운다.
5. sandbox 하네스(예: Codex workspace-write)는 `.git`·`.agents`·`.codex` 같은 자리를 읽기 전용으로 막을 수 있다. 4의 막힘이 그 때문이면 에이전트는 사용자에게 권한 상승 승인이나 직접 실행(프로젝트 루트에서 `git init`, Claude Code는 `! git init`, 또는 적용 명령 자체)을 요청하고, 막힘이 풀린 뒤 같은 응답으로 다시 계획→적용한다. 막힌 자리를 우회하는 다른 쓰기 방법을 찾지 않는다.

계획 JSON(stdout):

| 필드 | 뜻 |
|---|---|
| `applied` | 실제로 썼으면 true |
| `root`·`answers` | 프로젝트 루트·응답 파일 절대경로 |
| `create[]` | `{path, kind, action, question}` — 만들 파일·폴더(정본 스킬·문서 루트·`example.md`·헌장·`.gitignore`) |
| `link[]` | `{path, target, action, mode, question}` — 하네스 링크. `mode`는 `symlink` 또는 `copy`(링크를 만들 수 없어 둔 같은 버전 사본) |
| `conflicts[]` | `{path, reason, allowed, resolution}` — 이미 있는 대상. `resolution`이 `null`이면 처리 미정 |
| `parent_skills` | 루트의 상위 폴더에서 찾은 같은 이름 스킬(`.agents/skills/wiki-desk`·`.claude/skills/wiki-desk`) 절대경로 |
| `git_init` | 적용 때 `git init`을 하는지. ①=1이고 `exclude`로 ①을 빼지 않았으며 자체 git 저장소(`.git` 파일, 또는 `HEAD`가 있는 `.git` 디렉터리. 심볼릭 링크는 따라가 판정하고 따라갈 수 없는 링크나 `HEAD`는 저장소가 아니다. 다만 git과 같게 내용이 `refs/`로 시작하는 `HEAD` 링크는 대상 ref가 없어도 저장소다)가 아니면 true. 빈 `.git`은 저장소가 아니다. 그 조건에서 `.git`이 저장소가 아닌 곳을 가리키는 링크이거나 `HEAD`를 따라갈 수 없는 실제 `.git` 디렉터리면 false이고 `blocked: "git-init"` |
| `contract` | `{path, action, source_roots, authority_rules}` 또는 `null`(⑦=3, `exclude`로 ⑦을 뺌, `blocked: "source-roots"`) |
| `deferred[]` | `{question, choice, note?}` — 미룬 것·직접 서술·`exclude`로 뺀 것(`note: "적용에서 뺐다"`) |
| `warnings` | 상위 동명 스킬, 자체 git 저장소가 아님, git 실행 불가·링크 `.git`·따라갈 수 없는 `.git/HEAD`·`git init` 실패와 `.git` 처리·적용 실패 사유, 지우지 못한 교체 전 자리 등 |
| `initial_commit` | `{choice, note?, performed_by: "agent"}` — CLI는 기록만 한다 |
| `writes` | 적용하면 바뀌는 항목 수. 같은 응답을 다시 적용하면 0 |
| `blocked` | `null`이면 적용 가능. 계획에서는 `abort` > `source-roots` > `conflicts` > `git-init` > `apply-choice` 순으로 하나. 적용 중 막히면 `git-init`(다른 쓰기 없음) 또는 `apply-failed`(되돌림, 범위는 위 4) |

`action` 값: `create`·`overwrite`·`merge`·`unchanged`·`keep`·`conflict`(처리 미정)·`abort`. `--apply`인데 `blocked`가 `null`이 아니면 JSON을 낸 뒤 exit 1이다. 계획에서 막히면 쓰지 않고, 적용 중 막히면 위 4의 범위대로 지우거나 되돌린 뒤다. 응답 파일 오류는 `응답 파일 검증 실패(…)`·`응답 파일 조건 위반(…)` 메시지로 exit 1이다.

## 충돌 — 사용자에게 묻는다
`conflicts[]`가 하나라도 미정이면 CLI는 아무것도 쓰지 않는다. 멈춰 끝내지 말고 파일마다 `allowed` 안에서 처리를 묻는다.

- 덮어쓰기(`overwrite`): 추천 내용으로 새로 쓴다.
- 혼합(`merge`): 기존 내용을 유지하고 추천 내용 중 빠진 것만 표식 블록으로 끝에 더한다. `.gitignore`·`AGENTS.md`·`CLAUDE.md`만 된다.
- 유지(`keep`): 기존 파일을 그대로 둔다.
- 중단(`abort`): 아무것도 쓰지 않고 초기화를 멈춘다.

| 자리 | 충돌 조건 | 허용 처리 |
|---|---|---|
| `.gitignore`·`AGENTS.md`·`CLAUDE.md` | 기존 내용이 생성 내용과 다름(`CLAUDE.md`는 `@AGENTS.md` 한 줄이 아니면) | overwrite·merge·keep·abort |
| 그 밖의 파일(`rules/*.md`·`example.md`) | 기존 내용이 생성 내용과 다름 | overwrite·keep·abort |
| 정본 `skills/wiki-desk` | 실행 중인 스킬과 다른 폴더이고 버전도 다름 | overwrite·keep·abort |
| 링크 자리 — 심볼릭 링크 | 정본이 아닌 곳을 가리킴 | overwrite·keep·abort |
| 링크 자리 — 디렉터리 | 같은 버전 스킬이 아님(같은 버전이면 `unchanged`) | overwrite·keep·abort |
| 링크 자리 — 파일 | 항상 | overwrite·keep·abort |
| 위키 폴더(`__llm-wiki`·`__llm_wiki`) | 있고 `contract.json`이 다름 | keep·abort |

버전은 PY 설치본(`src/cli.py`가 있는 폴더)의 `SKILL.md` `metadata.version`으로 비교한다. TS 설치본·1.1.0 폴더는 버전 불명인 다른 스킬로 보여 overwrite·keep·abort를 묻는다.

- 정본·링크 자리의 덮어쓰기는 그 경로 하나(폴더째·링크·파일)를 지우고 실행 중인 스킬의 사본(정본) 또는 정본 링크로 바꾼다. 그 자리가 실행 중인 스킬 폴더이거나 그 상위이면 `allowed`에 overwrite가 없다(keep·abort).
- 답은 응답 파일의 `conflicts`에 경로 → 처리로 적는다(예: `"conflicts": { "AGENTS.md": "merge", ".gitignore": "keep" }`). 허용 밖 처리는 입력 오류이고, 지금 충돌이 아닌 경로의 키는 무시된다.
- "모두 덮어써"·"기존과 혼합" 같은 일괄 지시는 각 파일의 `allowed` 안에서 그대로 적용한다. 혼합이 허용되지 않는 파일은 따로 다시 묻는다.
- 혼합 결과: `.gitignore`는 기존에 없는 줄만 `# wiki-desk init` … `# /wiki-desk init` 블록에 더한다. `AGENTS.md`는 `<!-- wiki-desk init -->` 블록(규칙 링크와 wiki-desk 절, ⑧=2면 합성 단일 헌장)을 끝에 더하거나, 시작·끝 표식이 제 줄에 정확히 한 쌍이면 그 블록을 바꾼다. 표식 짝이 맞지 않으면(시작만·끝만·여러 쌍·본문에 인용된 표식) 쓰지 않고 그 파일을 `reason`에 '표식 짝 불일치'를 붙인 미정 충돌(`allowed`에 merge 없음)로 다시 낸다. 덮어쓰기·유지·중단 중에서 다시 묻는다. `CLAUDE.md`는 `@AGENTS.md` 줄이 이미 있으면 그대로 두고, 없으면 같은 표식 블록으로 그 한 줄을 더한다. 어느 쪽이었는지 사용자에게 보고한다.
- 같은 응답을 다시 적용하면 변경이 0건이다(표식 블록이 겹치지 않는다).

## 만들어지는 것
- ②: 정본 `skills/wiki-desk/`(없으면 실행 중인 스킬 폴더를 복사)와 하네스 링크 — Claude Code `.claude/skills/wiki-desk`, Codex·agy `.agents/skills/wiki-desk`(상대 링크 `../../skills/wiki-desk`). 링크를 만들 수 없으면 같은 버전 사본(`mode: "copy"`, 업그레이드 때 함께 바꾼다).
- ③④: 문서 루트와 하위 폴더, 폴더마다 그 폴더 문서의 종류를 적은 `example.md`.
- ⑥: `.gitignore`의 `# wiki-desk init` 블록. ⑦: `__llm-wiki/`(계약·receipt·index·log·용어집). 원문 범위는 ⑦에서 고른 폴더다.
- ⑧: 1=`rules/workflow.md`·`rules/docs.md`·`AGENTS.md`·`CLAUDE.md`(`@AGENTS.md`). 2=두 규칙을 합친 `AGENTS.md` 단일 헌장(규칙 사이 링크는 같은 문서 앵커)과 `CLAUDE.md`. 생성 헌장의 실행 명령은 정본 경로 `python3 skills/wiki-desk/src/cli.py`다.
- ①: ①=1이고 루트가 자체 git 저장소가 아니면 `git init`(적용의 첫 쓰기). ①=2·3이고 자체 저장소가 아니면 경고만 한다.

## 적용 뒤 확인
- `python3 <skill-dir>/src/cli.py status`와 `check`(⑦≠3). ⑦=3이면 위키가 없으므로 데이터 명령이 `계약 파일은 정확히 하나여야 한다(__llm-wiki, __llm_wiki): 발견 0개`로 멈추는 것이 정상이다.
- 링크가 정본을 가리키는지(`ls -l .claude/skills .agents/skills`), ⑧=1·2이면 `CLAUDE.md`가 `@AGENTS.md`인지 본다.
- 하네스가 스킬을 읽는지는 새 세션에서 따로 확인한다([hosts.md](hosts.md#인식-확인--cli-성공과-따로-본다)).

## 초기 커밋(끝)
CLI는 어떤 답이든 커밋·스테이징하지 않는다. 1=`git status`로 바뀐 파일을 보이고 사용자 확인 뒤 커밋한다. 2=스테이징만 한다. 3=아무것도 하지 않는다. 4=서술대로 하되 확인을 먼저 받는다. ⑥=1이면 발행 문서와 `__llm-wiki/`는 추적하지 않는다는 점을 함께 알린다.

## 보고
만든 것, 미룬 것(`deferred`), 경고, 충돌 처리, 커밋 여부를 나눠 보고한다. 계획만 본 상태를 적용 완료로 쓰지 않는다.
