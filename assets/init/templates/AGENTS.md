# 프로젝트 헌장

이 폴더가 프로젝트 루트다. 상위 폴더의 헌장·스킬·위키는 이 프로젝트에 적용하지 않는다. 스킬은 이 프로젝트 안의 것만 쓴다.

## 규칙

| 규칙 | 파일 | 읽는 시점 |
|---|---|---|
| 작업수행규칙 | [rules/workflow.md](rules/workflow.md) | 작업을 시작하거나 재개할 때 |
| 문서발행규칙 | [rules/docs.md](rules/docs.md) | 문서를 쓰거나 위키에 입고할 때 |

두 파일이 규칙의 정본이다. 이 파일에 옮겨 적지 않는다. 링크가 걸려 있다는 사실만으로 자동으로 읽힌다고 가정하지 않는다.

## 프로젝트 지식 조회 — wiki-desk

- 정본은 `{{skill_dir}}/`다. 하네스별 스킬 폴더(Claude Code `.claude/skills/wiki-desk`, Codex·agy `.agents/skills/wiki-desk`)는 이 정본을 가리킨다.
- 근거 문서는 기억에 기대지 않고 wiki-desk로 근거 구간을 찾아 원문을 직접 읽는다. 명령은 프로젝트 루트에서 한 줄에 하나씩 실행한다.

```bash
{{cli}} query --terms "<질의>" --terms "<동의어>" --with-text --limit 5
{{cli}} read <문서 경로>.md:<시작줄>-<끝줄>
```
