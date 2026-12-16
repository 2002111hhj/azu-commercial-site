#!/usr/bin/env python3
"""Low-peak capacity test for Tokyo 2vCPU/1GiB. Run off-peak only.
Usage: python3 azu-loadtest.py [base_url] [concurrency] [requests]
Thresholds (P0): p95 catalog < 800ms, error rate < 1%, no SQLite lock errors.
Degradation if exceeded: AZU_STATS_ENABLED=0, raise AZU_CATALOG_CACHE_SECONDS,
keep single uvicorn worker (more workers = more RAM + SQLite contention)."""
import concurrent.futures, statistics, sys, time, urllib.request
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
CONC = int(sys.argv[2]) if len(sys.argv) > 2 else 10
N = int(sys.argv[3]) if len(sys.argv) > 3 else 100
PATHS = ["/api/health", "/api/products", "/api/services"]
def one(i):
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(BASE + PATHS[i % len(PATHS)], timeout=10) as r:
            r.read(); return (time.perf_counter() - t0) * 1000, r.status, ""
    except Exception as e:
        return (time.perf_counter() - t0) * 1000, 0, str(e)[:120]
with concurrent.futures.ThreadPoolExecutor(max_workers=CONC) as ex:
    results = list(ex.map(one, range(N)))
lat = sorted(r[0] for r in results); errs = [r for r in results if r[1] != 200]
p50 = statistics.median(lat); p95 = lat[int(len(lat) * 0.95) - 1]
print(f"requests={N} concurrency={CONC} errors={len(errs)} p50_ms={p50:.1f} p95_ms={p95:.1f} max_ms={lat[-1]:.1f}")
for e in errs[:5]: print("ERR", e)
ok = p95 < 800 and len(errs) / max(N, 1) < 0.01
print("LOADTEST_OK" if ok else "LOADTEST_OVER_THRESHOLD degrade: AZU_STATS_ENABLED=0, raise catalog cache, check memory/SQLite locks")
sys.exit(0 if ok else 1)
