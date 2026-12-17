#!/usr/bin/env python3
"""Summarize one or more run_tpch.py result files against a baseline config."""
import argparse
import json
import statistics


def geomean(xs):
    p = 1.0
    for x in xs:
        p *= x
    return p ** (1 / len(xs))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--baseline", default="baseline")
    ap.add_argument("--per-query", action="store_true")
    args = ap.parse_args()

    for path in args.files:
        d = json.load(open(path))
        res = d["results"]
        if not res.get(args.baseline):
            print(f"{path}: no baseline '{args.baseline}' results")
            continue
        base_runs = res[args.baseline]
        queries = list(base_runs[0]["per_query"].keys())
        base_q = {q: statistics.median(r["per_query"][q] for r in base_runs) for q in queries}
        base_total = statistics.median(r["total"] for r in base_runs)
        print(f"\n== {path} ({d['db']}, {len(base_runs)} rounds x {d['reps']} reps) ==")
        print(f"{'config':<34}{'median s':>9}{'min s':>8}{'max s':>8}{'vs base':>9}{'geo q':>8}{'RSS GB':>8}")
        rows = []
        for name, runs in res.items():
            if not runs:
                continue
            tot = [r["total"] for r in runs]
            qmed = {q: statistics.median(r["per_query"][q] for r in runs) for q in queries}
            geo = geomean([base_q[q] / qmed[q] for q in queries])
            rss = statistics.median(r["maxrss_kb"] for r in runs) / 1e6
            rows.append((name, statistics.median(tot), min(tot), max(tot), geo, rss, qmed))
        for name, med, mn, mx, geo, rss, _ in sorted(rows, key=lambda r: r[1]):
            print(f"{name:<34}{med:9.3f}{mn:8.3f}{mx:8.3f}{(base_total/med-1)*100:+8.1f}%{(geo-1)*100:+7.1f}%{rss:8.2f}")
        if args.per_query:
            names = [r[0] for r in sorted(rows, key=lambda r: r[1])]
            print("\nper-query speedup vs baseline (%):")
            print("q   " + "".join(f"{n[:14]:>15}" for n in names))
            for q in queries:
                cells = "".join(f"{(base_q[q]/r[6][q]-1)*100:+15.1f}" for r in sorted(rows, key=lambda r: r[1]))
                print(f"{q:<4}{cells}")


if __name__ == "__main__":
    main()
