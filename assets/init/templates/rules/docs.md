# 문서발행규칙

이 프로젝트의 문서를 쓰고 위키에 입고하는 규칙이다. 작업 절차는 [작업수행규칙](workflow.md)을 따른다.

## 문서 쓰기

- 새 문서를 쓰기 전에 그 폴더의 `example.md`를 읽고 그 폴더에 두는 문서의 종류를 확인한다.
- 파일명: {{filename_rule}}
- 시각은 절대 표기로 쓴다. 파일명과 본문 근거에 상대 날짜(어제·오늘)를 쓰지 않는다.
- 여러 파일로 된 결과물은 같은 이름 규칙의 폴더 패키지로 낸다.
- 다른 문서를 근거로 삼으면 본문 또는 frontmatter `related_*`에 그 문서의 저장소 상대 전체 경로를 적는다(파일명만·축약 금지).
- `{{docs_root}}/`와 `__llm-wiki/`의 git 추적 범위는 루트 `.gitignore`의 `# wiki-desk init` 블록이 정한다.

## 위키 입고

- 입고 대상과 권위: {{ingest_summary}}
- 문서를 발행한 같은 작업 안에서 wiki-desk `sync`로 계획을 보고 `sync --apply`로 입고한 뒤 `check`가 `ok`인지 확인한다. 명령 위치는 `AGENTS.md`에 있다.
- `__llm-wiki/.cache/`는 기계 파생물이다. 카드·`contract.json`·`glossary.json`·`receipt.json`은 프로젝트 데이터다.
- 검색 점수와 권위 순위는 읽는 순서일 뿐 정답 판정이 아니다. `needs_review`는 파일명 규칙 위반 신호다.
- wiki-desk 명령은 원문을 고치지 않는다. 입고를 자동 실행하는 hook·cron을 두지 않는다.

## 바꾸는 절차

- 새 문서 폴더를 만들거나 이 규칙을 바꾸는 것은 사용자 승인 사항이다.
