"""Bounded synthetic read probe for the paginated API; loopback only.

Reuses the archived growth fixture to compare first-page work as stored data
grows. The candidate deliberately returns bounded pages instead of full lists.
This is not a throughput, browser-rendering or production capacity measurement.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import signal
import sqlite3
import statistics
import sys
import tempfile
import threading
import time

import data_growth as fixture


def fingerprints(root):
    # This probe invokes only API routes; browser behavior is verified separately.
    files = sorted((root / 'pilot').glob('*.py'))
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def run_scale(app, scale, recorder):
    signal.alarm(55)
    started = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix='crm-bounded-reads-') as temporary:
            database = Path(temporary) / 'synthetic.sqlite'
            credentials, counts = fixture.seed(app, database, scale)
            measurements = {}
            with app.Sandbox(database) as server:
                thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
                thread.start()
                try:
                    cookies = {}
                    for user in ('pm-a', 'site-a'):
                        status, _, headers, _, _ = fixture.request(server, '/api/login', method='POST',
                                                                 data={'user': user, 'password': credentials[user]})
                        if status != 200:
                            raise AssertionError('Synthetic login failed')
                        cookies[user] = headers['Set-Cookie'].split(';')[0]
                    paths = {
                        'manager_inbox': ('pm-a', '/api/inbox'),
                        'manager_tasks': ('pm-a', '/api/projects/A/tasks'),
                        'manager_payment_cases': ('pm-a', '/api/projects/A/payment-cases'),
                        'manager_technical': ('pm-a', '/api/projects/A/technical'),
                        'manager_commercial': ('pm-a', '/api/projects/A/commercial'),
                        'author_commercial': ('site-a', '/api/projects/A/commercial'),
                        'manager_finance': ('pm-a', '/api/projects/A/finance'),
                    }
                    for name, (user, path) in paths.items():
                        recorder.reset()
                        recorder.enabled = True
                        try:
                            traced = fixture.request(server, path, cookies[user])
                        finally:
                            recorder.enabled = False
                        status, payload, _, byte_count, _ = traced
                        if status != 200 or not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
                            raise AssertionError(f'{name}: expected a successful paged collection')
                        if len(payload['items']) > 50 or payload.get('limit') != 50:
                            raise AssertionError(f'{name}: default page exceeded its contract')
                        if any('history' in row or 'events' in row for row in payload['items']):
                            raise AssertionError(f'{name}: list unexpectedly expanded historical collections')
                        select_count = recorder.count
                        times = []
                        for _ in range(3):
                            result = fixture.request(server, path, cookies[user])
                            if result[0] != 200:
                                raise AssertionError(f'{name}: timed request failed')
                            times.append(result[4])
                        sample = {
                            'path': path, 'rows': len(payload['items']), 'limit': payload['limit'],
                            'has_next_page': bool(payload.get('next_cursor')), 'sql_selects': select_count,
                            'payload_bytes': byte_count, 'untraced_http_ms': [round(value, 3) for value in times],
                            'median_http_ms': round(statistics.median(times), 3),
                        }
                        if name == 'manager_inbox':
                            sample['summary'] = payload.get('summary')
                            sample['matched'] = payload.get('matched')
                        if name == 'manager_finance':
                            if not all(row['amount_vnd'] == 900000 and row['paid_vnd'] == 600000
                                       and row['balance_vnd'] == 300000 for row in payload['items']):
                                raise AssertionError('Paged finance lost full-allocation balances')
                            sample['all_visible_obligation_balances_match_fixture'] = True
                        measurements[name] = sample
                finally:
                    recorder.enabled = False
                    server.shutdown()
                    thread.join(timeout=3)
            with closing(app.db(database)) as connection:
                if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise AssertionError('Integrity check failed')
                if connection.execute('PRAGMA foreign_key_check').fetchone() is not None:
                    raise AssertionError('Foreign-key check failed')
            return {'records_per_main_module_A': scale, 'database_bytes': database.stat().st_size,
                    'table_counts': counts, 'measurements': measurements,
                    'integrity_check': 'ok', 'foreign_key_check': 'ok',
                    'elapsed_seconds': round(time.perf_counter() - started, 3)}
    finally:
        signal.alarm(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--scales', nargs='+', type=int, default=[100, 1000, 5000])
    args = parser.parse_args()
    if not args.scales or len(args.scales) > 3 or any(value < 2 or value > 5000 for value in args.scales):
        parser.error('Use one to three scales, each from 2 to 5000.')
    root = args.repo.resolve(strict=True)
    sys.path.insert(0, str(root / 'pilot'))
    spec = importlib.util.spec_from_file_location('bounded_probe_server', root / 'pilot/server.py')
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    recorder, original_db = fixture.Recorder(), app.db

    def traced_db(path):
        connection = original_db(path)
        connection.set_trace_callback(recorder.trace)
        return connection

    app.db = traced_db
    signal.signal(signal.SIGALRM, fixture.budget_expired)
    report = {
        'schema_version': 1,
        'measured_at_utc': datetime.now(timezone.utc).isoformat(),
        'source_sha256': fingerprints(root),
        'environment': {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
                        'os': platform.system(), 'visible_cpu_count': os.cpu_count()},
        'method': {'scales': args.scales, 'default_page_limit': 50, 'untraced_repeats': 3,
                   'source_scope': 'Python API modules; the browser frontend is not exercised by this probe.',
                   'query_count': 'One traced SELECT/WITH sample; excludes seed/login/PRAGMA/transaction commands.',
                   'timing': 'Three serial loopback HTTP samples after one traced warmup; shared generator/server host.',
                   'fixtures': 'Same deterministic synthetic business rows as the archived full-list growth probe.',
                   'limits': 'Fresh temporary database only; <=100 MiB; 55-second wall budget per scale.',
                   'limitations': ['First pages and full-list baseline return intentionally different amounts of data.',
                                   'No production capacity, independent generator, WAN, TLS or browser timing measurement.',
                                   'Counts/summaries may examine more rows as stored data grows even with fixed query count.',
                                   'No p95/p99 claims from three samples.']},
        'results': [],
    }
    for scale in args.scales:
        result = run_scale(app, scale, recorder)
        report['results'].append(result)
        print(json.dumps({'scale': scale, 'elapsed_seconds': result['elapsed_seconds'],
                          'sql_selects': {key: value['sql_selects'] for key, value in result['measurements'].items()}}), flush=True)
    if fingerprints(root) != report['source_sha256']:
        raise RuntimeError('Source changed during measurements; repeat after edits finish.')
    report['query_counts_stable_across_scales'] = {
        key: len({result['measurements'][key]['sql_selects'] for result in report['results']}) == 1
        for key in report['results'][0]['measurements']
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('Results written to ' + str(args.output), flush=True)


if __name__ == '__main__':
    main()
