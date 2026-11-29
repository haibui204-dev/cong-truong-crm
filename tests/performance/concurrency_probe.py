"""Bounded, synthetic loopback request probe; never a production capacity test.

Uses only Python's standard library, a newly created temporary database and the
repository's actual Sandbox handler. It cannot target an external URL. The
generator and server share one process/host; do not extrapolate users or RPS.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import http.client
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
import threading
import time


def percentile(values, percent):
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)], 3) if ordered else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = args.repository.resolve(strict=True)
    sys.path.insert(0, str(root / 'pilot'))
    spec = importlib.util.spec_from_file_location('probe_server', root / 'pilot/server.py')
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    state = {'active': 0, 'peak': 0}
    state_lock = threading.Lock()

    class ObservedHandler(app.Handler):
        def handle(self):
            with state_lock:
                state['active'] += 1
                state['peak'] = max(state['peak'], state['active'])
            try:
                return super().handle()
            finally:
                with state_lock:
                    state['active'] -= 1

    report = {
        'schema_version': 1,
        'recorded_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'scope': 'fresh synthetic temporary DB; loopback only; closed-loop; generator and server on same host/process',
        'limitations': ['Not an open-arrival capacity test', 'No WAN, TLS, proxy, browser, production storage or deployment topology',
                        '128 requests per phase: descriptive p95/max only; no statistically reliable p99',
                        'One run; host scheduling, TCP connection handling and Python GIL can affect measurements',
                        'Authentication performed once outside measured phases; login surge not measured'],
        'environment': {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
                        'os': platform.system(), 'visible_cpu_count': os.cpu_count()},
        'source_sha256': {p: hashlib.sha256((root / p).read_bytes()).hexdigest()
                          for p in ('pilot/server.py', 'pilot/commercial.py')},
        'request_count_per_phase': 128,
        'read_fixture_tasks': 100,
        'results': [],
    }
    with tempfile.TemporaryDirectory(prefix='crm-concurrency-') as temporary:
        database = Path(temporary) / 'synthetic.sqlite'
        passwords = app.init(database)
        with closing(app.db(database)) as con, con:
            for i in range(100):
                con.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)',
                            (f'{i + 1:024x}', 'A', f'Synthetic task {i}', 'Synthetic scope',
                             'Synthetic acceptance', '2027-01-07', 'site-a', 'todo', 1))
            report['sqlite_journal_mode'] = con.execute('PRAGMA journal_mode').fetchone()[0]
        with app.Sandbox(database) as server:
            server.RequestHandlerClass = ObservedHandler
            serving = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
            serving.start()
            report['server'] = {'request_queue_size': server.request_queue_size,
                                'protocol_version': app.Handler.protocol_version,
                                'handler_socket_timeout': app.Handler.timeout,
                                'sqlite_busy_timeout_seconds': 5}
            cookie = None

            def request(method, path, data=None):
                started = time.perf_counter()
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                connect_ms = None
                try:
                    connection.connect()
                    connected = time.perf_counter()
                    connect_ms = (connected - started) * 1000
                    headers = {'Content-Type': 'application/json'}
                    if cookie:
                        headers['Cookie'] = cookie
                    connection.request(method, path, json.dumps(data) if data is not None else None, headers)
                    response = connection.getresponse()
                    payload = response.read()
                    return {'status': response.status, 'bytes': len(payload),
                            'total_ms': (time.perf_counter() - started) * 1000,
                            'connect_ms': connect_ms, 'headers': dict(response.getheaders())}
                except (OSError, http.client.HTTPException) as error:
                    return {'status': 'transport_error', 'error_type': type(error).__name__, 'bytes': 0,
                            'total_ms': (time.perf_counter() - started) * 1000, 'connect_ms': connect_ms}
                finally:
                    connection.close()

            try:
                login = request('POST', '/api/login', {'user': 'pm-a', 'password': passwords['pm-a']})
                if login['status'] != 200:
                    raise RuntimeError('Synthetic login failed')
                cookie = login['headers']['Set-Cookie'].split(';')[0]
                deadline = time.monotonic() + 55
                for workload in ('read_tasks', 'write_independent_tasks'):
                    for concurrency in (1, 4, 16, 32):
                        if time.monotonic() >= deadline:
                            raise TimeoutError('Bounded probe wall budget exceeded')
                        if workload.startswith('write'):
                            with closing(app.db(database)) as con, con:
                                for worker in range(concurrency):
                                    con.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)',
                                                (f'{10000 + concurrency * 100 + worker:024x}', 'A', 'Synthetic write task',
                                                 'Synthetic scope', 'Synthetic acceptance', '2027-01-07', 'site-a', 'todo', 1))
                        barrier = threading.Barrier(concurrency, timeout=5)
                        with state_lock:
                            state['peak'] = state['active']

                        def run_worker(worker):
                            barrier.wait()
                            samples = []
                            version = 1
                            for index in range(128 // concurrency):
                                if time.monotonic() >= deadline:
                                    raise TimeoutError('Bounded probe wall budget exceeded')
                                if workload == 'read_tasks':
                                    result = request('GET', '/api/projects/A/tasks')
                                else:
                                    result = request('PATCH', f'/api/tasks/{10000 + concurrency * 100 + worker:024x}',
                                                     {'status': 'doing' if index % 2 == 0 else 'blocked', 'version': version})
                                    if result['status'] == 200:
                                        version += 1
                                result.pop('headers', None)
                                samples.append(result)
                            return samples

                        phase_started = time.perf_counter()
                        with ThreadPoolExecutor(max_workers=concurrency) as executor:
                            rows = [sample for group in executor.map(run_worker, range(concurrency)) for sample in group]
                        elapsed = time.perf_counter() - phase_started
                        statuses = {}
                        for row in rows:
                            status = str(row['status'])
                            statuses[status] = statuses.get(status, 0) + 1
                        totals = [row['total_ms'] for row in rows]
                        connections = [row['connect_ms'] for row in rows if row['connect_ms'] is not None]
                        report['results'].append({
                            'workload': workload, 'client_concurrency': concurrency,
                            'requests': len(rows), 'statuses': statuses,
                            'elapsed_seconds': round(elapsed, 3),
                            'observed_completed_requests_per_second': round(len(rows) / elapsed, 2),
                            'request_latency_ms': {'p50': percentile(totals, 50), 'p95': percentile(totals, 95),
                                                   'max': round(max(totals), 3)},
                            'tcp_connect_latency_ms': {'p50': percentile(connections, 50), 'p95': percentile(connections, 95),
                                                       'max': round(max(connections), 3) if connections else None},
                            'response_bytes_total': sum(row['bytes'] for row in rows),
                            'peak_observed_active_handlers': state['peak'],
                            'transport_error_types': sorted({row['error_type'] for row in rows if 'error_type' in row}),
                        })
                with closing(app.db(database)) as con:
                    report['final_integrity_check'] = con.execute('PRAGMA integrity_check').fetchone()[0]
                    report['final_foreign_key_violations'] = len(con.execute('PRAGMA foreign_key_check').fetchall())
                    report['committed_write_audit_rows'] = con.execute("SELECT count(*) FROM audit WHERE action='status_changed'").fetchone()[0]
            finally:
                server.shutdown()
                serving.join(timeout=3)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'output': str(args.output), 'phases': len(report['results']),
                      'status_counts': [r['statuses'] for r in report['results']],
                      'integrity': report.get('final_integrity_check')}))


if __name__ == '__main__':
    main()
