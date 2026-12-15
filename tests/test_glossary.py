import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from glossary import DEFAULT_GLOSSARY, expand_terms, extract_pairs, filter_common, filter_unambiguous, parse_glossary  # noqa: E402
from jscompat import stringify  # noqa: E402
from types_ import WikiDeskError  # noqa: E402


def lines(text):
    return text.split("\n")


class GlossaryTest(unittest.TestCase):
    def test_parse_schema_v1(self):
        """parseGlossary: 스키마 v1을 읽는다"""
        g = parse_glossary(stringify({"schema_version": 1, "auto_extract": True, "manual": [["토크나이저", "tokenizer"]]}))
        self.assertEqual(g, {"auto_extract": True, "manual": [["토크나이저", "tokenizer"]]})

    def test_parse_rejects_bad_shapes(self):
        """parseGlossary: 형식 오류는 한국어 메시지로 거부"""
        bad = [
            "not json",
            stringify([]),
            stringify({"auto_extract": True, "manual": []}),
            stringify({"schema_version": 2, "auto_extract": True, "manual": []}),
            stringify({"schema_version": 1, "auto_extract": "yes", "manual": []}),
            stringify({"schema_version": 1, "auto_extract": True, "manual": [["하나만"]]}),
            stringify({"schema_version": 1, "auto_extract": True, "manual": [["가나", " "]]}),
            stringify({"schema_version": 1, "auto_extract": True, "manual": [["가나", 3]]}),
            stringify({"schema_version": 1, "auto_extract": True, "manual": [], "extra": 1}),
        ]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaisesRegex(WikiDeskError, "glossary"):
                    parse_glossary(text)

    def test_extract_ko_en_pairs(self):
        """extractPairs: 한글 표기(English) 쌍"""
        self.assertEqual(extract_pairs(lines("토크나이저(tokenizer)는 bigram을 쓴다."), 1), [["토크나이저", "tokenizer"]])
        self.assertEqual(extract_pairs(lines("저장 매체는 체크포인터(checkpointer)다"), 1), [["체크포인터", "checkpointer"]])

    def test_extract_en_ko_pairs(self):
        """extractPairs: English(한글 표기) 쌍"""
        self.assertEqual(extract_pairs(lines("reranker(재순위기)를 붙인다"), 1), [["reranker", "재순위기"]])
        self.assertEqual(extract_pairs(lines("query_mode_surface(질의 표면)"), 1), [["query_mode_surface", "질의 표면"]])

    def test_extract_ignores_short_mixed_fence_frontmatter(self):
        """extractPairs: 짧거나 섞인 괄호·펜스 코드·frontmatter는 무시"""
        self.assertEqual(extract_pairs(lines("함수(f)와 표(참고)와 값(3)"), 1), [])
        self.assertEqual(extract_pairs(lines("설명(see docs, v2)"), 1), [])
        self.assertEqual(extract_pairs(lines("```\n토크나이저(tokenizer)\n```"), 1), [])
        self.assertEqual(extract_pairs(lines("---\ntitle: 토크나이저(tokenizer)\n---\n본문"), 4), [])

    def test_extract_ignores_examples_versions_paths(self):
        """extractPairs: 괄호 안이 예시·버전·경로(숫자·'/'·'.' 포함)면 번역어가 아니므로 무시"""
        self.assertEqual(extract_pairs(lines("모델(Qwen3-4B)과 서빙(Phase 4)과 응답(gpt-5.6-terra)과 문서(ai.google.dev/docs)"), 1), [])
        self.assertEqual(extract_pairs(lines("Phase4(서빙)"), 1), [])

    def test_filter_unambiguous(self):
        """filterUnambiguous: 한 표기가 여러 상대와 짝지어진 쌍은 버리고, 같은 쌍은 합친다"""
        pairs = [["모델", "model"], ["모델", "LLM"], ["토크나이저", "tokenizer"], ["토크나이저", "Tokenizer"], ["reranker", "재순위기"]]
        self.assertEqual(filter_unambiguous(pairs), [["토크나이저", "tokenizer"], ["reranker", "재순위기"]])

    def test_extract_same_pair_once(self):
        """extractPairs: 같은 쌍은 한 번만"""
        self.assertEqual(extract_pairs(lines("토크나이저(tokenizer)\n다시 토크나이저(Tokenizer)"), 1), [["토크나이저", "tokenizer"]])

    def test_expand_adds_other_spelling(self):
        """expandTerms: 묶음의 한 표기가 질의에 있으면 다른 표기를 추가 그룹으로"""
        r = expand_terms(["tokenizer 설정"], [["토크나이저", "tokenizer"]])
        self.assertEqual(r, {"groups": ["tokenizer 설정", "토크나이저"], "added": ["토크나이저"]})

    def test_expand_no_match_or_present(self):
        """expandTerms: 일치하지 않으면 그대로, 이미 있는 표기는 중복 추가하지 않는다"""
        self.assertEqual(expand_terms(["멀티턴"], [["토크나이저", "tokenizer"]]), {"groups": ["멀티턴"], "added": []})
        self.assertEqual(
            expand_terms(["토크나이저", "tokenizer"], [["토크나이저", "tokenizer"]]),
            {"groups": ["토크나이저", "tokenizer"], "added": []},
        )

    def test_expand_token_level_match(self):
        """expandTerms: 토큰 단위 일치(부분 문자열 우연 일치는 확장하지 않음)"""
        self.assertEqual(expand_terms(["rapid 처리"], [["에이피아이", "api"]])["added"], [])
        self.assertEqual(expand_terms(["API 키"], [["에이피아이", "api"]])["added"], ["에이피아이"])

    # P4d: 예시 괄호(일반어(식별자)) 걸러내기 — 한글 쪽이 너무 짧거나 말뭉치 대부분에 나오는 일반어면 번역 쌍이 아니다
    def test_filter_common_min_syllables(self):
        """filterCommon: 한글 쪽이 최소 음절 수보다 짧은 쌍은 버린다"""
        self.assertEqual(
            filter_common([["없음", "Unlimited"], ["토크나이저", "tokenizer"]], lambda _t: 0, 100,
                          {"minKoSyllables": 3, "dfRatioMax": 0.1, "dfFloor": 5}),
            [["토크나이저", "tokenizer"]],
        )

    def test_filter_common_document_frequency(self):
        """filterCommon: 한글 쪽이 문서 빈도 상한(비율·하한 모두 초과)을 넘는 일반어면 버린다"""
        counts = {"스키마": 40, "토크나이저": 4}
        opt = {"minKoSyllables": 2, "dfRatioMax": 0.1, "dfFloor": 5}
        self.assertEqual(
            filter_common([["스키마", "docling"], ["토크나이저", "tokenizer"]], lambda t: counts.get(t, 0), 100, opt),
            [["토크나이저", "tokenizer"]],
        )
        # 영어가 앞에 온 쌍도 한글 쪽으로 판정
        self.assertEqual(filter_common([["docling", "스키마"]], lambda t: counts.get(t, 0), 100, opt), [])

    def test_filter_common_small_corpus_floor(self):
        """filterCommon: 작은 말뭉치에서는 문서 수 하한 아래면 비율이 높아도 남긴다"""
        self.assertEqual(
            filter_common([["토크나이저", "tokenizer"]], lambda _t: 2, 3, {"minKoSyllables": 2, "dfRatioMax": 0.1, "dfFloor": 5}),
            [["토크나이저", "tokenizer"]],
        )

    def test_default_glossary(self):
        """DEFAULT_GLOSSARY: init이 쓰는 기본 용어집은 스키마 v1이고 자동 추출을 켠다"""
        self.assertEqual(parse_glossary(DEFAULT_GLOSSARY), {"auto_extract": True, "manual": []})

    def test_example_asset_matches_default(self):
        """assets/glossary.example.json은 init 기본 용어집과 바이트가 같다(측정 = 출하)"""
        asset = Path(__file__).resolve().parents[1] / "assets" / "glossary.example.json"
        self.assertEqual(asset.read_bytes().decode("utf-8"), DEFAULT_GLOSSARY)


if __name__ == "__main__":
    unittest.main()
