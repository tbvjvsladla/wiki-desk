# contract 행동 사례: Python wiki_runtime.validate_contract · _authority · _paths 이식.
import errno
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from contract import (  # noqa: E402
    CONTRACT_FILE,
    RESERVED_WIKI_FILES,
    SEARCH_V32_KEYS,
    WIKI_DIRS,
    authority_for,
    find_contract,
    list_sources,
    validate_contract,
)
from jscompat import decode_utf8, js_items, parse_json, stringify, strict_equal, utf16_key  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "contract" / "valid.json"
EXAMPLE = Path(__file__).resolve().parents[1] / "assets" / "project-contract.example.json"


def valid() -> dict:
    return parse_json(decode_utf8(FIXTURE.read_bytes()))


def with_change(mutate) -> dict:
    c = valid()
    mutate(c)
    return c


def setter(*path_and_value):
    """`(c) => { c.a.b = v; }` — 마지막 인자가 값, 앞은 키·인덱스 경로."""
    *path, value = path_and_value

    def mutate(c: dict) -> None:
        target = c
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
    return mutate


def deleter(*path):
    """`(c) => { delete c.a.b; }`"""
    def mutate(c: dict) -> None:
        target = c
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
    return mutate


def assert_enoent(case: unittest.TestCase, fn) -> None:
    """TS `/ENOENT/`: Node 오류 메시지의 errno 이름. PY에서는 같은 OS 오류가 FileNotFoundError(errno ENOENT)로 난다."""
    with case.assertRaises(FileNotFoundError) as cm:
        fn()
    case.assertEqual(errno.errorcode[cm.exception.errno], "ENOENT")


class RootCase(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="wiki-desk-contract-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, rel: str, data: str = "contents\n") -> None:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8"))


class ValidateContractTest(RootCase):
    def test_passes_valid_keeps_extension_keys_returns_detached_copy(self):
        """유효 계약을 통과시키고 확장 키를 보존하며 원본과 분리된 사본을 반환한다"""
        raw = with_change(setter("x_extra", {"nested": [1, 2]}))
        contract = validate_contract(raw)
        self.assertEqual(contract["project_name"], "t")
        self.assertEqual(contract["x_extra"], {"nested": [1, 2]})
        raw["source_roots"].append("other")
        self.assertEqual(contract["source_roots"], ["docs"])

    def test_rejects_missing_required_fields(self):
        """필수 필드 누락을 거부한다(기본값 채움 없음)"""
        required = ["schema_version", "project_name", "wiki_dir", "source_roots", "excluded_roots",
                    "source_suffixes", "authority_rules", "fallback", "copy_policy", "frontmatter_aliases",
                    "filename_pattern", "layout", "search"]
        for key in required:
            with self.subTest(key=key):
                with self.assertRaisesRegex(WikiDeskError, key):
                    validate_contract(with_change(deleter(key)))
        with self.assertRaisesRegex(WikiDeskError, "객체"):
            validate_contract(None)
        with self.assertRaisesRegex(WikiDeskError, "객체"):
            validate_contract([])

    def test_rejects_base_schema_value_violations(self):
        """원 스키마 필드 값 위반을 거부한다"""
        bad = [
            ("schema_version", setter("schema_version", 2)),
            ("schema_version", setter("schema_version", "1")),
            ("project_name", setter("project_name", "  ")),
            ("wiki_dir", setter("wiki_dir", "wiki")),
            ("copy_policy", setter("copy_policy", "copy")),
            ("source_roots", setter("source_roots", [])),
            ("source_roots", setter("source_roots", ["docs", "docs"])),
            ("source_roots", setter("source_roots", ["../up"])),
            ("source_roots", setter("source_roots", ["/abs"])),
            ("source_roots", setter("source_roots", ["docs "])),
            ("source_roots", setter("source_roots", ["C:x"])),
            ("source_roots", setter("source_roots", ["__llm-wiki/x"])),
            ("source_roots", setter("source_roots", ["docs/secrets"])),
            ("excluded_roots", setter("excluded_roots", ["."])),
            ("excluded_roots", setter("excluded_roots", "docs")),
            ("source_suffixes", setter("source_suffixes", [])),
            ("source_suffixes", setter("source_suffixes", ["md"])),
            ("source_suffixes", setter("source_suffixes", [".md", ".MD"])),
            ("authority_rules", setter("authority_rules", {})),
            (r"authority_rules\[0\].pattern", setter("authority_rules", 0, "pattern", "/docs/**")),
            (r"authority_rules\[0\].pattern", setter("authority_rules", 0, "pattern", "docs/../x")),
            (r"authority_rules\[0\].pattern", setter("authority_rules", 0, "pattern", "docs\\x")),
            (r"authority_rules\[0\].authority_rank", setter("authority_rules", 0, "authority_rank", 1.5)),
            (r"authority_rules\[0\].role", setter("authority_rules", 0, "role", "")),
            ("fallback.document_type", deleter("fallback", "document_type")),
        ]
        for i, (label, mutate) in enumerate(bad):
            with self.subTest(case=i, label=label):
                with self.assertRaisesRegex(WikiDeskError, label):
                    validate_contract(with_change(mutate))

    def test_rejects_ts_extension_field_violations(self):
        """TS 확장 필드 위반을 거부한다"""
        bad = [
            ("frontmatter_aliases", setter("frontmatter_aliases", {"related_plan": "plan"})),
            ("frontmatter_aliases", setter("frontmatter_aliases", {"related_plan": [""]})),
            ("filename_pattern", setter("filename_pattern", "")),
            ("filename_pattern", setter("filename_pattern", "(unclosed")),
            ("filename_pattern", setter("filename_pattern", "^(?<prefix>[a-z]+)_(?<stamp>\\d{8})_(?<title>.+)$")),
            ("layout.cards_dir", setter("layout", "cards_dir", "../out")),
            ("layout.cache_dir", deleter("layout", "cache_dir")),
            ("layout.archive_dir", deleter("layout", "archive_dir")),
            ("search.bm25_k1", setter("search", "bm25_k1", 0)),
            ("search.bm25_k1", setter("search", "bm25_k1", math.inf)),
            ("search.bm25_b", setter("search", "bm25_b", 1.5)),
            ("search.bm25_b", setter("search", "bm25_b", "0.75")),
            ("search.field_boost.title", setter("search", "field_boost", "title", -1)),
            ("search.field_boost.body", deleter("search", "field_boost", "body")),
            ("search.authority_weight", setter("search", "authority_weight", math.nan)),
            ("search.span_max_lines", setter("search", "span_max_lines", 2.5)),
            ("search.result_limit", setter("search", "result_limit", 0)),
            ("search.spans_per_result", setter("search", "spans_per_result", -2)),
            ("search.match_lines_max", setter("search", "match_lines_max", -1)),
            ("search.match_lines_max", setter("search", "match_lines_max", 1.5)),
            ("search.related_max", setter("search", "related_max", "5")),
            ("search.span_group_coverage", setter("search", "span_group_coverage", None)),
        ]
        for i, (label, mutate) in enumerate(bad):
            with self.subTest(case=i, label=label):
                with self.assertRaisesRegex(WikiDeskError, label):
                    validate_contract(with_change(mutate))


class SearchV32KeysTest(unittest.TestCase):
    KEYS = ["match_lines_max", "related_max", "span_group_coverage"]

    def test_missing_key_error_names_key_example_and_upgrade(self):
        """키가 빠지면 넣을 키 이름·예시 값·업그레이드 안내를 담은 오류로 거부한다"""
        for key in self.KEYS:
            with self.subTest(key=key):
                raw = with_change(deleter("search", key))
                with self.assertRaisesRegex(WikiDeskError, f'search\\.{key}.*예: "{key}": .*upgrade\\.md'):
                    validate_contract(raw)

    def test_zero_allowed_as_hint_off(self):
        """0은 '안내 끔'으로 허용한다(정수 ≥ 0)"""
        def mutate(c):
            c["search"]["match_lines_max"] = 0
            c["search"]["related_max"] = 0
        raw = with_change(mutate)
        self.assertEqual(validate_contract(raw)["search"]["match_lines_max"], 0)

    def test_example_contract_has_v32_keys_and_validates(self):
        """예시 계약은 3.2.0 키를 모두 갖고 검증을 통과한다"""
        example = parse_json(decode_utf8(EXAMPLE.read_bytes()))
        for key in self.KEYS:
            self.assertIn(key, example["search"], key)
        validate_contract(example)

    def test_error_example_values_equal_example_contract_defaults(self):
        """오류 안내의 예시 값 = 예시 계약의 출하 기본값(측정 = 출하)"""
        example = parse_json(decode_utf8(EXAMPLE.read_bytes()))
        for key, spec in js_items(SEARCH_V32_KEYS):
            self.assertTrue(strict_equal(example["search"][key], spec["example"]), key)


class LayoutInvariantTest(unittest.TestCase):
    def test_rejects_equal_or_nested_dirs(self):
        """세 디렉터리가 같거나 포함 관계면 거부한다"""
        bad = [
            ("cards", "cards", "archive"),
            ("cards", ".cache", "cards"),
            ("cards", "cards/.cache", "archive"),
            ("store/cards", ".cache", "store"),
            ("cards", ".cache", ".cache/old"),
        ]
        for cards, cache, archive in bad:
            with self.subTest(layout=f"{cards}|{cache}|{archive}"):
                raw = with_change(setter("layout", {"cards_dir": cards, "cache_dir": cache, "archive_dir": archive}))
                with self.assertRaisesRegex(WikiDeskError, "계약 layout: .*겹친다"):
                    validate_contract(raw)

    def test_allows_siblings_sharing_name_prefix(self):
        """이름 접두만 같은 형제 디렉터리는 허용한다"""
        layout = {"cards_dir": "cards", "cache_dir": "cards-cache", "archive_dir": "cards_archive"}
        raw = with_change(setter("layout", dict(layout)))
        self.assertEqual(validate_contract(raw)["layout"], layout)

    def test_rejects_reserved_wiki_file_names(self):
        """위키 루트 예약 파일명과 같은 이름을 거부한다"""
        self.assertEqual(sorted(RESERVED_WIKI_FILES, key=utf16_key),
                         [".gitignore", "contract.json", "glossary.json", "index.md", "log.md", "receipt.json"])
        for name in RESERVED_WIKI_FILES:
            for key in ["cards_dir", "cache_dir", "archive_dir"]:
                with self.subTest(case=f"{key}={name}"):
                    raw = with_change(setter("layout", key, name))
                    with self.assertRaisesRegex(WikiDeskError, f"layout\\.{key}: 예약 파일명"):
                        validate_contract(raw)
                with self.subTest(case=f"{key}={name}/sub"):
                    nested = with_change(setter("layout", key, f"{name}/sub"))
                    with self.assertRaisesRegex(WikiDeskError, f"layout\\.{key}: 예약 파일명"):
                        validate_contract(nested)


class FrontmatterAliasesTest(unittest.TestCase):
    def test_same_alias_for_two_keys_is_contract_error(self):
        """두 정본 키가 같은 별칭을 쓰면 계약 오류"""
        raw = with_change(setter("frontmatter_aliases", {"related_plan": ["plan"], "source_plan": ["plan"]}))
        with self.assertRaisesRegex(WikiDeskError, "계약 frontmatter_aliases"):
            validate_contract(raw)

    def test_distinct_aliases_pass(self):
        """서로 다른 별칭은 통과한다"""
        raw = with_change(setter("frontmatter_aliases", {"related_plan": ["plan"], "source_plan": ["origin"]}))
        self.assertEqual(validate_contract(raw)["frontmatter_aliases"],
                         {"related_plan": ["plan"], "source_plan": ["origin"]})


class SharedConstantsTest(unittest.TestCase):
    def test_wiki_dirs_and_contract_file(self):
        """WIKI_DIRS·CONTRACT_FILE은 두 리터럴과 계약 파일명을 노출한다"""
        self.assertEqual(list(WIKI_DIRS), ["__llm-wiki", "__llm_wiki"])
        self.assertEqual(CONTRACT_FILE, "contract.json")

    def test_authority_pattern_follows_fs_safety_rules(self):
        """authority pattern은 fs-safety 경로 규칙을 따른다(빈 segment·'.' segment·제어문자 거부)"""
        for p in ["docs//x.md", "./docs/**", "docs/./x", "docs/**/", "docs/\u0007x", " docs/**"]:
            with self.subTest(pattern=stringify(p)):
                raw = with_change(setter("authority_rules", 0, "pattern", p))
                with self.assertRaisesRegex(WikiDeskError, r"authority_rules\[0\]\.pattern"):
                    validate_contract(raw)
        ok = with_change(setter("authority_rules", 0, "pattern", "**/README.md"))
        self.assertEqual(validate_contract(ok)["authority_rules"][0]["pattern"], "**/README.md")


class FindContractTest(RootCase):
    def test_finds_and_validates_exactly_one(self):
        """정확히 하나의 계약을 찾아 검증한다"""
        self.put("__llm-wiki/contract.json", stringify(valid()))
        found = find_contract(self.root)
        self.assertEqual(found["wikiDir"], "__llm-wiki")
        self.assertEqual(found["contract"]["wiki_dir"], "__llm-wiki")

    def test_underscore_folder_taken_literally(self):
        """밑줄 표기 폴더도 리터럴 그대로 인정한다"""
        self.put("__llm_wiki/contract.json", stringify(with_change(setter("wiki_dir", "__llm_wiki"))))
        self.assertEqual(find_contract(self.root)["wikiDir"], "__llm_wiki")

    def test_rejects_zero_and_two(self):
        """0개·2개 모두 거부한다"""
        with self.assertRaisesRegex(WikiDeskError, "정확히 하나"):
            find_contract(self.root)
        self.put("__llm-wiki/contract.json", stringify(valid()))
        self.put("__llm_wiki/contract.json", stringify(with_change(setter("wiki_dir", "__llm_wiki"))))
        with self.assertRaisesRegex(WikiDeskError, "정확히 하나"):
            find_contract(self.root)

    def test_rejects_folder_wiki_dir_mismatch(self):
        """폴더명과 wiki_dir이 다르면 거부한다(암묵 교정 없음)"""
        self.put("__llm_wiki/contract.json", stringify(valid()))
        with self.assertRaisesRegex(WikiDeskError, "wiki_dir"):
            find_contract(self.root)

    def test_rejects_symlinked_contract(self):
        """심링크 계약 파일을 거부한다"""
        self.put("elsewhere.json", stringify(valid()))
        os.mkdir(os.path.join(self.root, "__llm-wiki"))
        os.symlink(os.path.join(self.root, "elsewhere.json"), os.path.join(self.root, "__llm-wiki/contract.json"))
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크"):
            find_contract(self.root)


def authority_contract() -> dict:
    return validate_contract(with_change(setter("authority_rules", [
        {"pattern": "docs/devlog/**", "document_type": "devlog", "authority_rank": 60, "role": "result-evidence"},
        {"pattern": "docs/*.md", "document_type": "top", "authority_rank": 10, "role": "top"},
        {"pattern": "**/README.md", "document_type": "readme", "authority_rank": 5, "role": "readme"},
        {"pattern": "docs/plan/plan_*_설계.md", "document_type": "design", "authority_rank": 50, "role": "intent", "extra": 1},
        {"pattern": "docs/**", "document_type": "any", "authority_rank": 1, "role": "any"},
    ])))


class AuthorityForTest(unittest.TestCase):
    def test_first_match_returns_three_keys(self):
        """첫 일치 규칙을 고르고 3개 키만 반환한다"""
        c = authority_contract()
        self.assertEqual(authority_for(c, "docs/devlog/a.md"),
                         {"document_type": "devlog", "authority_rank": 60, "role": "result-evidence"})
        self.assertEqual(authority_for(c, "docs/devlog/deep/b.md")["document_type"], "devlog")
        self.assertEqual(authority_for(c, "docs/top.md")["document_type"], "top")
        self.assertEqual(authority_for(c, "docs/plan/plan_26101409_위키_설계.md"),
                         {"document_type": "design", "authority_rank": 50, "role": "intent"})

    def test_star_and_double_star_semantics(self):
        """'*'는 '/'를 넘지 않고 '**/'는 0개 이상 디렉터리에 일치한다"""
        c = authority_contract()
        self.assertEqual(authority_for(c, "docs/sub/x.md")["document_type"], "any")
        self.assertEqual(authority_for(c, "README.md")["document_type"], "readme")
        self.assertEqual(authority_for(c, "a/b/README.md")["document_type"], "readme")
        self.assertEqual(authority_for(c, "docs/plan/plan_x_설계.mdx")["document_type"], "any")

    def test_regex_metachars_literal_and_fallback(self):
        """정규식 메타문자는 리터럴로 취급하고, 불일치는 fallback"""
        c = validate_contract(with_change(setter("authority_rules", [
            {"pattern": "docs/a+b(1).md", "document_type": "lit", "authority_rank": 1, "role": "r"},
        ])))
        self.assertEqual(authority_for(c, "docs/a+b(1).md")["document_type"], "lit")
        self.assertEqual(authority_for(c, "docs/aab1.md"),
                         {"document_type": "reference", "authority_rank": 0, "role": "reference"})


class ListSourcesTest(RootCase):
    def test_sorted_list_with_roots_suffix_exclusions(self):
        """source_roots 하위·suffix(대소문자 무시)·제외·위키·비밀 경로를 반영한 정렬 목록"""
        def mutate(c):
            c["source_roots"] = ["."]
            c["excluded_roots"] = ["docs/private"]
        contract = validate_contract(with_change(mutate))
        for rel in ["docs/b.md", "docs/a.MD", "docs/sub/c.md", "docs/data.txt", "top.md",
                    "docs/private/x.md", "__llm-wiki/cards/card.md", "docs/secrets/password.md",
                    "docs/generated/hidden.md", "docs/.cache/hidden.md", ".git/HEAD.md", "node_modules/p/readme.md"]:
            self.put(rel)
        self.put("__llm-wiki/contract.json", "{}")
        self.assertEqual(list_sources(self.root, contract), ["docs/a.MD", "docs/b.md", "docs/sub/c.md", "top.md"])

    def test_file_root_and_multiple_roots_merge_without_duplicates(self):
        """파일 root·다중 root는 중복 없이 합친다"""
        self.put("docs/a.md")
        self.put("notes/n.md")
        self.put("notes/skip.txt")
        contract = validate_contract(with_change(setter("source_roots", ["docs", "docs/a.md", "notes"])))
        self.assertEqual(list_sources(self.root, contract), ["docs/a.md", "notes/n.md"])

    def test_symlinks_rejected_missing_root_raises(self):
        """심링크는 제외 경로여도 거부, 없는 root는 자연 raise"""
        root = self.root
        self.put("docs/a.md")
        os.symlink(os.path.join(root, "docs/a.md"), os.path.join(root, "docs/link.md"))
        contract = validate_contract(valid())
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크"):
            list_sources(root, contract)
        os.unlink(os.path.join(root, "docs/link.md"))
        os.mkdir(os.path.join(root, "docs/private"))
        os.symlink(root, os.path.join(root, "docs/private/loop"))
        excluding = validate_contract(with_change(setter("excluded_roots", ["docs/private"])))
        self.assertEqual(list_sources(root, excluding), ["docs/a.md"])
        os.symlink(root, os.path.join(root, "docs/loop"))
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크"):
            list_sources(root, excluding)
        missing = validate_contract(with_change(setter("source_roots", ["nope"])))
        assert_enoent(self, lambda: list_sources(root, missing))


class LayoutCaseTest(unittest.TestCase):
    def test_case_only_difference_and_reserved_name_rejected(self):
        """layout: 대소문자만 다른 디렉터리·예약 파일명도 겹침으로 거부"""
        base = valid()
        with self.assertRaisesRegex(WikiDeskError, "겹친다"):
            validate_contract({**base, "layout": {"cards_dir": "Cards", "cache_dir": ".cache", "archive_dir": "cards"}})
        with self.assertRaisesRegex(WikiDeskError, "예약 파일명"):
            validate_contract({**base, "layout": {"cards_dir": "cards", "cache_dir": "Index.md", "archive_dir": "archive"}})


if __name__ == "__main__":
    unittest.main()
