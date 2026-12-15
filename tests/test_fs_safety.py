# fs-safety 행동 사례: Python fs_safety.py · test_lifecycle.py(FilesystemSafetyTests) 이식.
import copy
import errno
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fs_safety import Transaction, is_below, read_regular, resolve_inside, safe_relative, sha256  # noqa: E402
from jscompat import utf16_key  # noqa: E402
from types_ import WikiDeskError  # noqa: E402

PERMISSION_BITS = 0o777
TEMP_PREFIX = ".wiki-desk-txn-"


class Injected(Exception):
    """롤백 검사에서 fault 훅이 던지는 예외(TS `new Error("injected after n")`)."""


def tree(directory: str) -> str:
    """심링크를 따르지 않는 독립 관찰자(타입·권한·바이트·자식 목록). 파일 내용은 해시 대신 바이트(16진)로 직접 비교한다."""
    out: list[str] = []

    def visit(p: str) -> None:
        st = os.lstat(p)
        rel = os.path.relpath(p, directory) if p != directory else "."
        mode = format(st.st_mode & PERMISSION_BITS, "o")
        if stat.S_ISLNK(st.st_mode):
            out.append(f"{rel} link {os.readlink(p)}")
        elif stat.S_ISDIR(st.st_mode):
            kids = sorted(os.listdir(p), key=utf16_key)
            out.append(f"{rel} dir {mode} [{','.join(kids)}]")
            for k in kids:
                visit(os.path.join(p, k))
        elif stat.S_ISREG(st.st_mode):
            out.append(f"{rel} file {mode} {Path(p).read_bytes().hex()}")
        else:
            out.append(f"{rel} special {mode}")

    visit(directory)
    return "\n".join(out)


class FsCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="wiki-desk-fs-")
        self.root = os.path.join(self.home, "project")
        os.mkdir(self.root)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def put(self, rel: str, data: str | bytes = "contents\n", mode: int = 0o644) -> str:
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.chmod(p, mode)
        return p

    def refused_unchanged(self, fn, message: str) -> None:
        before = tree(self.root)
        with self.assertRaisesRegex(WikiDeskError, message):
            fn()
        self.assertEqual(tree(self.root), before)

    def mode_of(self, rel: str) -> int:
        return os.stat(os.path.join(self.root, rel)).st_mode & PERMISSION_BITS


class SafeRelativeTest(FsCase):
    def test_rejects_escaping_and_non_canonical(self):
        """탈출·비정규 경로를 거부한다"""
        bad = ["", ".", "..", "../outside", "a/../../b", "/etc/passwd", "a//b", "a/./b",
               "a/", "a\\b", "C:/escape", "nul\x00name", "tab\tname", "del\x7fname"]
        for rel in bad:
            with self.subTest(rel=rel):
                with self.assertRaisesRegex(WikiDeskError, "안전하지 않은 상대경로"):
                    safe_relative(rel)

    def test_returns_normal_paths_unchanged(self):
        """정상 경로(한글·공백 포함)는 그대로 반환한다"""
        self.assertEqual(safe_relative("한국어/한 문서.md"), "한국어/한 문서.md")
        self.assertEqual(safe_relative("docs/a.md"), "docs/a.md")


class ResolveInsideTest(FsCase):
    def test_returns_absolute_path_inside_root(self):
        """루트 안 경로(미존재 포함)를 절대경로로 반환한다"""
        self.put("docs/a.md")
        self.assertEqual(resolve_inside(self.root, "docs/a.md"), os.path.join(self.root, "docs/a.md"))
        self.assertEqual(resolve_inside(self.root, "new/deep/x.md"), os.path.join(self.root, "new/deep/x.md"))

    def test_root_itself_validated(self):
        """루트 자체 검증: 심링크·'..'·파일시스템 루트·미존재 거부"""
        home, root = self.home, self.root
        os.symlink(root, os.path.join(home, "alias"))
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크"):
            resolve_inside(os.path.join(home, "alias"), "a.md")
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크|존재"):
            resolve_inside(os.path.join(home, "alias", "nested"), "a.md")
        with self.assertRaisesRegex(WikiDeskError, r"'\.\.'"):
            resolve_inside(f"{root}/../project", "a.md")
        with self.assertRaisesRegex(WikiDeskError, "파일시스템 루트"):
            resolve_inside("/", "a.md")
        with self.assertRaisesRegex(WikiDeskError, "존재"):
            resolve_inside(os.path.join(home, "absent"), "a.md")

    def test_rejects_symlinks_and_traversal_leaves_outside_alone(self):
        """디렉터리·파일 심링크와 그 경유를 거부하고 외부를 건드리지 않는다"""
        outside = os.path.join(self.home, "outside")
        os.mkdir(outside)
        self.put("plain.md")
        os.symlink(outside, os.path.join(self.root, "directory-link"))
        os.symlink(os.path.join(self.root, "plain.md"), os.path.join(self.root, "file-link"))
        for rel in ["directory-link", "directory-link/new.md", "file-link"]:
            with self.subTest(rel=rel):
                self.refused_unchanged(lambda: resolve_inside(self.root, rel), "심볼릭링크")
        self.assertEqual(os.listdir(outside), [])

    def test_rejects_special_file_parent_and_escape(self):
        """특수 파일·파일 부모 충돌·탈출을 거부한다"""
        os.mkfifo(os.path.join(self.root, "pipe"))
        self.refused_unchanged(lambda: resolve_inside(self.root, "pipe"), "특수 파일")
        self.put("file-parent")
        self.refused_unchanged(lambda: resolve_inside(self.root, "file-parent/child"), "디렉터리가 아닌 상위")
        self.refused_unchanged(lambda: resolve_inside(self.root, "../escape"), "안전하지 않은 상대경로")


class ReadRegularSha256Test(FsCase):
    def test_reads_regular_file_bytes(self):
        """일반 파일 바이트를 읽는다"""
        self.put("docs/a.bin", bytes([0, 255, 1]))
        self.assertEqual(read_regular(self.root, "docs/a.bin"), bytes([0, 255, 1]))

    def test_rejects_directory_symlink_missing(self):
        """디렉터리·심링크·미존재를 거부한다"""
        self.put("docs/a.md")
        os.symlink(os.path.join(self.root, "docs/a.md"), os.path.join(self.root, "link.md"))
        with self.assertRaisesRegex(WikiDeskError, "일반 파일"):
            read_regular(self.root, "docs")
        with self.assertRaisesRegex(WikiDeskError, "심볼릭링크"):
            read_regular(self.root, "link.md")
        # TS `/ENOENT/`는 Node 오류 메시지의 errno 이름이다. PY는 같은 OS 오류를 FileNotFoundError(ENOENT)로 낸다.
        with self.assertRaises(FileNotFoundError) as cm:
            read_regular(self.root, "docs/missing.md")
        self.assertEqual(errno.errorcode[cm.exception.errno], "ENOENT")

    def test_sha256_known_value(self):
        """sha256 알려진 값"""
        abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        self.assertEqual(sha256("abc"), abc)
        self.assertEqual(sha256(b"abc"), abc)


class TransactionPlanTest(FsCase):
    def test_rejects_all_before_changes(self):
        """탈출·중복·조상 충돌·디렉터리 대상·범위 밖·잘못된 mode·미존재 삭제"""
        self.put("owned/a.md", "before")
        tx = Transaction(self.root, ["owned", "fresh"])
        ok = {"rel": "owned/a.md", "data": b"after"}
        cases = [
            ([ok, {"rel": "../escape", "data": b"x"}], "안전하지 않은 상대경로"),
            ([ok, {"rel": "owned", "data": b"x"}], "조상|디렉터리"),
            ([ok, {"rel": "owned/a.md", "data": b"dup"}], "중복"),
            ([ok, {"rel": "unguarded.md", "data": b"x"}], "범위 밖"),
            ([{"rel": "fresh/x", "data": b"x"}, {"rel": "fresh/x/y", "data": b"y"}], "조상"),
            ([{"rel": "owned/b.md", "data": b"x", "mode": 0o4755}], "mode"),
            ([{"rel": "owned/b.md", "data": b"x", "mode": 1.5}], "mode"),
            ([{"rel": "owned/missing.md", "data": None}], "삭제 대상"),
        ]
        for i, (writes, message) in enumerate(cases):
            with self.subTest(case=i, message=message):
                self.refused_unchanged(lambda: tx.plan(writes), message)
        os.mkdir(os.path.join(self.root, "owned/dir"))
        self.refused_unchanged(lambda: tx.plan([{"rel": "owned/dir", "data": b"x"}]), "디렉터리")

    def test_scopes_must_be_safe_paths(self):
        """범위 자체도 안전 경로여야 한다"""
        with self.assertRaisesRegex(WikiDeskError, "안전하지 않은 상대경로"):
            Transaction(self.root, ["../up"])

    def test_plan_writes_nothing_and_records_preimages(self):
        """plan은 쓰기 0건이고 preimage·지문을 담는다"""
        self.put("owned/a.md", "before", 0o600)
        tx = Transaction(self.root, ["owned"])
        before = tree(self.root)
        plan = tx.plan([{"rel": "owned/a.md", "data": b"after"}, {"rel": "owned/new.md", "data": b"n"}])
        self.assertEqual(tree(self.root), before)
        self.assertRegex(plan.fingerprint, r"^[0-9a-f]{64}\Z")
        self.assertEqual(dict(plan.preimages["owned/a.md"]),
                         {"kind": "file", "sha256": sha256("before"), "mode": 0o600, "size": 6})
        self.assertEqual(dict(plan.preimages["owned/new.md"]), {"kind": "missing"})


class TransactionApplyTest(FsCase):
    def test_creates_writes_deletes_and_rerun_is_noop(self):
        """새 하위 디렉터리를 만들고 쓰고, 삭제하고, 재실행은 무변경"""
        self.put("owned/existing.md", "old")
        self.put("owned/gone.md", "bye")
        tx = Transaction(self.root, ["owned"])
        writes = [
            {"rel": "owned/new/nested.md", "data": b"new"},
            {"rel": "owned/existing.md", "data": b"updated"},
            {"rel": "owned/gone.md", "data": None},
        ]
        result = tx.apply(tx.plan(writes))
        self.assertEqual(result, {"mutations": 4, "writes": 2, "deletes": 1, "createdDirs": 1})
        self.assertEqual(Path(self.root, "owned/new/nested.md").read_bytes().decode("utf-8"), "new")
        self.assertEqual(Path(self.root, "owned/existing.md").read_bytes().decode("utf-8"), "updated")
        self.assertFalse(os.path.exists(os.path.join(self.root, "owned/gone.md")))
        again = tx.apply(tx.plan(writes[:2]))
        self.assertEqual(again["mutations"], 0)

    def test_mode_preserved_or_applied_exactly_regardless_of_umask(self):
        """mode 미지정 시 기존 mode 보존, 지정 시 umask와 무관하게 정확히 적용"""
        self.put("owned/keep.md", "k", 0o600)
        tx = Transaction(self.root, ["owned"])
        previous = os.umask(0o077)
        try:
            tx.apply(tx.plan([
                {"rel": "owned/keep.md", "data": b"k2"},
                {"rel": "owned/exec.sh", "data": b"#!", "mode": 0o755},
                {"rel": "owned/fresh.md", "data": b"f"},
            ]))
        finally:
            os.umask(previous)
        self.assertEqual(self.mode_of("owned/keep.md"), 0o600)
        self.assertEqual(self.mode_of("owned/exec.sh"), 0o755)
        self.assertEqual(self.mode_of("owned/fresh.md"), 0o644)

    def test_no_temp_files_after_success(self):
        """성공 후 임시파일이 남지 않는다"""
        tx = Transaction(self.root, ["owned"])
        tx.apply(tx.plan([{"rel": "owned/a.md", "data": b"a"}]))
        self.assertEqual(os.listdir(os.path.join(self.root, "owned")), ["a.md"])


class TransactionRaceTest(FsCase):
    def test_rejects_changed_content_mode_or_created_path(self):
        """대상 내용·mode 변경, 미존재였던 경로 생성 시 거부"""
        self.put("owned/a.md", "before")
        tx = Transaction(self.root, ["owned", "fresh"])
        plan = tx.plan([{"rel": "owned/a.md", "data": b"after"}, {"rel": "fresh/x.md", "data": b"new"}])
        self.put("owned/a.md", "user edit")
        self.refused_unchanged(lambda: tx.apply(plan), "경합")
        self.put("owned/a.md", "before", 0o600)
        self.refused_unchanged(lambda: tx.apply(plan), "경합")
        self.put("owned/a.md", "before", 0o644)
        self.put("fresh/x.md", "someone else")
        self.refused_unchanged(lambda: tx.apply(plan), "경합")

    def test_rejects_parent_swapped_for_symlink(self):
        """계획 후 상위가 심링크로 바뀌면 거부하고 외부를 건드리지 않는다"""
        outside = os.path.join(self.home, "outside")
        os.mkdir(outside)
        os.mkdir(os.path.join(self.root, "owned"))
        tx = Transaction(self.root, ["owned"])
        plan = tx.plan([{"rel": "owned/a.md", "data": b"x"}])
        os.rmdir(os.path.join(self.root, "owned"))
        os.symlink(outside, os.path.join(self.root, "owned"))
        self.refused_unchanged(lambda: tx.apply(plan), "심볼릭링크")
        self.assertEqual(os.listdir(outside), [])

    def test_rejects_unissued_and_tampered_plans(self):
        """발행되지 않은(직렬화·복제) 계획과 변조된 계획을 거부한다

        TS는 계획 안 Buffer를 제자리에서 고친다(`write("AFTER")`). PY 계획은 동결 dataclass와 불변 bytes라
        같은 자리의 변조는 동결을 우회해 writes를 바꿔 넣는 것으로 옮긴다.
        """
        self.put("owned/a.md", "before")
        tx = Transaction(self.root, ["owned"])
        plan = tx.plan([{"rel": "owned/a.md", "data": b"after"}])
        forged = copy.copy(plan)
        self.refused_unchanged(lambda: tx.apply(forged), "발행")
        self.refused_unchanged(lambda: Transaction(self.root, ["owned"]).apply(plan), "발행")
        first = plan.writes[0]
        tampered = {**first, "data": b"AFTER" + first["data"][5:]}
        object.__setattr__(plan, "writes", (tampered, *plan.writes[1:]))
        self.refused_unchanged(lambda: tx.apply(plan), "변조")


class TransactionRollbackTest(FsCase):
    def test_fault_at_every_mutation_restores_tree(self):
        """모든 변경 지점마다 예외 주입 → 원래 트리로 정확히 복원, 원 예외 재던짐"""
        def seed() -> None:
            shutil.rmtree(self.root, ignore_errors=True)
            os.mkdir(self.root)
            self.put("owned/a.bin", bytes([0, 255, 0x6F]), 0o600)
            self.put("owned/gone.md", "delete", 0o640)
            self.put("owned/keep.md", "same", 0o644)

        writes = [
            {"rel": "owned/a.bin", "data": bytes([255, 1]), "mode": 0o755},
            {"rel": "new/nested/b.md", "data": b"fresh"},
            {"rel": "owned/keep.md", "data": b"same"},
            {"rel": "owned/gone.md", "data": None},
        ]
        seed()
        initial = tree(self.root)
        seen: list[str] = []
        tx0 = Transaction(self.root, ["owned", "new"])
        mutations = tx0.apply(tx0.plan(writes), fault=lambda n, rel: seen.append(f"{n}:{rel}"))["mutations"]
        self.assertEqual(mutations, 5)  # new · new/nested · b.md · a.bin · gone.md (keep.md는 동일 → 생략)
        self.assertEqual(len(seen), mutations)
        for failing in range(1, mutations + 1):
            with self.subTest(failing=failing):
                seed()
                tx = Transaction(self.root, ["owned", "new"])
                plan = tx.plan(writes)
                injected = Injected(f"injected after {failing}")

                def fault(n: int, _rel: str, failing: int = failing, injected: Injected = injected) -> None:
                    if n == failing:
                        raise injected

                with self.assertRaises(Injected) as cm:
                    tx.apply(plan, fault=fault)
                self.assertIs(cm.exception, injected)
                self.assertEqual(tree(self.root), initial, f"failing={failing}")
                self.assertFalse(any(n.startswith(TEMP_PREFIX) for n in os.listdir(os.path.join(self.root, "owned"))))


class IsBelowTest(unittest.TestCase):
    def test_self_and_descendants_only(self):
        """자신·하위는 참, 이름 접두만 같은 형제·상위는 거짓"""
        self.assertIs(is_below("cards", "cards"), True)
        self.assertIs(is_below("cards/a/b.md", "cards"), True)
        self.assertIs(is_below("cards-cache", "cards"), False)
        self.assertIs(is_below("cardsx/a.md", "cards"), False)
        self.assertIs(is_below("cards", "cards/a"), False)


if __name__ == "__main__":
    unittest.main()
