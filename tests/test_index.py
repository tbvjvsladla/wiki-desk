import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fs_safety import sha256  # noqa: E402
from index import (  # noqa: E402
    FIELDS,
    INDEX_FORMAT_VERSION,
    build_index,
    load_or_rebuild,
    score_query,
    serialize_index,
    term_weights,
)
from jscompat import stringify  # noqa: E402
from tokenize_ import query_tokens  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

CFG = {
    "bm25_k1": 1.2,
    "bm25_b": 0.75,
    "field_boost": {"title": 3, "heading": 2, "meta": 1.5, "body": 1},
    "authority_weight": 0.1,
    "span_max_lines": 8,
    "result_limit": 10,
    "spans_per_result": 2,
    "match_lines_max": 10,
    "related_max": 5,
    "span_group_coverage": False,
}


def sq(index, groups, cfg):
    """호출자(commands) 경로 재현: term group → 토큰 → idf 가중치 1회 계산 → 점수"""
    return score_query(index, term_weights(index, query_tokens(groups)), cfg)


def doc(path, body, **extra):
    lines = ["---", "type: devlog", "---", *body.split("\n")]
    return {"path": path, "sha256": sha256(f"{path}\n{body}"), "title": "", "metaText": "", "lines": lines,
            "bodyStartLine": 4, "authorityRank": 0, **extra}


CORPUS = [
    doc("a.md", "# 임베딩 차원\ngemini-embedding-2의 출력 차원은 3072다.\n\n무관한 문단", title="임베딩 설정"),
    doc("b.md", "# 멀티턴\nmulti-turn 이력은 checkpointer로 관리한다.\n\nagent_config.yaml의 multi_turn 키"),
    doc("c.md", "# 기타\n서빙 포트와 프로필 목록\n\n```yaml\nport: 8000\n```"),
    doc("d.md", "# 차원 축소\nPCA로 차원을 줄인다", metaText="paper 임베딩"),
]
CORPUS_PATHS = [d["path"] for d in CORPUS]


class BuildIndexTest(unittest.TestCase):
    def test_field_lengths_skip_frontmatter(self):
        """buildIndex: 필드별 길이·평균, frontmatter 줄은 색인 제외"""
        idx = build_index(CORPUS)
        self.assertEqual(list(FIELDS), ["title", "heading", "meta", "body"])
        self.assertEqual(len(idx["docs"]), 4)
        self.assertNotIn("devlog", idx["postings"])  # frontmatter 값은 metaText로만 들어온다
        a = idx["docs"][0]
        self.assertEqual(a["lens"][0], 3)  # "임베딩 설정" → 임베·베딩·설정
        self.assertTrue(all(v >= 0 for v in idx["avgLens"]))
        p = idx["postings"]["차원"]
        self.assertEqual(sorted(x["doc"] for x in p), [0, 3])
        self.assertEqual(next(x for x in p if x["doc"] == 0)["tf"], [0, 1, 0, 1])  # heading 1 + body 1

    def test_duplicate_path_raises(self):
        """buildIndex: 경로 중복은 throw"""
        with self.assertRaisesRegex(WikiDeskError, r"색인 입력 경로 중복: a.md"):
            build_index([doc("a.md", "x"), doc("a.md", "y")])


class ScoreQueryTest(unittest.TestCase):
    def test_relevant_first_unrelated_excluded(self):
        """scoreQuery: 관련 문서 상위, 무관 문서 제외"""
        idx = build_index(CORPUS)
        r = sq(idx, ["임베딩 차원"], CFG)
        self.assertEqual(r[0]["path"], "a.md")
        self.assertEqual(sorted(x["path"] for x in r), ["a.md", "d.md"])
        self.assertTrue(all(x["score"] > 0 for x in r))

    def test_identifier_exact_match(self):
        """scoreQuery: 식별자 원형 질의가 정확 일치 문서를 잡는다"""
        idx = build_index(CORPUS)
        self.assertEqual(sq(idx, ["agent_config.yaml"], CFG)[0]["path"], "b.md")
        self.assertEqual(sq(idx, ["gemini-embedding-2"], CFG)[0]["path"], "a.md")

    def test_groups_or(self):
        """scoreQuery: 그룹 OR — 각 그룹이 다른 문서를 잡으면 둘 다 나온다"""
        idx = build_index(CORPUS)
        paths = sorted(x["path"] for x in sq(idx, ["checkpointer", "PCA"], CFG))
        self.assertEqual(paths, ["b.md", "d.md"])

    def test_duplicate_tokens_counted_once(self):
        """scoreQuery: 그룹 간 중복 토큰은 한 번만 센다"""
        idx = build_index(CORPUS)
        once = sq(idx, ["checkpointer"], CFG)
        twice = sq(idx, ["checkpointer", "checkpointer", "CHECKPOINTER"], CFG)
        self.assertEqual(twice, once)

    def test_field_boost_applies(self):
        """scoreQuery: field_boost가 점수에 반영된다(title 부스트)"""
        idx = build_index(CORPUS)
        base = sq(idx, ["설정"], CFG)[0]
        boosted = sq(idx, ["설정"], {**CFG, "field_boost": {**CFG["field_boost"], "title": 6}})[0]
        self.assertEqual(base["path"], "a.md")
        self.assertLess(abs(boosted["score"] - 2 * base["score"]), 1e-9)

    def test_authority_bonus_on_matches_only(self):
        """scoreQuery: authority 가산은 매칭 문서에만, 동점 정렬 반영"""
        docs = [doc("x.md", "공통 단어"), doc("y.md", "공통 단어", authorityRank=3), doc("z.md", "무관", authorityRank=9)]
        idx = build_index(docs)
        r = sq(idx, ["공통"], CFG)
        self.assertEqual([x["path"] for x in r], ["y.md", "x.md"])
        self.assertLess(abs(r[0]["score"] - r[1]["score"] - 3 * CFG["authority_weight"]), 1e-9)

    def test_ties_by_path_no_limit(self):
        """scoreQuery: 동점은 경로 오름차순, result_limit으로 자르지 않는다(자르기는 호출자 몫)"""
        docs = [doc(f"{n}.md", "같은 내용") for n in ["c", "a", "b"]]
        idx = build_index(docs)
        self.assertEqual([x["path"] for x in sq(idx, ["같은"], CFG)], ["a.md", "b.md", "c.md"])
        self.assertEqual(len(sq(idx, ["같은"], {**CFG, "result_limit": 1})), 3)

    def test_uses_weight_map_as_given(self):
        """scoreQuery: 가중치 맵을 그대로 쓴다(빈 맵 → 빈 배열, 가중치 배수 → 점수 배수)"""
        idx = build_index(CORPUS)
        self.assertEqual(score_query(idx, {}, CFG), [])
        w = term_weights(idx, ["checkpointer"])
        doubled = {t: 2 * v for t, v in w.items()}
        once = score_query(idx, w, {**CFG, "authority_weight": 0})[0]
        twice = score_query(idx, doubled, {**CFG, "authority_weight": 0})[0]
        self.assertEqual(once["path"], "b.md")
        self.assertLess(abs(twice["score"] - 2 * once["score"]), 1e-9)

    def test_no_match_empty_query_empty_index(self):
        """scoreQuery: 매칭 없음·빈 질의·빈 색인 → 빈 배열"""
        idx = build_index(CORPUS)
        self.assertEqual(sq(idx, ["존재하지않는토큰zzz"], CFG), [])
        self.assertEqual(sq(idx, [], CFG), [])
        self.assertEqual(sq(build_index([]), ["차원"], CFG), [])


class TermWeightsTest(unittest.TestCase):
    def test_rare_tokens_weigh_more(self):
        """termWeights: 희소 토큰일수록 idf가 크고, 미색인 토큰은 빠진다"""
        idx = build_index(CORPUS)
        w = term_weights(idx, ["차원", "checkpointer", "없는토큰"])
        self.assertNotIn("없는토큰", w)
        self.assertGreater(w["checkpointer"], w["차원"])


class LoadOrRebuildTest(unittest.TestCase):
    def test_no_cache_rebuilds_all(self):
        """loadOrRebuild: 캐시 없음 → 전량 rebuilt, 캐시 결과는 전량 빌드와 같은 점수"""
        first = load_or_rebuild(None, CORPUS)
        self.assertEqual(first["rebuilt"], CORPUS_PATHS)
        again = load_or_rebuild(first["json"], CORPUS)
        self.assertEqual(again["rebuilt"], [])
        self.assertEqual(again["json"], first["json"])
        self.assertEqual(sq(again["index"], ["임베딩 차원"], CFG), sq(build_index(CORPUS), ["임베딩 차원"], CFG))

    def test_incremental_rebuild(self):
        """loadOrRebuild: 변경·신규만 재색인, 삭제 문서 제거, 통계 재계산"""
        cached = load_or_rebuild(None, CORPUS)["json"]
        changed = doc("b.md", "# 멀티턴\nPCA 언급 추가")
        added = doc("e.md", "PCA 새 문서")
        nxt = [CORPUS[0], changed, CORPUS[3], added]  # c.md 삭제
        r = load_or_rebuild(cached, nxt)
        self.assertEqual(r["rebuilt"], ["b.md", "e.md"])
        self.assertEqual([d["path"] for d in r["index"]["docs"]], ["a.md", "b.md", "d.md", "e.md"])
        self.assertNotIn("8000", r["index"]["postings"])
        self.assertEqual(sq(r["index"], ["PCA"], CFG), sq(build_index(nxt), ["PCA"], CFG))

    def test_same_sha_takes_new_title_meta_authority(self):
        """loadOrRebuild: sha 동일해도 title·meta·authority는 새 값으로 반영"""
        cached = load_or_rebuild(None, CORPUS)["json"]
        retitled = [{**d, "title": "포트 안내", "authorityRank": 5} if d["path"] == "c.md" else d for d in CORPUS]
        r = load_or_rebuild(cached, retitled)
        self.assertEqual(r["rebuilt"], [])
        c = next(d for d in r["index"]["docs"] if d["path"] == "c.md")
        self.assertEqual(c["authorityRank"], 5)
        self.assertEqual(sq(r["index"], ["안내"], CFG)[0]["path"], "c.md")

    def test_cache_reset_null_when_fine(self):
        """loadOrRebuild: 정상 캐시·캐시 없음은 cacheReset=null"""
        first = load_or_rebuild(None, CORPUS)
        self.assertIsNone(first["cacheReset"])
        self.assertIsNone(load_or_rebuild(first["json"], CORPUS)["cacheReset"])

    def test_version_mismatch_or_broken_json(self):
        """loadOrRebuild: 포맷 버전 불일치·깨진 JSON → 전량 재색인 + 사유 표면화(throw 아님)"""
        fresh = load_or_rebuild(None, CORPUS)["json"]
        stale = load_or_rebuild(stringify({"v": INDEX_FORMAT_VERSION + 1, "docs": []}), CORPUS)
        self.assertEqual(stale["rebuilt"], CORPUS_PATHS)
        self.assertRegex(stale["cacheReset"], r"버전")
        self.assertEqual(stale["json"], fresh)
        broken = load_or_rebuild("{not json", CORPUS)
        self.assertEqual(broken["rebuilt"], CORPUS_PATHS)
        self.assertRegex(broken["cacheReset"], r"JSON")
        self.assertEqual(broken["json"], fresh)

    def test_cache_shape_violations(self):
        """loadOrRebuild: 캐시 형태 위반은 전량 재색인하고 사유에 위치를 담는다 (TDA-8, sfh-10)"""
        good = json.loads(load_or_rebuild(None, CORPUS)["json"])
        fresh = load_or_rebuild(None, CORPUS)
        for top in ["[]", "null", "7"]:
            reset = load_or_rebuild(top, CORPUS)["cacheReset"]
            self.assertRegex(reset if reset is not None else "", r"객체", top)
        cases = [
            (r"docs", lambda f: f.__setitem__("docs", {})),
            (r"docs\[0\]", lambda f: f["docs"].__setitem__(0, None)),
            (r"docs\[0\]\.p", lambda f: f["docs"][0].__setitem__("p", 7)),
            (r"docs\[1\]\.h", lambda f: f["docs"][1].__setitem__("h", "abc")),
            (r"docs\[1\]\.h", lambda f: f["docs"][1].__setitem__("h", "G" * 64)),
            (r"docs\[0\]\.l", lambda f: f["docs"][0].__setitem__("l", [1])),
            (r"docs\[0\]\.l", lambda f: f["docs"][0].__setitem__("l", [-1, 2])),
            (r"docs\[0\]\.l", lambda f: f["docs"][0].__setitem__("l", [1.5, 2])),
            (r"docs\[0\]\.t", lambda f: f["docs"][0].__setitem__("t", [{}])),
            (r"docs\[0\]\.t", lambda f: f["docs"][0].__setitem__("t", [{"a": -1}, {}])),
            (r"docs\[0\]\.t", lambda f: f["docs"][0].__setitem__("t", [{"a": "1"}, {}])),
            (r"docs\[0\]\.t", lambda f: f["docs"][0].__setitem__("t", [[], {}])),
            (r"docs\[0\]\.l", lambda f: f["docs"][0].__setitem__("l", [f["docs"][0]["l"][0] + 1, f["docs"][0]["l"][1]])),
            (r"docs\[1\]\.p.*중복", lambda f: f["docs"][1].__setitem__("p", f["docs"][0]["p"])),
        ]
        for why, mutate in cases:
            with self.subTest(why=why):
                file = copy.deepcopy(good)
                mutate(file)
                r = load_or_rebuild(stringify(file), CORPUS)
                self.assertRegex(r["cacheReset"] if r["cacheReset"] is not None else "", why, why)
                self.assertEqual(r["rebuilt"], CORPUS_PATHS, why)
                self.assertEqual(r["json"], fresh["json"], why)

    def test_empty_corpus_reset_reserializes(self):
        """loadOrRebuild: 빈 코퍼스라도 캐시 리셋이면 새로 직렬화한다"""
        r = load_or_rebuild(stringify({"v": INDEX_FORMAT_VERSION + 1, "docs": []}), [])
        self.assertIsNotNone(r["cacheReset"])
        self.assertEqual(r["json"], serialize_index(build_index([])))

    def test_unchanged_returns_cached_json(self):
        """loadOrRebuild: 변경 없으면 캐시 JSON을 그대로 반환, 삭제가 있으면 다시 직렬화"""
        first = load_or_rebuild(None, CORPUS)
        again = load_or_rebuild(first["json"], CORPUS)
        self.assertEqual(len(again["rebuilt"]), 0)
        self.assertEqual(again["json"], first["json"])
        fewer = load_or_rebuild(first["json"], CORPUS[1:])
        self.assertEqual(len(fewer["rebuilt"]), 0)
        self.assertNotEqual(fewer["json"], first["json"])
        self.assertEqual(len(json.loads(fewer["json"])["docs"]), len(CORPUS) - 1)


class SerializeIndexTest(unittest.TestCase):
    def test_compact_without_title_meta(self):
        """serializeIndex: 압축 JSON(공백 없음)이며 title·meta는 담지 않는다"""
        out = serialize_index(build_index(CORPUS))
        self.assertNotIn("\n", out)
        self.assertNotIn("설정", out)  # a.md title 전용 토큰
        self.assertEqual(json.loads(out)["v"], INDEX_FORMAT_VERSION)


if __name__ == "__main__":
    unittest.main()
