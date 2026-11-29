# Bounded backend diagnostic probes

These scripts diagnose the local synthetic pilot. They cannot be pointed at an external HTTP target: each Python script creates a temporary database and starts the actual handler on `127.0.0.1`. They do not modify application files or existing databases, and do not save generated credentials or database files in the repository.

**They are not production load tests and do not establish supported user counts.** The generator and server share a host; the concurrency probe also shares a process. There is no WAN, TLS ingress, independent generator, production storage, browser rendering, failover or durability measurement. Timing changes with the host and runtime. Scripts intentionally have small limits and do not run as throughput gates in ordinary CI.

## Run on a local synthetic checkout

Use Python 3.12 and Node.js. The growth/read probes use POSIX `SIGALRM`; run them on Linux or another supported POSIX environment. No third-party Python or npm packages are required.

From the repository root:

```sh
probe_dir="$(mktemp -d)"
python3 -B tests/performance/bounded_reads.py --repo . --output "$probe_dir/bounded-reads.json"
python3 -B tests/performance/concurrency_probe.py --repository . --output "$probe_dir/concurrency.json"
node tests/performance/money_integer_boundary.js > "$probe_dir/money-integer.json"
```

Run timing probes one at a time on an otherwise idle machine. Keep the outputs with the source fingerprints and environment. A smoke run can use `--scales 100` for the bounded-read script. Do not turn the tiny loopback experiment into a live load test by replacing its fixed loopback destination.

`data_growth.py` is retained for reproducing the **historical full-list API**. Supply a checkout of baseline `04681cf73a869be21a8a7cb528934be09a4dae96` to its `--repo` argument. Use `bounded_reads.py` for the current paginated API; it reuses the same synthetic fixture and records first-page work without downloading the entire dataset.

## What each probe measures

| Script | Work and bounds | Interpretation |
|---|---|---|
| `bounded_reads.py` | Fresh 100/1,000/5,000-record fixtures per main module; 55-second budget per scale; default 50-row pages; one traced sample and three timing samples per selected endpoint | Whether first-page query count and response size stay bounded as stored data grows; verifies finance balances and source stability |
| `data_growth.py` | Historical API only: fresh 100/1,000/5,000-record fixtures per main module, at most 100 MiB per database; default 50-second budget per scale; 10-second socket timeout | Original full-list query amplification, uncompressed JSON size, serial endpoint timings, query plans, financial reconciliation and selected cross-project denials |
| `concurrency_probe.py` | Fresh database with 100 read tasks; 128 requests per phase; 1/4/16/32 concurrent clients for reads and independent-task writes; 3-second socket timeout; 55-second measured-work budget | Descriptive p50/p95/max, TCP-connect timing, HTTP/transport outcomes and final write-event reconciliation; not statistically reliable p99 or capacity |
| `money_integer_boundary.js` | Pure arithmetic/JSON example with 9,008 individually valid amounts | Future aggregate precision contract; does not claim a current per-obligation UI bug |

The shared growth fixture writes deterministic synthetic rows directly to seed the database. That setup is not a write API, migration or import performance test. The historical manager refresh aggregate adds 14 **sequential** endpoint measurements. A browser fired those calls concurrently, so the aggregate timing is not page-load latency. The current read probe measures individual bounded pages; comparing its bytes with the historical full-list result compares different, explicitly documented response contracts. Neither probe establishes browser speed or production capacity. Query counts include authentication SELECTs but exclude PRAGMAs, transaction commands, seed and login. A fixed statement count does not imply a fixed number of rows examined, especially for inbox counts/search.

The concurrency probe is closed-loop and creates a fresh TCP connection for each request. Slow responses reduce its offered rate; it cannot reveal open-arrival overload capacity. Request latency includes connection failures as well as successes. Authentication is outside the timing loop. The script records achieved request completion rate only as a description of that run; do not use it to promise production throughput.

## Archived baseline

The [bounded-read result](../../docs/benchmarks/2026-11-29-bounded-reads.json) records the paginated API, with Python source fingerprints and constant sampled query counts at 100/1,000/5,000 records. Its browser/frontend behavior is verified separately by the candidate's browser CI; the API probe does not execute JavaScript.

The [29 November growth result](../../docs/benchmarks/2026-11-29-data-growth.json) and [connection result](../../docs/benchmarks/2026-11-29-concurrency.json) were measured against application source equivalent to published commit `04681cf73a869be21a8a7cb528934be09a4dae96`, before the request-boundary fixes in PR #10 and the paginated API. Source SHA-256 values are included. The baseline was verified against GitHub blob hashes. The [money result](../../docs/benchmarks/2026-11-29-money-integer.json) is a pure calculation.

To reproduce source conditions exactly, supply a checkout of that commit to `--repo`/`--repository`. `data_growth.py --source-ref` is only a caller-supplied label; it does not fetch or verify a Git ref. The default is `working-tree`, and recorded hashes identify the source that actually ran. Do not overwrite the archived baseline with results from a different source/environment.

Future production acceptance needs the separate staged workload, data, fairness, failure and recovery gates in the [production plan](../../docs/production-capacity-plan.md). Correctness CI and these small probes are different evidence.
