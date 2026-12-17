# How much can jemalloc tuning speed up DuckDB on TPC-H?

DuckDB v2.0.1 (submodule `duckdb/`, commit `8d78114e90`, built from source), TPC-H SF10,
AMD Ryzen 9 9900X (12C/24T), 59 GB RAM, Linux 7.0, gcc 15.2.

**Answer: about 4–5% end to end at SF10.** That is close to the ceiling, because only about
6–7% of CPU time is allocator-related to begin with.

| config | 22-query total | vs stock | peak RSS |
|---|---|---|---|
| stock v2.0.1 | 1.189 s | — | 3.13 GB |
| stock binary + `dirty_decay_ms:-1` (env var only) | 1.165 s | +2.1% | 4.01 GB |
| `OVERRIDE_NEW_DELETE` build + `dirty_decay_ms:-1` | 1.145 s | **+3.8%** | 3.67 GB |
| feature build (THP + getcpu) + new/delete + `thp:always,metadata_thp:always,dirty_decay_ms:30000,tcache_max:262144,background_thread:true` | 1.129 s | **+5.3%** | 4.57 GB |

The noise floor is ±0.3%: an identical duplicate of the stock config measured 0.3% off.
The min–max spread across rounds is about 1%.

## Method

- `bench/build_variants.sh` builds five binaries from the same source. They differ only in
  how jemalloc is compiled and linked:
  - `release`: stock.
  - `feat`: jemalloc built with `JEMALLOC_HAVE_MADVISE_HUGE` + `JEMALLOC_HAVE_SCHED_GETCPU`.
    DuckDB's vendored config leaves both off, so the stock build rejects `thp`,
    `metadata_thp`, `hpa` and `percpu_arena`.
  - `newdel`: `OVERRIDE_NEW_DELETE=1`, so C++ `new`/`delete` also go to jemalloc. In stock
    builds they go to glibc malloc.
  - `feat_newdel`: both of the above.
  - `nojemalloc`: glibc only.
- Runtime jemalloc options are set through the `DUCKDB_JE_MALLOC_CONF` env var. It overrides
  DuckDB's compiled-in `malloc_conf`, which is
  `oversize_threshold:256M,dirty_decay_ms:5000,muzzy_decay_ms:0,narenas:<ncpu>,max_background_threads:1`.
  The harness always adds `abort_conf:true`, so a misspelled or unsupported option fails
  loudly instead of being silently ignored.
- `bench/run_tpch.py`:
  - Each process opens `data/tpch_sf10.duckdb` read-only, runs one untimed warm-up pass of
    Q1–Q22, then 3 timed passes.
  - Per-query time is the median of the 3 passes; a run's score is the sum over the 22 queries.
  - Configs are interleaved over 5–7 rounds, each in a fresh process, and the score per config
    is the median over rounds.
- `bench/summarize.py` produces the tables. Raw data is in `results/`.

## Full SF10 sweep (`results/sf10_sweep.json`, 5 rounds)

Positive = faster than stock.

| knob | vs stock | notes |
|---|---|---|
| `dirty_decay_ms:30000` / `:-1` | +2.9% / +2.8% | the single most useful knob; RSS +20–28% |
| feat + newdel + `thp:always,metadata_thp:always` | +2.6% | |
| `tcache_max:256K` (1M, 8M) | +1.2% (+0.7, +0.8) | |
| `allocator_background_threads=true` (DuckDB setting) / `background_thread:true` | +1.2% / +0.9% | |
| `muzzy_decay_ms:5000` | +1.0% | |
| glibc malloc instead of jemalloc | +0.7% | at SF10, jemalloc isn't buying much speed |
| `narenas` 12/48/96, `percpu_arena`, `cache_oblivious:false`, THP alone, `metadata_thp` alone, new/delete alone, `allocator_flush_threshold` | within ±1% | noise |
| `hpa:true` | −1.9% | |
| `oversize_threshold:8M` | −3.1% | |
| `tcache:false` | −3.6% | |
| `lg_extent_max_active_fit:0` | −8.6% | RSS 5.3 GB |
| `dirty_decay_ms:0` | −13.4% | 8M page faults vs 1.8M |

The combinations are in `results/sf10_combos.json` (7 rounds). Gains from decay, new/delete
and THP roughly add up. Per query, the gains spread evenly: +2–10% on most queries, with
none slower except Q16 under THP. Q16 gains +12% with new/delete + no decay, but 0 to −4%
once THP is on.

## Why the ceiling is low (perf, stock vs best)

| CPU share | stock | best |
|---|---|---|
| kernel page faults / page zeroing (`kernel_init_pages`, memcg) | 3.5% | 1.4% |
| glibc malloc (C++ `new`/`delete`, which bypass jemalloc in stock builds) | 1.4% | 0.6% |
| jemalloc itself | 1.1% | 1.3% |
| memset/memcpy | 2.4% | 3.4% |
| query work | 88% | 91% |

- **The cost is not jemalloc's own code (about 1%).** It is pages being returned to the
  kernel and faulted back in.
- **Stock config:** with the 5 s dirty decay, jemalloc keeps purging memory between queries,
  and the next query faults it back in.
- **Fixes:** keep dirty pages (longer decay), use huge pages (5× fewer faults), and route C++
  allocations to jemalloc too.
- **DuckDB's own flushing doesn't matter here.** It calls `arena.<all>.purge` only under
  memory pressure, which SF10 never reaches. Its 0.5 s-idle thread flush rarely fires during
  back-to-back queries.

## Caveats and recommendations

- **Never-decay is risky in a long-lived process.** `dirty_decay_ms:-1` means memory goes
  back to the OS only when DuckDB force-purges under memory pressure. 30 s gives the same
  speedup here and still returns memory eventually.
- **Memory cost:** the gains cost 15–45% higher peak RSS.
- **Zero-rebuild option:** with the stock binary, `DUCKDB_JE_MALLOC_CONF=dirty_decay_ms:30000`
  gets about +2–3%.
- **Rebuild options:** add `OVERRIDE_NEW_DELETE=1` for +4%, and the THP compile flags as well
  for +5%.
- **Measurement limits:**
  - SF10 queries are short (8–170 ms) and the CLI timer has 1 ms resolution, so per-query
    numbers are coarse. The 22-query totals are stable.
  - All runs are hot, with data already in memory.
  - Larger scale factors put more pressure on the allocator and are untested here.
- **Kernel setting:** this kernel has `CONFIG_INIT_ON_ALLOC_DEFAULT_ON=y`, so the kernel zeroes
  every page it hands out (`kernel_init_pages`). That is an OS setting, not an allocator one,
  and it was left alone.

## Reproduce

```sh
git submodule update --init                 # pinned to v2.0.1
bench/build_variants.sh                      # builds duckdb/build/{release,feat,newdel,feat_newdel,nojemalloc}
mkdir -p data && duckdb/build/release/duckdb data/tpch_sf10.duckdb -c "CALL dbgen(sf=10)"
python3 bench/run_tpch.py --configs bench/configs_all.json --db data/tpch_sf10.duckdb \
    --binary duckdb/build/release/duckdb --rounds 5 --reps 3 --out results/sf10_sweep.json
python3 bench/summarize.py results/sf10_sweep.json --per-query
```
