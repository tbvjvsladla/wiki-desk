// 무서버 다중 신호 검색(RRF 융합 + 1-hop 그래프 확장 + 시간 근접도). 순수 함수.
import type { LinkIndex } from "./links.ts";
import type { RrfWeights } from "./types.ts";

export const DEFAULT_RRF_K = 60;
export const DEFAULT_RRF_WEIGHTS: RrfWeights = { bm25: 1.0, graph: 0.4, temporal: 0.2 };
export const DEFAULT_RRF_ARM_CAP = 50;
export const DEFAULT_GRAPH_SEED_K = 10;
export const DEFAULT_TEMPORAL_HALF_LIFE_DAYS = 30;

const MS_PER_DAY = 86_400_000;
const GRAPH_DECAY = 0.5;
const EDGE_WEIGHT_REF = 1.0;
const EDGE_WEIGHT_TASK = 0.9;
const EDGE_WEIGHT_CYCLE = 0.7;
const EDGE_WEIGHT_ID_BASE = 0.5;
const SHARED_ID_CAP = 3;

const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const ISO_DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?(Z|[+-]\d{2}:?\d{2})?$/;
const YYMMDDHH_RE = /^(\d{2})(\d{2})(\d{2})(\d{2})$/;

export type RankedDoc = { path: string; score: number };
export type RrfArm = { name: string; weight: number; results: readonly RankedDoc[] };
export type FusedDoc = { path: string; score: number; source_ranks: Record<string, number> };

function isValidCalendarDate(year: number, month: number, day: number): boolean {
  if (month < 1 || month > 12 || day < 1 || day > 31) return false;
  const dt = new Date(Date.UTC(year, month - 1, day));
  return dt.getUTCFullYear() === year && dt.getUTCMonth() === month - 1 && dt.getUTCDate() === day;
}

function parseDateBoundOrNull(input: string, bound: "start" | "end"): number | null {
  const trimmed = input.trim();
  if (trimmed === "") return null;
  const dateOnly = DATE_ONLY_RE.exec(trimmed);
  if (dateOnly !== null) {
    const year = Number(dateOnly[1]);
    const month = Number(dateOnly[2]);
    const day = Number(dateOnly[3]);
    if (!isValidCalendarDate(year, month, day)) return null;
    return bound === "start"
      ? Date.UTC(year, month - 1, day, 0, 0, 0, 0)
      : Date.UTC(year, month - 1, day, 23, 59, 59, 999);
  }
  const iso = ISO_DATETIME_RE.exec(trimmed);
  if (iso === null) return null;
  const year = Number(iso[1]);
  const month = Number(iso[2]);
  const day = Number(iso[3]);
  const hour = Number(iso[4]);
  const minute = Number(iso[5]);
  const second = iso[6] === undefined ? 0 : Number(iso[6]);
  if (!isValidCalendarDate(year, month, day) || hour > 23 || minute > 59 || second > 59) return null;
  const frac = iso[7] === undefined ? "" : `.${iso[7]}`;
  const rawOffset = iso[8] ?? "Z";
  const offset = /^[+-]\d{4}$/.test(rawOffset) ? `${rawOffset.slice(0, 3)}:${rawOffset.slice(3)}` : rawOffset;
  const secStr = String(second).padStart(2, "0");
  const normalized = `${iso[1]}-${iso[2]}-${iso[3]}T${iso[4]}:${iso[5]}:${secStr}${frac}${offset}`;
  const ms = Date.parse(normalized);
  return Number.isFinite(ms) ? ms : null;
}

/** 날짜/시각 경계 문자열을 UTC epoch ms로 파싱. 유효하지 않은 형식·달력 날짜는 throw. */
export function parseDateBound(input: string, bound: "start" | "end"): number {
  const ms = parseDateBoundOrNull(input, bound);
  if (ms === null) throw new Error(`유효하지 않은 날짜/시각: ${input}`);
  return ms;
}

function parseMetaTimestamp(value: unknown): number | null {
  if (value instanceof Date) {
    const ms = value.getTime();
    return Number.isFinite(ms) ? ms : null;
  }
  if (typeof value === "string") return parseDateBoundOrNull(value, "start");
  return null;
}

function parseYymmddhh(yymmddhh: string | null): number | null {
  if (yymmddhh === null) return null;
  const m = YYMMDDHH_RE.exec(yymmddhh);
  if (m === null) return null;
  const year = 2000 + Number(m[1]);
  const month = Number(m[2]);
  const day = Number(m[3]);
  const hour = Number(m[4]);
  if (!isValidCalendarDate(year, month, day) || hour > 23) return null;
  return Date.UTC(year, month - 1, day, hour, 0, 0, 0);
}

/** 문서 타임스탬프 추출. 우선순위: updated → created → 파일명 yymmddhh. 모두 없으면 null. */
export function extractDocTimestamp(
  sourceMeta: Record<string, unknown>,
  sourceMetaUnknown: Record<string, unknown>,
  yymmddhh: string | null,
): number | null {
  const lookup = (key: string): unknown => {
    if (Object.hasOwn(sourceMeta, key)) return sourceMeta[key];
    if (Object.hasOwn(sourceMetaUnknown, key)) return sourceMetaUnknown[key];
    return undefined;
  };
  for (const key of ["updated", "created"]) {
    const ms = parseMetaTimestamp(lookup(key));
    if (ms !== null) return ms;
  }
  return parseYymmddhh(yymmddhh);
}

/** 융합 전 arm별 후보 상한 절단(cap <= 0이면 원본 사본 반환). */
export function capPerSource<T>(items: readonly T[], cap: number): T[] {
  return cap <= 0 ? [...items] : items.slice(0, cap);
}

function sortRanked(entries: Iterable<[string, number]>): RankedDoc[] {
  return [...entries]
    .map(([path, score]) => ({ path, score }))
    .sort((a, b) => b.score - a.score || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
}

/**
 * 1-hop 링크 확장 arm(Spreading Activation).
 * 시드 자신에게 w_seed(u)를 보존하고 1-hop 이웃에 decay * w_seed(u) * edgeWeight를 전파한다.
 */
export function graphExpandArm(
  links: LinkIndex,
  bm25: readonly RankedDoc[],
  allowed: ReadonlySet<string>,
  searchTokens: readonly string[],
  seedK = DEFAULT_GRAPH_SEED_K,
  cap = DEFAULT_RRF_ARM_CAP,
): RankedDoc[] {
  const seeds = bm25.slice(0, Math.max(0, seedK));
  if (seeds.length === 0) return [];
  const scores = new Map<string, number>();
  const addScore = (p: string, delta: number): void => {
    scores.set(p, (scores.get(p) ?? 0) + delta);
  };
  const asked = new Set(searchTokens);
  for (const [i, seed] of seeds.entries()) {
    const u = seed.path;
    const wSeed = 1 / (1 + Math.log2(i + 1));
    if (allowed.has(u)) addScore(u, wSeed);

    const refNeighbors = new Set<string>([...(links.refsOut.get(u) ?? []), ...(links.refsIn.get(u) ?? [])]);
    for (const v of refNeighbors) {
      if (v !== u && allowed.has(v)) addScore(v, GRAPH_DECAY * wSeed * EDGE_WEIGHT_REF);
    }

    const tid = links.docTask.get(u);
    if (tid !== undefined) {
      for (const v of links.taskDocs.get(tid) ?? []) {
        if (v !== u && allowed.has(v)) addScore(v, GRAPH_DECAY * wSeed * EDGE_WEIGHT_TASK);
      }
    }

    const cycleNeighbors = new Set<string>();
    for (const c of links.docCycles.get(u) ?? []) {
      for (const v of links.cycleDocs.get(c) ?? []) {
        if (v !== u && allowed.has(v)) cycleNeighbors.add(v);
      }
    }
    for (const v of cycleNeighbors) addScore(v, GRAPH_DECAY * wSeed * EDGE_WEIGHT_CYCLE);

    const own = links.ids.get(u);
    if (own !== undefined) {
      const usable = [...own].filter((t) => links.idDocs.has(t));
      const askedIds = usable.filter((t) => asked.has(t));
      const useIds = askedIds.length > 0 ? askedIds : usable;
      const sharedCounts = new Map<string, number>();
      for (const t of useIds) {
        for (const v of links.idDocs.get(t) ?? []) {
          if (v !== u && allowed.has(v)) sharedCounts.set(v, (sharedCounts.get(v) ?? 0) + 1);
        }
      }
      for (const [v, count] of sharedCounts) {
        const edgeWeight = (EDGE_WEIGHT_ID_BASE * Math.min(count, SHARED_ID_CAP)) / SHARED_ID_CAP;
        addScore(v, GRAPH_DECAY * wSeed * edgeWeight);
      }
    }
  }
  return capPerSource(sortRanked(scores), cap);
}

/** 시간 근접도 지수 감쇠 arm. 후보 풀(BM25 ∪ Graph) 내에서만 점수화해 무관한 최신 문서 유입을 막는다. */
export function temporalArm(
  candidatePaths: Iterable<string>,
  timestamps: ReadonlyMap<string, number | null>,
  refMs: number,
  halfLifeDays = DEFAULT_TEMPORAL_HALF_LIFE_DAYS,
  cap = DEFAULT_RRF_ARM_CAP,
): RankedDoc[] {
  const decayScale = Math.LN2 / (halfLifeDays * MS_PER_DAY);
  const scored: [string, number][] = [];
  for (const p of new Set(candidatePaths)) {
    const docMs = timestamps.get(p);
    if (docMs === undefined || docMs === null) continue;
    const score = Math.exp(-Math.abs(docMs - refMs) * decayScale);
    scored.push([p, score]);
  }
  return capPerSource(sortRanked(scored), cap);
}

/** Reciprocal Rank Fusion: score(d) = Σ arm.weight * (1 / (k + rank_arm(d))). */
export function reciprocalRankFusion(arms: readonly RrfArm[], k = DEFAULT_RRF_K): FusedDoc[] {
  const totals = new Map<string, { score: number; source_ranks: Record<string, number> }>();
  for (const arm of arms) {
    if (arm.weight <= 0) continue;
    for (const [i, item] of arm.results.entries()) {
      const rank = i + 1;
      const contrib = arm.weight * (1 / (k + rank));
      const prev = totals.get(item.path);
      if (prev === undefined) {
        totals.set(item.path, { score: contrib, source_ranks: { [arm.name]: rank } });
      } else {
        prev.score += contrib;
        prev.source_ranks[arm.name] = rank;
      }
    }
  }
  return [...totals]
    .map(([path, entry]) => ({ path, score: entry.score, source_ranks: entry.source_ranks }))
    .sort((a, b) => b.score - a.score || (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
}
