// wiki-desk CLI. 사용: node <skill-dir>/src/cli.ts <명령> [옵션]  — 출력은 JSON(stdout)
import { parseArgs } from "node:util";
import { initWiki, syncWiki, queryWiki, readRef, treeOf, checkWiki, statusWiki, guideWiki, removeWiki } from "./commands.ts";
import { initFromAnswers } from "./init.ts";

const USAGE = `명령: init --answers <응답 파일> [--apply] | init --contract <파일> [--apply] | sync [--apply] [--accept-removed P]... [--relocate OLD=NEW]...
      query --terms <질의>... [--limit N] [--with-text] [--type T]... [--role R]... [--status S]... [--include-deprecated] [--since DATE] [--until DATE]
      read <경로:시작-끝> | tree <경로> | check | status | guide [문서유형] | remove [--apply]
공통: --root <프로젝트 루트>(생략 시 현재 디렉터리)`;

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: {
    root: { type: "string" },
    contract: { type: "string" },
    answers: { type: "string" },
    apply: { type: "boolean", default: false },
    terms: { type: "string", multiple: true },
    limit: { type: "string" },
    "with-text": { type: "boolean", default: false },
    type: { type: "string", multiple: true },
    role: { type: "string", multiple: true },
    status: { type: "string", multiple: true },
    "include-deprecated": { type: "boolean", default: false },
    since: { type: "string" },
    until: { type: "string" },
    "accept-removed": { type: "string", multiple: true },
    relocate: { type: "string", multiple: true },
  },
});

const [cmd, arg] = positionals;
const root = values.root ?? process.cwd();
const now = new Date().toISOString();
const need = (v: string | undefined, name: string): string => {
  if (v === undefined || v === "") throw new Error(`${name} 필요\n${USAGE}`);
  return v;
};
const pair = (s: string): [string, string] => {
  const i = s.indexOf("=");
  if (i <= 0 || i === s.length - 1) throw new Error(`--relocate 형식은 OLD=NEW: ${s}`);
  return [s.slice(0, i), s.slice(i + 1)];
};
const limit = values.limit === undefined ? undefined : Number(values.limit);
if (limit !== undefined && !(Number.isInteger(limit) && limit > 0)) throw new Error(`--limit는 양의 정수: ${values.limit}`);

const run: Record<string, () => unknown> = {
  init: () => {
    if (values.answers !== undefined && values.contract !== undefined) throw new Error(`--answers와 --contract는 함께 쓸 수 없다\n${USAGE}`);
    if (values.answers !== undefined) return initFromAnswers(root, need(values.answers, "--answers"), { apply: values.apply, now });
    return initWiki(root, need(values.contract, "--contract 또는 --answers"), { apply: values.apply, now });
  },
  sync: () => syncWiki(root, {
    apply: values.apply, now,
    acceptRemoved: values["accept-removed"] ?? [],
    relocate: (values.relocate ?? []).map(pair),
  }),
  query: () => queryWiki(root, values.terms ?? [], limit, {
    withText: values["with-text"],
    types: values.type,
    roles: values.role,
    statuses: values.status,
    includeDeprecated: values["include-deprecated"],
    since: values.since,
    until: values.until,
    now,
  }),
  read: () => readRef(root, need(arg, "<경로:시작-끝>")),
  tree: () => treeOf(root, need(arg, "<경로>")),
  check: () => checkWiki(root, { now }),
  status: () => statusWiki(root),
  guide: () => guideWiki(root, arg),
  remove: () => removeWiki(root, { apply: values.apply }),
};
const name = need(cmd, "<명령>");
// 상속 속성(toString·constructor 등)이 명령으로 잡히지 않게 자기 키만 허용
if (!Object.hasOwn(run, name)) throw new Error(`알 수 없는 명령: ${name}\n${USAGE}`);
const action = run[name];
const result = action();
// query는 구간 원문을 실어 길다 — 들여쓰기 없이 낸다(Bash 출력 한도·토큰 절약). 나머지 명령은 사람이 읽기 쉽게 들여쓴다
process.stdout.write((cmd === "query" ? JSON.stringify(result) : JSON.stringify(result, null, 2)) + "\n");
// check는 문제가 있으면 exit 1 (기계 판정용). init --answers --apply가 막혀(충돌·중단·적용 보류·git init 실패·적용 실패) 쓰지 못했으면 exit 1
if (cmd === "check" && !(result as { ok: boolean }).ok) process.exitCode = 1;
if (cmd === "init" && values.answers !== undefined && values.apply && (result as { blocked: unknown }).blocked !== null) process.exitCode = 1;
