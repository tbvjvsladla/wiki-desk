import { describe, test } from "node:test";
import assert from "node:assert/strict";
import { buildLinkIndex, type LinkDoc } from "../src/links.ts";
import {
  DEFAULT_RRF_K,
  capPerSource,
  extractDocTimestamp,
  graphExpandArm,
  parseDateBound,
  reciprocalRankFusion,
  temporalArm,
} from "../src/recall.ts";

describe("capPerSource", () => {
  test("양수 cap이면 상위 cap개로 자르고, 0 이하면 원본 전체를 유지한다", () => {
    const items = [1, 2, 3, 4, 5];
    assert.deepEqual(capPerSource(items, 2), [1, 2]);
    assert.deepEqual(capPerSource(items, 0), [1, 2, 3, 4, 5]);
    assert.deepEqual(capPerSource(items, -3), [1, 2, 3, 4, 5]);
    assert.notEqual(capPerSource(items, 0), items);
  });
});

describe("reciprocalRankFusion", () => {
  test("가중 RRF 점수를 합산하고 source_ranks를 기록하며 동점은 경로 오름차순으로 정렬한다", () => {
    const fused = reciprocalRankFusion([
      { name: "bm25", weight: 1.0, results: [{ path: "b.md", score: 10 }, { path: "a.md", score: 8 }] },
      { name: "graph", weight: 0.5, results: [{ path: "a.md", score: 2 }, { path: "c.md", score: 1 }] },
      { name: "ignored", weight: 0, results: [{ path: "c.md", score: 99 }] },
    ], DEFAULT_RRF_K);

    const byPath = new Map(fused.map((d) => [d.path, d]));
    assert.ok(Math.abs(byPath.get("a.md")!.score - (1 / 62 + 0.5 / 61)) < 1e-12);
    assert.ok(Math.abs(byPath.get("b.md")!.score - (1 / 61)) < 1e-12);
    assert.ok(Math.abs(byPath.get("c.md")!.score - (0.5 / 62)) < 1e-12);
    assert.deepEqual(byPath.get("a.md")!.source_ranks, { bm25: 2, graph: 1 });
    assert.deepEqual(byPath.get("c.md")!.source_ranks, { graph: 2 });
    assert.deepEqual(fused.map((d) => d.path), ["a.md", "b.md", "c.md"]);
  });

  test("동점 문서는 경로 오름차순으로 결정론 정렬한다", () => {
    const fused = reciprocalRankFusion([
      { name: "arm1", weight: 1, results: [{ path: "z.md", score: 1 }] },
      { name: "arm2", weight: 1, results: [{ path: "a.md", score: 1 }] },
    ], 60);
    assert.deepEqual(fused.map((d) => d.path), ["a.md", "z.md"]);
  });
});

describe("graphExpandArm", () => {
  const mk = (
    path: string,
    lines: string[],
    extra?: { taskId?: string | null; relatedRefs?: string[] },
  ): LinkDoc => ({
    path,
    date: null,
    title: path,
    lines,
    taskId: extra?.taskId,
    relatedRefs: extra?.relatedRefs,
  });

  test("시드 자가 보존으로 1위 역전을 방지하고 1-hop 이웃(refs·task_id·cycle·식별자)을 확장한다", () => {
    const docs: LinkDoc[] = [
      mk("docs/plan/plan_26100101_시드.md", ["`persist_dir` 설정", "ouroboros_seed_id: seed_111122223333"], {
        taskId: "task-42",
        relatedRefs: ["docs/devlog/devlog_26100105_관련.md"],
      }),
      mk("docs/devlog/devlog_26100102_태스크.md", ["직접 토큰 없음"], { taskId: "task-42" }),
      mk("docs/devlog/devlog_26100103_사이클.md", ["seed_111122223333 기반"]),
      mk("docs/devlog/devlog_26100104_식별자.md", ["persist_dir 후속 변경"]),
      mk("docs/devlog/devlog_26100105_관련.md", ["메타 참조 대상"]),
      mk("docs/devlog/devlog_26100106_제외.md", ["plan_26100101 참조"], { taskId: "task-42" }),
    ];
    const links = buildLinkIndex(docs);
    const allowed = new Set(docs.map((d) => d.path).filter((p) => !p.includes("제외")));
    const bm25 = [{ path: "docs/plan/plan_26100101_시드.md", score: 12 }];

    const out = graphExpandArm(links, bm25, allowed, ["persist_dir"], 10, 50);
    const paths = out.map((x) => x.path);
    assert.equal(paths[0], "docs/plan/plan_26100101_시드.md");
    assert.ok(paths.includes("docs/devlog/devlog_26100105_관련.md"));
    assert.ok(paths.includes("docs/devlog/devlog_26100102_태스크.md"));
    assert.ok(paths.includes("docs/devlog/devlog_26100103_사이클.md"));
    assert.ok(paths.includes("docs/devlog/devlog_26100104_식별자.md"));
    assert.equal(paths.includes("docs/devlog/devlog_26100106_제외.md"), false);

    // 엣지 가중치 순서: related_ref(1.0) > same_task(0.9) > same_cycle(0.7) > shared_id(0.5/3)
    const rankOf = (p: string): number => paths.indexOf(p);
    assert.ok(rankOf("docs/devlog/devlog_26100105_관련.md") < rankOf("docs/devlog/devlog_26100102_태스크.md"));
    assert.ok(rankOf("docs/devlog/devlog_26100102_태스크.md") < rankOf("docs/devlog/devlog_26100103_사이클.md"));
    assert.ok(rankOf("docs/devlog/devlog_26100103_사이클.md") < rankOf("docs/devlog/devlog_26100104_식별자.md"));
  });
});

describe("parseDateBound · extractDocTimestamp", () => {
  test("YYYY-MM-DD start/end 경계와 ISO 8601 datetime을 UTC epoch ms로 파싱한다", () => {
    assert.equal(parseDateBound("2026-10-01", "start"), Date.UTC(2026, 9, 1, 0, 0, 0, 0));
    assert.equal(parseDateBound("2026-10-01", "end"), Date.UTC(2026, 9, 1, 23, 59, 59, 999));
    assert.equal(parseDateBound("2026-10-01T12:30:00", "start"), Date.UTC(2026, 9, 1, 12, 30, 0, 0));
    assert.equal(parseDateBound("2026-10-01T21:30:00+09:00", "start"), Date.UTC(2026, 9, 1, 12, 30, 0, 0));
  });

  test("유효하지 않은 달력 날짜나 형식을 거부한다", () => {
    for (const bad of ["", "2026-02-30", "2026-13-01", "2026-10-01T25:00:00Z", "not-a-date"]) {
      assert.throws(() => parseDateBound(bad, "start"), /유효하지 않은/, bad);
    }
  });

  test("extractDocTimestamp는 updated → created → yymmddhh 순으로 폴백한다", () => {
    assert.equal(
      extractDocTimestamp({ updated: "2026-10-05", created: "2026-10-01" }, {}, "26090100"),
      Date.UTC(2026, 9, 5, 0, 0, 0, 0),
    );
    assert.equal(
      extractDocTimestamp({ updated: "2026-02-30" }, { created: "2026-10-02T03:00:00Z" }, "26090100"),
      Date.UTC(2026, 9, 2, 3, 0, 0, 0),
    );
    assert.equal(
      extractDocTimestamp({}, {}, "26100314"),
      Date.UTC(2026, 9, 3, 14, 0, 0, 0),
    );
    assert.equal(extractDocTimestamp({}, {}, null), null);
  });
});

describe("temporalArm", () => {
  test("기준 시각에 가까울수록 높은 지수 감쇠 점수를 주고 null 타임스탬프는 제외한다", () => {
    const timestamps = new Map<string, number | null>([
      ["old.md", Date.UTC(2026, 8, 1)],
      ["mid.md", Date.UTC(2026, 9, 15)],
      ["new.md", Date.UTC(2026, 9, 30)],
      ["none.md", null],
    ]);
    const refNow = Date.UTC(2026, 9, 31);
    const byRecency = temporalArm(["old.md", "mid.md", "new.md", "none.md"], timestamps, refNow, 30, 50);
    assert.deepEqual(byRecency.map((x) => x.path), ["new.md", "mid.md", "old.md"]);

    // 반감기 30일: 30일 차이는 점수 0.5
    const refExact = Date.UTC(2026, 9, 31);
    const thirtyDaysAgo = refExact - 30 * 86_400_000;
    const half = temporalArm(["d.md"], new Map([["d.md", thirtyDaysAgo]]), refExact, 30, 50);
    assert.ok(Math.abs(half[0]!.score - 0.5) < 1e-12);

    // 구간 중앙값 근접도
    const midRef = (Date.UTC(2026, 9, 1) + Date.UTC(2026, 9, 31)) / 2;
    const byWindow = temporalArm(["old.md", "mid.md", "new.md"], timestamps, midRef, 30, 2);
    assert.deepEqual(byWindow.map((x) => x.path), ["mid.md", "new.md"]);
  });
});
