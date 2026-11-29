# Bounded backend diagnostic probes

These scripts diagnose the local synthetic pilot. They cannot be pointed at an external HTTP target: each Python script creates a temporary database and starts the actual handler on `127.0.0.1`. They do not modify application files or existing databases, and do not save generated credentials or database files in the repository.

**They are not production load tests and do not establish supported user counts.** The generator and server share a host; the concurrency probe also shares a process. There is no WAN, TLS ingress, independent generator, production storage, browser rendering, failover or durability measurement. Timing changes with the host and runtime. Scripts intentionally have small limits and do not run as throughput gates in ordinary CI.

## Run on a local synthetic checkout

Use Python 3.12 and Node.js. `data_growth.py` uses POSIX `SIGALRM`; run it on Linux or another supported POSIX environment. No third-party Python or npm packages are required.

From the repository root:

```sh
probe_dir="$(mktemp -d)"
python3 -B tests/performance/data_growth.py --repo . --output "$probe_dir/data-growth.json"
python3 -B tests/performance/concurrency_probe.py --repository . --output "$probe_dir/concurrency.json"
node tests/performance/money_integer_boundary.js > "$probe_dir/money-integer.json"
```

Run timing probes one at a time on an otherwise idle machine. Keep the outputs with the source fingerprints and environment. A smoke run can use `--scales 100 --repeats 1` for the growth script. Do not turn the tiny loopback experiment into a live load test by replacing its fixed loopback destination.

## What each probe measures

| Script | Work and bounds | Interpretation |
|---|---|---|
| `data_growth.py` | Fresh 100/1,000/5,000-record fixtures per main module, at most 100 MiB per database; default 50-second budget per scale; 10-second socket timeout; one SQL-traced sample plus three untraced samples per endpoint | Query amplification, uncompressed JSON size, serial endpoint timings, query plans, financial fixture reconciliation and selected cross-project denials |
| `concurrency_probe.py` | Fresh database with 100 read tasks; 128 requests per phase; 1/4/16/32 concurrent clients for reads and independent-task writes; 3-second socket timeout; 55-second measured-work budget | Descriptive p50/p95/max, TCP-connect timing, HTTP/transport outcomes and final write-event reconciliation; not statistically reliable p99 or capacity |
| `money_integer_boundary.js` | Pure arithmetic/JSON example with 9,008 individually valid amounts | Future aggregate precision contract; does not claim a current per-obligation UI bug |

The growth fixture writes deterministic synthetic rows directly to seed the database. That setup is not a write API, migration or import performance test. Its manager refresh aggregate adds 14 **sequential** endpoint measurements. A browser fires those calls concurrently, so the aggregate timing is not page-load latency. The query count includes authentication SELECTs but excludes PRAGMAs, transaction commands, seed and login. Query text in output is normalized; session/token queries are omitted from examples.

The concurrency probe is closed-loop and creates a fresh TCP connection for each request. Slow responses reduce its offered rate; it cannot reveal open-arrival overload capacity. Request latency includes connection failures as well as successes. Authentication is outside the timing loop. The script records achieved request completion rate only as a description of that run; do not use it to promise production throughput.

## Archived baseline

The [29 November growth result](../../docs/benchmarks/2026-11-29-data-growth.json) and [connection result](../../docs/benchmarks/2026-11-29-concurrency.json) were measured against application source equivalent to published commit `04681cf73a869be21a8a7cb528934be09a4dae96`, before the two request-boundary fixes in this PR. Source SHA-256 values are included. The baseline was verified against GitHub blob hashes. The [money result](../../docs/benchmarks/2026-11-29-money-integer.json) is a pure calculation.

To reproduce source conditions exactly, supply a checkout of that commit to `--repo`/`--repository`. `data_growth.py --source-ref` is only a caller-supplied label; it does not fetch or verify a Git ref. The default is `working-tree`, and recorded hashes identify the source that actually ran. Do not overwrite the archived baseline with results from a different source/environment.

Future production acceptance needs the separate staged workload, data, fairness, failure and recovery gates in the [production plan](../../docs/production-capacity-plan.md). Correctness CI and these small probes are different evidence.
