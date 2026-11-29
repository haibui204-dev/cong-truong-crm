#!/usr/bin/env python3
"""Bounded, synthetic localhost read-path microbenchmark for the CRM sandbox.

No application files or existing databases are modified. Each scale creates a
temporary database, seeds deterministic business rows through SQL, starts the
actual loopback HTTP handler, and deletes the database afterwards. Seed writes
are not a test of the write API. Results are not production-capacity estimates.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import argparse
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import signal
import sqlite3
import statistics
import sys
import tempfile
import threading
import time


def identifier(kind, index):
    return f"{kind:02x}{index:022x}"


def seed(P, path, scale):
    credentials = P.init(path)
    epoch = 1795953600
    task_rows, audit_rows, proposals, revisions, decisions = [], [], [], [], []
    technical, technical_revisions, technical_decisions = [], [], []
    cases, case_events, commercial, commercial_revisions, commercial_events = [], [], [], [], []
    travel, correspondence, obligations, payments = [], [], [], []
    supplier = identifier(9, 1)
    for i in range(1, scale + 1):
        due = f"2026-12-{i % 28 + 1:02d}"
        task_id = identifier(1, i)
        status = ("todo", "doing", "blocked", "done")[i % 4]
        version = 1 if status == "todo" else 2
        task_rows.append((task_id, "A", f"Công việc mẫu {i:05d}", "Phạm vi mô phỏng " * 5,
                          "Đầu ra mô phỏng " * 4, due, "site-a", status, version))
        audit_rows.append(("A", task_id, "pm-a", "assigned", None, "todo", 1, epoch + i))
        if version == 2:
            audit_rows.append(("A", task_id, "site-a", "status_changed", "todo", status, 2, epoch + i + 1))

        proposal_id = identifier(2, i)
        state = ("approved", "submitted", "returned")[i % 3]
        version = 4 if state == "submitted" else 5
        title = f"Đề xuất mẫu {i:05d}"
        proposals.append((proposal_id, "A", "site-a", title, "Căn cứ mô phỏng " * 5,
                          900000, state, version, 2))
        for revision in (1, 2):
            revisions.append((proposal_id, revision, title, "Căn cứ mô phỏng " * 5, 900000, epoch + i + revision))
        decisions.append((proposal_id, 1, "pm-a", "returned", "Bổ sung căn cứ mẫu", epoch + i + 2))
        if state != "submitted":
            decisions.append((proposal_id, 2, "pm-a", state, "Quyết định mẫu", epoch + i + 4))
        if i % 6 == 0:
            obligation_id = identifier(8, i)
            obligations.append(("A", obligation_id, proposal_id, 2, supplier, 900000, "pm-a", epoch + i + 5))
            payments.extend(("A", obligation_id, f"MAU-CHI-{i}-{part}", 300000, "pm-a", epoch + i + 5 + part)
                            for part in (1, 2))

        technical_id = identifier(3, i)
        technical_state = "approved" if i % 2 == 0 else "submitted"
        technical.append((technical_id, "A", "site-a", f"Nghiệm thu mẫu {i:05d}", "acceptance", due,
                          2, 5 if technical_state == "approved" else 4, technical_state))
        for revision in (1, 2):
            technical_revisions.append((technical_id, revision, f"MAU-KT-{i}-{revision}",
                                        "Phạm vi kỹ thuật giả " * 4, "Bằng chứng giả " * 5, epoch + i + revision))
        technical_decisions.append((technical_id, 1, "pm-a", "returned", "Bổ sung mẫu", epoch + i + 2))
        if technical_state == "approved":
            technical_decisions.append((technical_id, 2, "pm-a", "approved", "Đủ căn cứ mẫu", epoch + i + 4))

        case_id = identifier(4, i)
        cases.append((case_id, "A", "site-a", f"Thanh toán mẫu {i:05d}", f"MAU-HD-{i}",
                      f"MAU-KY-{i}", due, epoch + i, "technical_review", 1))
        case_events.append((case_id, 1, "site-a", None, "technical_review", "Trình mẫu", epoch + i))

        commercial_id = identifier(5, i)
        kind = ("contract", "advance", "settlement")[i % 3]
        commercial.append((commercial_id, "A", "site-a", kind, f"Hồ sơ thương mại mẫu {i:05d}",
                           due, f"MAU-GOC-{i}", "review", 2, 3))
        for revision in (1, 2):
            payload = {"reference": f"MAU-TM-{i}-{revision}", "content": "Nội dung hồ sơ giả " * 5}
            if kind != "contract":
                payload.update(period=f"MAU-KY-{i}", amount_vnd=900000)
            if kind == "settlement":
                accepted = 2 * ((i - 1) % (scale // 2) + 1)
                payload.update(acceptance={"id": identifier(3, accepted), "title": f"Nghiệm thu mẫu {accepted:05d}",
                                           "revision": 2, "reference": f"MAU-KT-{accepted}-2"},
                               invoice_ref=f"MAU-HD-GOC-{i}", replacement_ref=f"MAU-HD-THAY-{i}",
                               replacement_amount=800000, review_amount_vnd=800000)
            commercial_revisions.append((commercial_id, revision, json.dumps(payload, ensure_ascii=False), epoch + i + revision))
        reviewer = "pm-a" if kind == "contract" else "finance-a"
        commercial_events.extend([
            (commercial_id, 1, 1, "site-a", "submit", "Trình mẫu", "review", epoch + i),
            (commercial_id, 2, 1, reviewer, "return", "Bổ sung mẫu", "returned", epoch + i + 1),
            (commercial_id, 3, 2, "site-a", "resubmit", "Trình lại mẫu", "review", epoch + i + 2),
        ])
        travel.append((identifier(6, i), "A", "site-a", f"Công tác mẫu {i:05d}", "Mục đích giả " * 4, due, epoch + i))
        correspondence.append((identifier(7, i), "A", f"Công văn mẫu {i:05d}", due, "site-a", "pm-a", epoch + i,
                               epoch + i + 1 if i % 2 == 0 else None))

    with closing(P.db(path)) as con, con:
        con.executemany("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)", task_rows)
        con.executemany("INSERT INTO audit(project,task,actor,action,old_status,new_status,version,at) VALUES(?,?,?,?,?,?,?,?)", audit_rows)
        con.executemany("INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?)", proposals)
        con.executemany("INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?)", revisions)
        con.executemany("INSERT INTO proposal_decisions VALUES(?,?,?,?,?,?)", decisions)
        con.execute("INSERT INTO suppliers VALUES('A',?,'Nhà cung cấp giả')", (supplier,))
        con.executemany("INSERT INTO obligations VALUES(?,?,?,?,?,?,?,?)", obligations)
        con.executemany("INSERT INTO payment_records VALUES(?,?,?,?,?,?)", payments)
        con.executemany("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,?,?,?)", technical)
        con.executemany("INSERT INTO technical_revisions VALUES(?,?,?,?,?,?)", technical_revisions)
        con.executemany("INSERT INTO technical_decisions VALUES(?,?,?,?,?,?)", technical_decisions)
        con.executemany("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,?,?,?)", cases)
        con.executemany("INSERT INTO payment_case_events VALUES(?,?,?,?,?,?,?)", case_events)
        con.executemany("INSERT INTO commercial_cases VALUES(?,?,?,?,?,?,?,?,?,?)", commercial)
        con.executemany("INSERT INTO commercial_revisions VALUES(?,?,?,?)", commercial_revisions)
        con.executemany("INSERT INTO commercial_events VALUES(?,?,?,?,?,?,?,?)", commercial_events)
        con.executemany("INSERT INTO travel_requests VALUES(?,?,?,?,?,?,?)", travel)
        con.executemany("INSERT INTO correspondence VALUES(?,?,?,?,?,?,?,?)", correspondence)
        con.execute("INSERT INTO tasks VALUES(?,'B','Công việc sentinel B','Giả','Giả','2026-12-01','site-b','todo',1)", (identifier(10, 1),))
        con.execute("INSERT INTO proposals VALUES(?,'B','site-b','Đề xuất sentinel B','Giả',900000,'submitted',2,1)", (identifier(10, 2),))
        con.execute("INSERT INTO proposal_revisions VALUES(?,1,'Đề xuất sentinel B','Giả',900000,?)", (identifier(10, 2), epoch))
        con.execute("INSERT INTO commercial_cases VALUES(?,'B','site-b','contract','Hồ sơ sentinel B','2026-12-01','MAU-B-GOC','review',1,1)", (identifier(10, 3),))
        con.execute("INSERT INTO commercial_revisions VALUES(?,1,?,?)", (identifier(10, 3), json.dumps({"reference": "MAU-B-01", "content": "Giả"}), epoch))
        con.execute("INSERT INTO commercial_events VALUES(?,1,1,'site-b','submit','Giả','review',?)", (identifier(10, 3), epoch))
        assert not list(con.execute("PRAGMA foreign_key_check"))
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        counts = {row[0]: con.execute('SELECT COUNT(*) FROM "' + row[0] + '"').fetchone()[0]
                  for row in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")}
    assert path.stat().st_size <= 100 * 1024 * 1024
    return credentials, counts


def normalize(sql):
    return re.sub(r"\b\d+\b", "?", re.sub(r"'(?:''|[^'])*'", "?", " ".join(sql.split())))


class Recorder:
    def __init__(self):
        self.enabled = False
        self.count = 0
        self.groups = Counter()
        self.examples = {}

    def reset(self):
        self.count = 0
        self.groups.clear()
        self.examples.clear()

    def trace(self, sql):
        if self.enabled and sql.lstrip().upper().startswith(("SELECT", "WITH")):
            self.count += 1
            key = normalize(sql)
            self.groups[key] += 1
            if "sessions" not in sql.lower():
                self.examples.setdefault(key, sql)


def request(server, path, cookie=None, method="GET", data=None):
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    headers = {"Cookie": cookie} if cookie else {}
    body = None
    if data is not None:
        body = json.dumps(data)
        headers["Content-Type"] = "application/json"
    start = time.perf_counter()
    try:
        client.request(method, path, body, headers)
        response = client.getresponse()
        raw = response.read()
        elapsed_ms = (time.perf_counter() - start) * 1000
        return response.status, json.loads(raw), dict(response.getheaders()), len(raw), elapsed_ms
    finally:
        client.close()


def measure(server, path, cookie, recorder, repeats):
    recorder.reset()
    recorder.enabled = True
    try:
        traced = request(server, path, cookie)
    finally:
        recorder.enabled = False
    assert traced[0] == 200, (path, traced[0])
    count, groups, examples = recorder.count, recorder.groups.copy(), recorder.examples.copy()
    times, sizes = [], []
    for _ in range(repeats):
        status, body, _, size, elapsed = request(server, path, cookie)
        assert status == 200, (path, status)
        times.append(elapsed)
        sizes.append(size)
    assert len(set(sizes + [traced[3]])) == 1
    rows = len(body) if isinstance(body, list) else None
    result = {"path": path, "sql_selects": count, "payload_bytes": traced[3], "rows": rows,
              "untraced_http_ms": [round(t, 3) for t in times], "median_http_ms": round(statistics.median(times), 3),
              "traced_http_ms": round(traced[4], 3),
              "select_groups": [{"normalized_sql": key, "count": amount} for key, amount in groups.items()
                                if "sessions" not in key.lower()]}
    return result, body, examples


def budget_expired(*_):
    raise TimeoutError("Per-scale wall-clock budget exceeded")


def run_scale(P, scale, repeats, recorder, budget):
    signal.alarm(budget)
    started = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="crm-growth-synthetic-") as temporary:
            path = Path(temporary) / "synthetic.sqlite"
            credentials, counts = seed(P, path, scale)
            setup_seconds = time.perf_counter() - started
            size_bytes = path.stat().st_size
            results, examples = {}, {}
            with P.Sandbox(path) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    cookies = {}
                    for user in ("pm-a", "site-a", "site-b"):
                        status, _, headers, _, _ = request(server, "/api/login", method="POST",
                                                          data={"user": user, "password": credentials[user]})
                        assert status == 200
                        cookies[user] = headers["Set-Cookie"].split(";")[0]
                    resources = ("tasks", "members", "audit", "proposals", "finance", "suppliers", "travel",
                                 "correspondence", "inbox", "intake-samples", "payment-cases", "technical", "commercial", "acceptance-options")
                    finance = None
                    for resource in resources:
                        endpoint = "/api/inbox" if resource == "inbox" else "/api/projects/A/" + resource
                        result, body, plans = measure(server, endpoint, cookies["pm-a"], recorder, repeats)
                        if isinstance(body, dict) and "items" in body and "next_cursor" in body:
                            raise ValueError("This probe targets the historical full-list API. Use bounded_reads.py for the paginated API, or pass the pinned baseline checkout to --repo.")
                        results["manager_" + resource] = result
                        examples.update(plans)
                        if resource == "finance":
                            finance = body
                    for name, endpoint, user in [
                        ("author_commercial", "/api/projects/A/commercial", "site-a"),
                        ("author_inbox", "/api/inbox", "site-a"),
                        ("proposal_detail", "/api/proposals/" + identifier(2, 1), "pm-a"),
                        ("commercial_detail", "/api/commercial/" + identifier(5, 3), "pm-a"),
                    ]:
                        result, _, plans = measure(server, endpoint, cookies[user], recorder, repeats)
                        results[name] = result
                        examples.update(plans)

                    expected_obligations = scale // 6
                    totals = {"obligations": sum(r["amount_vnd"] for r in finance["obligations"]),
                              "paid": sum(r["paid_vnd"] for r in finance["obligations"]),
                              "balance": sum(r["balance_vnd"] for r in finance["obligations"]),
                              "vouchers": sum(r["amount_vnd"] for r in finance["vouchers"])}
                    assert totals == {"obligations": expected_obligations * 900000, "paid": expected_obligations * 600000,
                                      "balance": expected_obligations * 300000, "vouchers": expected_obligations * 600000}
                    assert all(r["balance_vnd"] == 300000 and r["paid_vnd"] == 600000 for r in finance["obligations"])
                    isolation = {}
                    for endpoint in ("/api/projects/A/tasks", "/api/projects/A/proposals", "/api/projects/A/commercial",
                                     "/api/projects/A/finance", "/api/proposals/" + identifier(2, 1),
                                     "/api/commercial/" + identifier(5, 3)):
                        status = request(server, endpoint, cookies["site-b"])[0]
                        assert status == 404, (endpoint, status)
                        isolation[endpoint] = status
                    status, b_inbox, _, _, _ = request(server, "/api/inbox", cookies["site-b"])
                    assert status == 200 and all(r["project"] == "B" for r in b_inbox)
                finally:
                    recorder.enabled = False
                    server.shutdown()
                    worker.join(timeout=3)

            with closing(P.db(path)) as con:
                plans = []
                for normalized, sql in examples.items():
                    if any(table in normalized.lower() for table in ("commercial_cases", "commercial_events", "technical_cases", "payment_cases", "from tasks", "from proposals")):
                        plans.append({"normalized_sql": normalized,
                                      "plan": [dict(row) for row in con.execute("EXPLAIN QUERY PLAN " + sql)]})
                pragmas = {name: con.execute("PRAGMA " + name).fetchone()[0]
                           for name in ("journal_mode", "synchronous", "page_size", "cache_size", "foreign_keys")}
                indexes = [dict(row) for row in con.execute("SELECT name,tbl_name,sql FROM sqlite_master WHERE type='index' ORDER BY tbl_name,name")]
            manager = [result for name, result in results.items() if name.startswith("manager_")]
            return {"records_per_main_module_A": scale, "table_counts": counts, "database_bytes": size_bytes,
                    "setup_seconds": round(setup_seconds, 3), "elapsed_seconds": round(time.perf_counter() - started, 3),
                    "measurements": results, "manager_initial_load_aggregate": {
                        "http_requests": len(manager), "sql_selects": sum(r["sql_selects"] for r in manager),
                        "payload_bytes": sum(r["payload_bytes"] for r in manager),
                        "sum_median_http_ms_serial": round(sum(r["median_http_ms"] for r in manager), 3),
                        "meaning": "Sum of serial endpoint work, NOT concurrent browser load time or throughput."},
                    "finance_invariants": {"pass": True, "totals_vnd": totals, "obligation_count": expected_obligations},
                    "tenant_checks": {"site_b_cross_project_statuses": isolation, "site_b_inbox_projects": sorted({r["project"] for r in b_inbox})},
                    "sqlite_pragmas": pragmas, "indexes": indexes, "query_plans": plans}
    finally:
        signal.alarm(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-ref", default="working-tree",
                        help="Caller-supplied provenance label; source SHA-256 fingerprints identify the measured files.")
    parser.add_argument("--scales", type=int, nargs="+", default=[100, 1000, 5000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--budget-seconds", type=int, default=50)
    args = parser.parse_args()
    if any(not 2 <= scale <= 5000 for scale in args.scales) or not 1 <= args.repeats <= 5 or not 10 <= args.budget_seconds <= 55:
        parser.error("Scales must be 2..5000, repeats 1..5, per-scale budget 10..55 seconds.")
    args.repo = args.repo.resolve()
    sys.path.insert(0, str(args.repo / "pilot"))
    spec = importlib.util.spec_from_file_location("benchmark_crm_server", args.repo / "pilot/server.py")
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    recorder, original_db = Recorder(), P.db
    def traced_db(path):
        con = original_db(path)
        con.set_trace_callback(recorder.trace)
        return con
    P.db = traced_db
    signal.signal(signal.SIGALRM, budget_expired)
    cgroups = {}
    for name in ("cpu.max", "memory.max"):
        candidate = Path("/sys/fs/cgroup") / name
        if candidate.exists():
            cgroups[name] = candidate.read_text().strip()
    report = {"measured_at_utc": datetime.now(timezone.utc).isoformat(), "source_ref_supplied": args.source_ref,
              "source_sha256": {name: hashlib.sha256((args.repo / name).read_bytes()).hexdigest()
                                for name in ("pilot/server.py", "pilot/commercial.py", "pilot/ui.js")},
              "environment": {"python": sys.version, "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
                              "logical_cpus_visible": os.cpu_count(), "cgroup_limits": cgroups},
              "method": {"scales": args.scales, "untraced_repeats": args.repeats, "warmup": "One SQL-traced request precedes timed requests.",
                         "transport": "Fresh HTTP connection per request to actual handler on 127.0.0.1; one sequential caller.",
                         "query_count": "SQLite traced SELECT/WITH executions; excludes PRAGMAs, BEGIN/COMMIT, seed and login.",
                         "fixture": "N rows each in tasks/proposals/technical/payment/commercial/travel/correspondence for A, plus B sentinels. Two revisions per proposal/technical/commercial, three events per commercial. Three commercial kinds equally distributed.",
                         "limits": "Temporary databases only; <=100 MiB each, max 5000 records/module, 10s socket timeout and per-scale wall budget.",
                         "caveat": "Read-path microbenchmark on a shared host. No WAN, browser rendering, write contention, sustained throughput, failover, storage durability or production sizing claims."},
              "results": []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    for scale in args.scales:
        result = run_scale(P, scale, args.repeats, recorder, args.budget_seconds)
        report["results"].append(result)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({"scale": scale, "elapsed_seconds": result["elapsed_seconds"],
                          "database_bytes": result["database_bytes"], "manager_load": result["manager_initial_load_aggregate"]}), flush=True)
    print("Results written to " + str(args.output), flush=True)


if __name__ == "__main__":
    main()
