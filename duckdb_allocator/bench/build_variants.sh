#!/usr/bin/env bash
# Build DuckDB variants that differ only in how jemalloc is compiled/linked.
# Usage: bench/build_variants.sh [variant...]   (default: all)
#   release   - stock v2.0.1 release build (bundled jemalloc, stock config)
#   feat      - jemalloc compiled with JEMALLOC_HAVE_MADVISE_HUGE and
#               JEMALLOC_HAVE_SCHED_GETCPU, which DuckDB's vendored config leaves
#               off. They unlock the thp / metadata_thp / hpa and percpu_arena
#               runtime options (rejected by the stock build).
#   newdel    - OVERRIDE_NEW_DELETE: C++ new/delete also go through jemalloc
#   feat_newdel- both of the above
#   nojemalloc- ENABLE_JEMALLOC=0, i.e. glibc malloc (reference point)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/duckdb"
variants=("$@")
FEAT="-D_GNU_SOURCE -DJEMALLOC_HAVE_MADVISE_HUGE -DJEMALLOC_HAVE_SCHED_GETCPU"
[ ${#variants[@]} -eq 0 ] && variants=(release feat newdel feat_newdel nojemalloc)

for v in "${variants[@]}"; do
  extra=()
  case "$v" in
    release)    ;;
    feat)       extra=("-DCMAKE_C_FLAGS=$FEAT") ;;
    newdel)     extra=(-DOVERRIDE_NEW_DELETE=1) ;;
    feat_newdel) extra=("-DCMAKE_C_FLAGS=$FEAT" -DOVERRIDE_NEW_DELETE=1) ;;
    nojemalloc) extra=(-DENABLE_JEMALLOC=0) ;;
    *) echo "unknown variant $v"; exit 1 ;;
  esac
  dir="$SRC/build/$v"
  mkdir -p "$dir"
  ( cd "$SRC" && python3 scripts/sync_out_of_tree_extensions.py --build-extensions ";tpch" --output-dir "$dir" >/dev/null )
  ( cd "$dir" && cmake -G Ninja -DBUILD_EXTENSIONS=";tpch" -DLINK_CORE_EXTENSIONS=ON \
      -DSTATICALLY_LINK_EXTENSIONS="" -DDUCKDB_CAPABILITIES="" -DCMAKE_BUILD_TYPE=Release \
      "${extra[@]}" "$SRC" >/dev/null && cmake --build . --config Release --target shell )
  echo "built $v -> $dir/duckdb"
done
