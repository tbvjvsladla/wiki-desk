# 1회성 증빙 스크립트(unittest 대상 아님): OKF 공식 예제 전부를 왕복해 무손실을 확인한다.
# 사용: python3 tests/probe_okf_roundtrip.py <knowledge-catalog/okf 경로>
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from frontmatter import body_text, split_frontmatter  # noqa: E402
from jscompat import decode_utf8, readdir, stringify, utf16_key  # noqa: E402
from okf import check_concept, round_trip  # noqa: E402


def main() -> int:
    base = sys.argv[1]
    files: list[str] = []

    def walk(d: str) -> None:
        for e in readdir(d):
            p = os.path.join(d, e.name)
            if e.is_dir(follow_symlinks=False):
                walk(p)
            elif e.name.endswith(".md"):
                files.append(p)

    for sub in ("bundles", "samples"):
        walk(os.path.join(base, sub))
    ok = 0
    with_fm = 0
    failures: list[str] = []
    okf_issues: list[str] = []
    for f in sorted(files, key=utf16_key):
        with open(f, "rb") as fh:
            text = decode_utf8(fh.read())
        before = split_frontmatter(text)
        out = round_trip(text)
        after = split_frontmatter(out)
        if before["kind"] != "none":
            with_fm += 1
        if before["kind"] == "error":
            raise AssertionError(f"파싱 실패: {f}")
        if before["kind"] == "ok" and after["kind"] == "ok":
            same = (stringify(after["data"]) == stringify(before["data"])
                    and body_text(out, after) == body_text(text, before))
        else:
            same = out == text
        if same:
            ok += 1
        else:
            failures.append(os.path.relpath(f, base))
        root = os.path.join(base, "bundles" if "/bundles/" in f else "samples")
        rel = "/".join(os.path.relpath(f, root).split(os.sep)[1:])
        for i in check_concept(text, rel):
            okf_issues.append(f"{os.path.relpath(f, base)}: {i['code']}")
    out_json = stringify({"total": len(files), "with_frontmatter": with_fm, "roundtrip_ok": ok, "failures": failures,
                          "okf_issues": okf_issues}, 2)
    sys.stdout.buffer.write((out_json + "\n").encode("utf-8"))
    sys.stdout.flush()
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
