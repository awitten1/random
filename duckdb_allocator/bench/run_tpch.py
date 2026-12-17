#!/usr/bin/env python3
"""Run TPC-H on a DuckDB CLI binary under different jemalloc configurations.

Each (config, round) pair is a fresh duckdb process, so jemalloc's
DUCKDB_JE_MALLOC_CONF is re-read every time. Configs are interleaved round by
round so slow drift (thermals, background load) spreads evenly across them.

Per process: one untimed warm-up pass over all 22 queries, then `--reps` timed
passes. For each query we keep the median of the timed passes; a run's score
is the sum of those medians, and a config's score is the median over rounds.
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time

TIMER_RE = re.compile(r"Run Time \(s\): real ([0-9.]+) user ([0-9.]+) sys ([0-9.]+)")


def load_configs(path):
    with open(path) as f:
        return json.load(f)


def build_script(cfg, reps, queries):
    lines = [".mode trash"]
    for s in cfg.get("settings", []):
        lines.append(s.rstrip(";") + ";")
    for q in queries:  # warm-up, untimed
        lines.append(f"PRAGMA tpch({q});")
    lines.append(".timer on")
    for _ in range(reps):
        for q in queries:
            lines.append(f"PRAGMA tpch({q});")
    return "\n".join(lines) + "\n"


def run_once(cfg, db, reps, queries, default_binary):
    binary = cfg.get("binary", default_binary)
    env = dict(os.environ)
    env.pop("DUCKDB_JE_MALLOC_CONF", None)
    if cfg.get("malloc_conf"):
        # abort_conf makes jemalloc abort on a misspelled/unsupported option
        # instead of silently ignoring it.
        env["DUCKDB_JE_MALLOC_CONF"] = "abort_conf:true," + cfg["malloc_conf"]
    env.update(cfg.get("env", {}))
    script = build_script(cfg, reps, queries)
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False) as f:
        f.write(script)
        script_path = f.name
    cmd = ["/usr/bin/time", "-f", "MAXRSS_KB=%M", binary, "-no-agent", "-readonly", db, "-f", script_path]
    t0 = time.perf_counter()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    wall = time.perf_counter() - t0
    os.unlink(script_path)
    if p.returncode != 0:
        raise RuntimeError(f"{cfg['name']}: exit {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    times = [float(m.group(1)) for m in TIMER_RE.finditer(p.stdout + p.stderr)]
    if len(times) != reps * len(queries):
        raise RuntimeError(f"{cfg['name']}: expected {reps*len(queries)} timings, got {len(times)}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    rss = int(re.search(r"MAXRSS_KB=(\d+)", p.stderr).group(1))
    per_query = {}
    for i, q in enumerate(queries):
        per_query[q] = statistics.median(times[r * len(queries) + i] for r in range(reps))
    return {"per_query": per_query, "total": sum(per_query.values()), "maxrss_kb": rss, "wall": wall}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", required=True)
    ap.add_argument("--only", default="", help="comma-separated config names")
    ap.add_argument("--db", required=True)
    ap.add_argument("--binary", default=None)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--queries", default="1-22")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    a, b = args.queries.split("-") if "-" in args.queries else (args.queries, args.queries)
    queries = list(range(int(a), int(b) + 1))
    configs = load_configs(args.configs)
    if args.only:
        wanted = args.only.split(",")
        configs = [c for c in configs if c["name"] in wanted]
        missing = set(wanted) - {c["name"] for c in configs}
        if missing:
            sys.exit(f"unknown configs: {missing}")

    results = {c["name"]: [] for c in configs}
    for r in range(args.rounds):
        order = configs if r % 2 == 0 else list(reversed(configs))
        for cfg in order:
            res = run_once(cfg, args.db, args.reps, queries, args.binary)
            results[cfg["name"]].append(res)
            print(f"round {r} {cfg['name']:<32} total={res['total']:.3f}s rss={res['maxrss_kb']/1e6:.2f}GB", flush=True)
        with open(args.out, "w") as f:
            json.dump({"db": args.db, "reps": args.reps, "configs": configs, "results": results}, f, indent=1)


if __name__ == "__main__":
    main()
