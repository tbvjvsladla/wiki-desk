# 배포 패키지 게이트: 위생 검사 0건 + PACKAGE_MANIFEST가 현재 트리와 일치
import importlib.util
import sys
import unittest
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL_ROOT / "src"))


def load_script(name):
    """scripts/의 하이픈 이름 스크립트를 모듈로 읽는다(import 대상 이름이 아니다)."""
    path = SKILL_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PackageTest(unittest.TestCase):
    def test_sanitize_patterns(self):
        """sanitize: 금지 패턴은 대표 사례를 잡고 중립 표현·문자열 이스케이프는 통과시킨다"""
        sanitize = load_script("sanitize-check")

        # 사례 문자열은 이 파일 자신이 트리 검사에 걸리지 않도록 조각으로 잇는다
        def hit(s):
            return [k for k, pattern in sanitize.FORBIDDEN_PATTERNS.items() if pattern.search(s)]

        self.assertEqual(hit("/ho" + "me/user/ws/x"), ["home_path"])
        self.assertEqual(hit("http://192." + "168.0.7:8000"), ["private_ip"])
        self.assertEqual(hit("12_" + "Example_Agent"), ["project_identifier"])
        self.assertEqual(hit("x" + "07_unknown: {}"), ["project_identifier"])
        for ok in ["source_meta: {}", "\\x07", "plan_26090109_예시_설계.md", "10.5초", "v3.0.0"]:
            with self.subTest(ok=ok):
                self.assertEqual(hit(ok), [], ok)

    def test_sanitize_tree_clean(self):
        """sanitize: 패키지 트리에 금지 패턴 0건"""
        sanitize = load_script("sanitize-check")
        self.assertEqual(sanitize.scan(sanitize.DEFAULT_ROOT), [])

    def test_manifest_matches_tree(self):
        """manifest: PACKAGE_MANIFEST.json이 현재 트리와 일치"""
        manifest = load_script("package-manifest")
        sanitize = load_script("sanitize-check")
        self.assertEqual(manifest.diff(sanitize.DEFAULT_ROOT), [])


if __name__ == "__main__":
    unittest.main()
