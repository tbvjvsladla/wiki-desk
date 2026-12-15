# 색인·질의 마이크로 벤치(unittest 발견 패턴 밖). 실행: python3 tests/probe_perf.py [repoDir] [commit]
# 실제 코퍼스를 git show로 읽기 전용 적재하고, 목표 규모(문서 수·바이트)까지 복제 확장한다.
import hashlib
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from index import build_index, load_or_rebuild, score_query, term_weights  # noqa: E402
from jscompat import decode_utf8, stringify, utf8  # noqa: E402
from query import find_spans  # noqa: E402
from tokenize_ import query_tokens  # noqa: E402
from tree import heading_tree  # noqa: E402

# 사용: python3 tests/probe_perf.py <git 저장소> <커밋> <원문 루트(쉼표 구분)> <질의>... — 코퍼스는 그 커밋의 루트 아래 md
USAGE = "사용법: python3 tests/probe_perf.py <git 저장소> <커밋> <원문 루트(쉼표 구분)> <질의>..."
# 측정 목표 규모(문서 수·바이트). 실코퍼스가 이보다 작으면 복제본으로 채운다
TARGET_DOCS = 250
TARGET_BYTES = 3.5e6
# 반복 측정 횟수(중앙값 사용)
REPEAT = 7
CFG = {
    "bm25_k1": 1.2,
    "bm25_b": 0.75,
    "field_boost": {"title": 3, "heading": 2, "meta": 1.5, "body": 1},
    "authority_weight": 0.1,
    "span_max_lines": 40,
    "result_limit": 10,
    "spans_per_result": 3,
    # TS 벤치 설정에는 이 키가 없다(undefined = 거짓). PY dict 접근을 위해 같은 의미의 False를 둔다
    "span_group_coverage": False,
}


def git(repo, *args):
    return decode_utf8(subprocess.run(["git", "-C", repo, *args], capture_output=True, check=True).stdout)


def to_doc(path, text):
    lines = text.split("\n")
    # 벤치 전용 간이 frontmatter 판정(정식 판정은 frontmatter.py 몫)
    close = lines.index("---", 1) if lines[0] == "---" and "---" in lines[1:] else -1
    body_start_line = close + 2 if close > 0 else 1
    title = next((line[2:] for line in lines if line.startswith("# ")), path)
    return {"path": path, "sha256": hashlib.sha256(utf8(text)).hexdigest(), "title": title, "metaText": path,
            "lines": lines, "bodyStartLine": body_start_line, "authorityRank": 0}


def median(xs):
    s = sorted(xs)
    return s[len(s) // 2]


def timed(fn):
    t0 = time.perf_counter()
    r = fn()
    return r, (time.perf_counter() - t0) * 1000


def main(argv):
    if len(argv) < 4:
        raise SystemExit(USAGE)
    repo, commit, roots, *query_args = argv
    # 질의 인자 1개 = 질의 1건. "|"로 나누면 같은 질의의 OR 변형(--terms 여러 개와 같다)
    queries = [q.split("|") for q in query_args]

    listed = git(repo, "ls-tree", "-r", "--name-only", "-z", commit, "--", *roots.split(","))
    paths = [p for p in listed.split("\0") if p.endswith(".md")]
    real = [to_doc(p, git(repo, "show", f"{commit}:{p}")) for p in paths]
    real_bytes = sum(len(utf8("\n".join(d["lines"]))) for d in real)
    docs = list(real)
    size = real_bytes
    copy = 1
    while len(docs) < TARGET_DOCS or size < TARGET_BYTES:
        for d in real:
            # 복제본 해시도 캐시 형식(64자리 16진수)을 지켜야 캐시 재사용이 측정된다
            docs.append({**d, "path": f"copy{copy}/{d['path']}",
                         "sha256": hashlib.sha256(utf8(f"{d['sha256']}-{copy}")).hexdigest()})
            size += len(utf8("\n".join(d["lines"])))
            if len(docs) >= TARGET_DOCS and size >= TARGET_BYTES:
                break
        copy += 1
    print(f"실코퍼스 {len(real)}건 {real_bytes / 1e6:.2f}MB → 벤치 {len(docs)}건 {size / 1e6:.2f}MB")

    builds = []
    index = build_index(docs)
    for _ in range(REPEAT):
        index, ms = timed(lambda: build_index(docs))
        builds.append(ms)
    print(f"buildIndex 중앙값 {median(builds):.0f}ms (어휘 {len(index['postings'])})")

    cold, cold_ms = timed(lambda: load_or_rebuild(None, docs))
    print(f"loadOrRebuild(캐시 없음) {cold_ms:.0f}ms, 캐시 JSON {len(cold['json']) / 1e6:.2f}MB")
    warm_ms = median([timed(lambda: load_or_rebuild(cold["json"], docs))[1] for _ in range(REPEAT)])
    print(f"loadOrRebuild(캐시 적중) 중앙값 {warm_ms:.0f}ms")
    edited = [{**d, "sha256": "f" * 64} if i == 0 else d for i, d in enumerate(docs)]
    inc, inc_ms = timed(lambda: load_or_rebuild(cold["json"], edited))
    print(f"loadOrRebuild(1건 변경) {inc_ms:.0f}ms rebuilt={len(inc['rebuilt'])}")

    for q in queries:
        def run(q=q):
            w = term_weights(index, query_tokens(q))
            hits = score_query(index, w, CFG)[:CFG["result_limit"]]
            by_path = {d["path"]: d for d in docs}
            out = []
            for h in hits:
                d = by_path[h["path"]]
                out.append({"path": h["path"], "spans": len(find_spans(d, heading_tree(d["lines"], d["bodyStartLine"]), w, CFG))})
            return out

        run()
        ms = median([timed(run)[1] for _ in range(REPEAT)])
        top = [f"{r['path']}({r['spans']})" for r in run()[:3]]
        print(f"질의 {stringify(q)} 중앙값 {ms:.1f}ms 상위: {', '.join(top)}")


if __name__ == "__main__":
    main(sys.argv[1:])
