"""범위 제한 파일 쓰기 트랜잭션(단일 협조 writer 전제).

파일 단위 원자 교체 + 예외 시 전체 롤백. OS/프로세스 크래시 원자성은 보장하지 않는다.
TS `src/fs-safety.ts`의 이식.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import secrets
import stat
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import NotRequired, TypedDict

from jscompat import is_integer, stringify, utf16_key, utf8
from types_ import WikiDeskError

# 권한 비트만 허용(setuid·setgid·sticky 거부)
_PERMISSION_BITS = 0o777
# 새 파일 기본 권한: 소유자 쓰기, 그 외 읽기
_DEFAULT_FILE_MODE = 0o644
# 새 디렉터리 기본 권한: 소유자 쓰기, 그 외 읽기·탐색
_DEFAULT_DIR_MODE = 0o755
# 원자 쓰기 임시파일 접두사(대상과 같은 디렉터리에 생성)
_TEMP_PREFIX = ".wiki-desk-txn-"
# 임시파일 이름 충돌 방지용 난수 바이트 수
_TEMP_RANDOM_BYTES = 8
# 제어문자(C0·DEL)
_CONTROL_CHARS = re.compile("[\\x00-\\x1f\\x7f]")

# sha256 16진 표기(64자)
SHA256_HEX = re.compile(r"^[0-9a-f]{64}\Z")


class Write(TypedDict):
    """쓰기 요청. data=None은 삭제이며 mode를 받지 않는다."""
    rel: str
    data: bytes | None
    mode: NotRequired[int]


# preimage: {"kind": "missing"} 또는 {"kind": "file", "sha256", "mode", "size"}(읽기 전용 매핑)
Preimage = Mapping[str, object]
# plan()이 확정한 쓰기 1건(읽기 전용 매핑): 쓰기는 mode가 반드시 정해져 있다.
PlannedWrite = Mapping[str, object]


@dataclass(frozen=True, eq=False)
class Plan:
    """plan()이 발행한 계획(동결). 쓰기 대상의 preimage와 지문을 묶는다."""
    fingerprint: str
    # rel 정렬
    writes: tuple[PlannedWrite, ...]
    preimages: Mapping[str, Preimage]


class ApplyResult(TypedDict):
    mutations: int
    writes: int
    deletes: int
    createdDirs: int


# fault: 실제 변경 1건마다 호출되는 테스트 훅(롤백 검증용). CLI는 넘기지 않는다.
Fault = Callable[[int, str], None]


def sha256(data: bytes | str) -> str:
    return hashlib.sha256(utf8(data) if isinstance(data, str) else data).hexdigest()


def is_safe_relative(rel: object) -> bool:
    """절대경로·'..'·'.'·빈 segment·백슬래시·제어문자·드라이브(첫 segment ':')가 없는 '/' 구분 상대경로인가"""
    if not isinstance(rel, str):
        return False
    parts = rel.split("/")
    return not (rel == "" or "\\" in rel or _CONTROL_CHARS.search(rel) is not None or rel.startswith("/")
                or any(p in ("", ".", "..") for p in parts) or ":" in parts[0])


def is_below(rel: str, scope: str) -> bool:
    """rel이 scope 자신이거나 그 하위인가('/' 경계 기준 — 이름 접두만 같은 형제는 아님)"""
    return rel == scope or rel.startswith(scope + "/")


def safe_relative(rel: str) -> str:
    if not is_safe_relative(rel):
        raise WikiDeskError(f"안전하지 않은 상대경로: {stringify(rel)}")
    return rel


def _lstat(p: str) -> os.stat_result | None:
    """`fs.lstatSync(p, {throwIfNoEntry: false})`"""
    try:
        return os.lstat(p)
    except FileNotFoundError:
        return None


def canonical_root(root: str) -> str:
    """루트 자신과 조상이 모두 실제 디렉터리(심링크 아님)인지 확인하고 절대경로를 돌려준다."""
    if ".." in re.split(r"[\\/]", root):
        raise WikiDeskError(f"루트에 '..' 금지: {root}")
    abs_root = os.path.abspath(root)
    fs_root = os.path.splitdrive(abs_root)[0] + os.sep
    if abs_root == fs_root:
        raise WikiDeskError("파일시스템 루트는 프로젝트 루트가 아니다")
    cursor = fs_root
    for part in abs_root[len(fs_root):].split(os.sep):
        cursor = os.path.join(cursor, part)
        st = _lstat(cursor)
        if st is None:
            raise WikiDeskError(f"프로젝트 루트가 존재해야 한다: {abs_root}")
        if stat.S_ISLNK(st.st_mode):
            raise WikiDeskError(f"루트/조상 심볼릭링크 거부: {cursor}")
        if not stat.S_ISDIR(st.st_mode):
            raise WikiDeskError(f"루트/조상이 디렉터리가 아니다: {cursor}")
    return abs_root


def resolve_inside(root: str, rel: str) -> str:
    """루트 안 경로로 해석. 심링크·특수파일·파일 상위를 거부한다(미존재 꼬리는 허용)."""
    base = canonical_root(root)
    parts = safe_relative(rel).split("/")
    cursor = base
    deepest_existing = base
    for i, part in enumerate(parts):
        cursor = os.path.join(cursor, part)
        st = _lstat(cursor)
        if st is None:
            break
        if stat.S_ISLNK(st.st_mode):
            raise WikiDeskError(f"심볼릭링크 거부: {rel}")
        if not stat.S_ISREG(st.st_mode) and not stat.S_ISDIR(st.st_mode):
            raise WikiDeskError(f"특수 파일 거부: {rel}")
        if i < len(parts) - 1 and not stat.S_ISDIR(st.st_mode):
            raise WikiDeskError(f"디렉터리가 아닌 상위 경로: {rel}")
        deepest_existing = cursor
    # 이중 확인: 실제로 존재하는 가장 깊은 지점의 realpath가 루트 안이어야 한다.
    real = os.path.realpath(deepest_existing, strict=True)
    if real != base and not real.startswith(base + os.sep):
        raise WikiDeskError(f"루트 밖 경로: {rel}")
    return os.path.join(base, *parts)


def read_regular(root: str, rel: str) -> bytes:
    target = resolve_inside(root, rel)
    # 검사 이후 바뀐 최종 심링크도 따라가지 않는다.
    fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise WikiDeskError(f"일반 파일이 아니다: {rel}")
        with open(fd, "rb", closefd=False) as f:
            return f.read()
    finally:
        os.close(fd)


def _preimage_of(root: str, rel: str) -> Preimage:
    st = _lstat(resolve_inside(root, rel))
    if st is None:
        return MappingProxyType({"kind": "missing"})
    if not stat.S_ISREG(st.st_mode):
        raise WikiDeskError(f"쓰기 대상이 디렉터리다: {rel}")
    data = read_regular(root, rel)
    return MappingProxyType({"kind": "file", "sha256": sha256(data), "mode": st.st_mode & _PERMISSION_BITS,
                             "size": len(data)})


def _same_preimage(a: Preimage, b: Preimage) -> bool:
    return stringify(a) == stringify(b)


def _fingerprint_of(writes: tuple[PlannedWrite, ...], preimages: Mapping[str, Preimage]) -> str:
    body = [[w["rel"], None, None] if w["data"] is None else [w["rel"], sha256(w["data"]), w["mode"]]
            for w in writes]
    return sha256(stringify([body, preimages]))


def _fsync_dir(directory: str) -> None:
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


def _atomic_write(target: str, data: bytes, mode: int) -> None:
    """임시파일 쓰기 → fsync → rename → 상위 fsync. 임시파일은 성공·실패 모두 정리한다."""
    directory = os.path.dirname(target)
    temporary = os.path.join(directory, _TEMP_PREFIX + secrets.token_hex(_TEMP_RANDOM_BYTES))
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_TRUNC, mode)
        try:
            os.fchmod(fd, mode)  # umask 무관하게 정확한 mode
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temporary, target)
        _fsync_dir(directory)
    finally:
        # 임시파일 정리(`rmSync(force)`): rename이 성공했으면 이미 없다
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def _want(w: PlannedWrite) -> Preimage:
    if w["data"] is None:
        return MappingProxyType({"kind": "missing"})
    return MappingProxyType({"kind": "file", "sha256": sha256(w["data"]), "mode": w["mode"], "size": len(w["data"])})


class Transaction:
    def __init__(self, root: str, scopes: list[str]) -> None:
        """scopes: 쓰기 허용 상대경로 접두(이 밖의 쓰기는 plan 단계에서 거부)"""
        self.root = canonical_root(root)
        self.scopes = tuple(safe_relative(s) for s in scopes)
        # 이 트랜잭션이 발행한 계획만 적용 가능(직렬화·복제 계획 거부)
        self._issued: weakref.WeakKeyDictionary[Plan, str] = weakref.WeakKeyDictionary()

    def plan(self, writes: list[Write]) -> Plan:
        """변경 0건. 모든 사전조건을 확인하고 preimage를 기록한다."""
        ordered = sorted(writes, key=lambda w: utf16_key(w["rel"]))
        rels: dict[str, None] = {}
        for w in ordered:
            safe_relative(w["rel"])
            if w["rel"] in rels:
                raise WikiDeskError(f"중복 경로: {w['rel']}")
            rels[w["rel"]] = None
            if not any(is_below(w["rel"], s) for s in self.scopes):
                raise WikiDeskError(f"쓰기 범위 밖 경로: {w['rel']}")
            mode = w.get("mode")
            if mode is not None and not (is_integer(mode) and 0 <= mode <= _PERMISSION_BITS):
                raise WikiDeskError(f"잘못된 mode: {w['rel']}")
        for rel in rels:
            ancestor = next((other for other in rels if other != rel and rel.startswith(other + "/")), None)
            if ancestor is not None:
                raise WikiDeskError(f"파일/조상 경로 충돌: {ancestor} ↔ {rel}")
        preimages: dict[str, Preimage] = {}
        planned: list[PlannedWrite] = []
        for w in ordered:
            pre = _preimage_of(self.root, w["rel"])
            if w["data"] is None and pre["kind"] == "missing":
                raise WikiDeskError(f"삭제 대상이 없다: {w['rel']}")
            preimages[w["rel"]] = pre
            if w["data"] is None:
                planned.append(MappingProxyType({"rel": w["rel"], "data": None}))
            else:
                mode = w.get("mode")
                if mode is None:
                    mode = pre["mode"] if pre["kind"] == "file" else _DEFAULT_FILE_MODE
                planned.append(MappingProxyType({"rel": w["rel"], "data": bytes(w["data"]), "mode": int(mode)}))
        frozen_writes = tuple(planned)
        frozen_preimages = MappingProxyType(preimages)
        fingerprint = _fingerprint_of(frozen_writes, frozen_preimages)
        plan = Plan(fingerprint=fingerprint, writes=frozen_writes, preimages=frozen_preimages)
        self._issued[plan] = fingerprint
        return plan

    def apply(self, plan: Plan, *, fault: Fault | None = None) -> ApplyResult:
        """적용 직전 preimage 재검증 → 원자 쓰기 → 읽기 재확인. 실패 시 전체 롤백 후 원 예외를 다시 던진다."""
        sealed = self._issued.get(plan) if isinstance(plan, Plan) else None
        if sealed is None:
            raise WikiDeskError("이 트랜잭션이 발행한 계획만 적용할 수 있다")
        if _fingerprint_of(plan.writes, plan.preimages) != sealed or plan.fingerprint != sealed:
            raise WikiDeskError("계획 변조 감지")
        # 변경 전 전수 재검증(경합 감지). 롤백용 원본 바이트도 이때 확보한다.
        original: dict[str, bytes] = {}
        for w in plan.writes:
            now = _preimage_of(self.root, w["rel"])
            if not _same_preimage(now, plan.preimages[w["rel"]]):
                raise WikiDeskError(f"계획 이후 경합 변경: {w['rel']}")
            if now["kind"] == "file":
                original[w["rel"]] = read_regular(self.root, w["rel"])

        created: list[str] = []
        touched: list[str] = []
        result: ApplyResult = {"mutations": 0, "writes": 0, "deletes": 0, "createdDirs": 0}

        def step(rel: str) -> None:
            result["mutations"] += 1
            if fault is not None:
                fault(result["mutations"], rel)

        def ensure_parents(rel: str) -> None:
            parts = rel.split("/")
            for i in range(1, len(parts)):
                dir_rel = "/".join(parts[:i])
                directory = resolve_inside(self.root, dir_rel)
                if _lstat(directory) is not None:
                    continue
                os.mkdir(directory, _DEFAULT_DIR_MODE)
                created.append(dir_rel)
                os.chmod(directory, _DEFAULT_DIR_MODE)
                _fsync_dir(os.path.dirname(directory))
                result["createdDirs"] += 1
                step(dir_rel)

        try:
            for w in plan.writes:
                if w["data"] is None:
                    continue  # 삭제는 쓰기 다음
                if _same_preimage(plan.preimages[w["rel"]], _want(w)):
                    continue  # 동일 → 변경 없음
                ensure_parents(w["rel"])
                touched.append(w["rel"])
                _atomic_write(resolve_inside(self.root, w["rel"]), w["data"], w["mode"])
                result["writes"] += 1
                step(w["rel"])
            for w in (x for x in plan.writes if x["data"] is None):
                target = resolve_inside(self.root, w["rel"])
                touched.append(w["rel"])
                os.unlink(target)
                _fsync_dir(os.path.dirname(target))
                result["deletes"] += 1
                step(w["rel"])
            # 읽기 재확인: 실제 결과가 계획과 다르면 롤백한다.
            for w in plan.writes:
                if not _same_preimage(_preimage_of(self.root, w["rel"]), _want(w)):
                    raise WikiDeskError(f"읽기 재확인 불일치: {w['rel']}")
        except BaseException as failure:
            # 어떤 실패든 롤백한 뒤 원 예외를 다시 던진다(삼키지 않음).
            errors = self._rollback(plan, original, touched, created)
            if errors:
                raise WikiDeskError(f"롤백 불완전: {'; '.join(errors)}") from failure
            raise
        return result

    def _rollback(self, plan: Plan, original: dict[str, bytes], touched: list[str], created: list[str]) -> list[str]:
        """필수 롤백 경로: 단계별 실패를 모아 끝까지 진행하고, 남은 불일치를 보고한다."""
        errors: list[str] = []

        def attempt(label: str, action: Callable[[], None]) -> None:
            try:
                action()
            except Exception as err:
                # 롤백은 끝까지 진행해야 하므로 단계 실패를 모아 호출자에게 보고한다.
                errors.append(f"{label}: {err}")

        def restore(rel: str) -> None:
            pre = plan.preimages[rel]
            target = resolve_inside(self.root, rel)
            if pre["kind"] == "file":
                _atomic_write(target, original[rel], pre["mode"])
            elif _lstat(target) is not None:
                os.unlink(target)
                _fsync_dir(os.path.dirname(target))

        def remove_dir(rel: str) -> None:
            directory = resolve_inside(self.root, rel)
            os.rmdir(directory)
            _fsync_dir(os.path.dirname(directory))

        def check_restored(rel: str) -> None:
            if not _same_preimage(_preimage_of(self.root, rel), plan.preimages[rel]):
                raise WikiDeskError("preimage 불일치")

        for rel in reversed(touched):
            attempt(rel, lambda rel=rel: restore(rel))
        for rel in reversed(created):
            attempt(rel, lambda rel=rel: remove_dir(rel))
        for w in plan.writes:
            attempt(f"복원 확인 {w['rel']}", lambda rel=w["rel"]: check_restored(rel))
        return errors
