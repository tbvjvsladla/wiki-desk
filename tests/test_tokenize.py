import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tokenize_ import MIN_WORD_LEN, normalize, query_tokens, tokenize  # noqa: E402


class TokenizeTest(unittest.TestCase):
    def test_hangul_bigram_and_unigram(self):
        """tokenize: 한글 구간은 겹침 bigram, 1글자 구간은 unigram"""
        self.assertEqual(tokenize("멀티턴 임베딩 차원"), ["멀티", "티턴", "임베", "베딩", "차원"])
        self.assertEqual(tokenize("이 값"), ["이", "값"])

    def test_stem_bigram_survives_particle(self):
        """tokenize: 조사가 붙어도 어간 bigram이 남는다"""
        t = tokenize("임베딩을")
        self.assertTrue("임베" in t and "베딩" in t)

    def test_identifier_parts_and_whole(self):
        """tokenize: 식별자는 부분 + 원형 토큰"""
        self.assertEqual(tokenize("agent_config.yaml"), ["agent", "config", "yaml", "agent_config.yaml"])
        self.assertEqual(tokenize("gemini-embedding-2"), ["gemini", "embedding", "gemini-embedding-2"])
        self.assertEqual(tokenize("app/utils/config.py"), ["app", "utils", "config", "py", "app/utils/config.py"])
        self.assertEqual(tokenize("structured_output"), ["structured", "output", "structured_output"])

    def test_spaced_query_meets_identifier_parts(self):
        """tokenize: 띄어 쓴 질의도 식별자 부분 토큰과 맞물린다"""
        doc = set(tokenize("structured_output"))
        for t in tokenize("structured output"):
            self.assertIn(t, doc)

    def test_trailing_period_and_lone_separator(self):
        """tokenize: 문장 끝 마침표·구분자 단독은 식별자에 붙지 않는다"""
        self.assertEqual(tokenize("config.yaml. 끝"), ["config", "yaml", "config.yaml", "끝"])
        self.assertEqual(tokenize("a - b / cc"), ["cc"])

    def test_nfkc_lowercase_and_script_boundary(self):
        """tokenize: NFKC + 소문자화, 한영 경계 분리"""
        self.assertEqual(normalize("ＬＬＭ"), "llm")
        self.assertEqual(tokenize("ＬＬＭ이 RAG를"), ["llm", "이", "rag", "를"])

    def test_drops_single_char_non_hangul(self):
        """tokenize: 비한글 1글자 토큰은 버린다"""
        self.assertEqual(MIN_WORD_LEN, 2)
        self.assertEqual(tokenize("a x 2 ab 12"), ["ab", "12"])
        self.assertEqual(tokenize("v0.6.0"), ["v0", "v0.6.0"])

    def test_empty_or_symbols_only(self):
        """tokenize: 빈 문자열·기호만 → 빈 배열"""
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize("--- ``` | *"), [])

    def test_tokens_are_substrings_of_normalized(self):
        """tokenize: 모든 토큰은 정규화 문자열의 부분 문자열(사전 필터 불변식)"""
        s = "Ｇｅｍｉｎｉ-Embedding-2 임베딩을 agent_config.yaml에서 v0.6.0"
        norm = normalize(s)
        for t in tokenize(s):
            self.assertIn(t, norm, t)

    def test_query_tokens_union_dedup_first_order(self):
        """queryTokens: 그룹 합집합, 중복 제거, 첫 등장 순서"""
        self.assertEqual(query_tokens(["임베딩 차원", "embedding 차원", "임베딩"]), ["임베", "베딩", "차원", "embedding"])
        self.assertEqual(query_tokens([]), [])


if __name__ == "__main__":
    unittest.main()
