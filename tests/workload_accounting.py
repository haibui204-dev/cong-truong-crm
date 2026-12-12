"""Offline synthetic accounting v1 for #29 and #31. Run: python3 -B tests/workload_accounting.py

No generator, traffic, credentials, timing, data seeding or capacity verdict. These
are hypothetical journey counts, not runtime samples or Product/Ops thresholds.
Use one closed window: each started iteration finishes, sends the stated number
of initial requests and may send extra retry requests. Count outcomes once per
iteration, not per response. Split variable fan-out, unfinished work, expected
negatives, file/worker traffic and business effects out of this model.

The separate two-process loopback smoke in test_postgres_processes.py is not
an arrival-rate generator. Account counts here do not expand the preview seed
or the 200-row BoQ and 100-item schedule limits.
"""
from dataclasses import dataclass, replace
from fractions import Fraction
import unittest


# Ordinary iteration frequencies per account. No implicit account tier or SLO.
MIX = {"read": Fraction(3, 30), "write": Fraction(1, 120),
       "search": Fraction(1, 60), "login": Fraction(1, 900)}


@dataclass(frozen=True)
class Counts:
    scheduled: int
    started: int
    dropped: int
    first_ok: int
    recovered: int  # successful only after retry
    failed: int     # terminal failures, including exhausted retries
    requests: int   # total requests sent, including unsuccessful attempts
    retry_requests: int
    requests_per_iteration: int = 1  # fixed initial fan-out, excluding retries

    def validate(self):
        if any(type(n) is not int or n < 0 for n in vars(self).values()):
            raise ValueError("Counters must be non-negative integers")
        if self.started + self.dropped != self.scheduled:
            raise ValueError("Unaccounted scheduled work")
        if self.first_ok + self.recovered + self.failed != self.started:
            raise ValueError("Unaccounted outcomes")
        if self.retry_requests < self.recovered or (self.retry_requests and self.first_ok == self.started):
            raise ValueError("Inconsistent retries")
        if not self.requests_per_iteration or self.requests != (
                self.started * self.requests_per_iteration + self.retry_requests):
            raise ValueError("Unreconciled request count")


def reconcile(accounts, seconds, rows):
    """Return exact route and aggregate rates. A missing denominator is not 100%."""
    if any(type(n) is not int or n <= 0 for n in (accounts, seconds)):
        raise ValueError("Positive integer account count and window seconds required")
    if type(rows) is not dict or rows.keys() != MIX.keys():
        raise ValueError("Supply exactly read, write, search and login counters")
    for row in rows.values():
        if type(row) is not Counts:
            raise ValueError("Expected Counts for each route")
        row.validate()

    def summarize(routes):
        subset = [rows[name] for name in routes]
        scheduled = sum(r.scheduled for r in subset)
        started = sum(r.started for r in subset)
        ok = sum(r.first_ok + r.recovered for r in subset)
        offered = sum(r.scheduled * r.requests_per_iteration for r in subset)
        sent = sum(r.requests for r in subset)
        retries = sum(r.retry_requests for r in subset)
        return {
            "model_iterations_per_second": accounts * sum(MIX[name] for name in routes),
            "scheduled": scheduled, "started": started, "requests": sent,
            "scheduled_iterations_per_second": Fraction(scheduled, seconds),
            "started_iterations_per_second": Fraction(started, seconds),
            "offered_rps": Fraction(offered, seconds),
            "initial_rps": Fraction(sent - retries, seconds),
            "attempted_rps": Fraction(sent, seconds),
            "dropped": scheduled - started, "retry_requests": retries,
            "first_ok": sum(r.first_ok for r in subset), "recovered": sum(r.recovered for r in subset),
            "failed": started - ok,
            "success_per_started": Fraction(ok, started) if started else None,
            "success_per_scheduled": Fraction(ok, scheduled) if scheduled else None,
        }

    return {"routes": {name: summarize([name]) for name in MIX}, "total": summarize(MIX)}


class AccountingExamples(unittest.TestCase):
    def setUp(self):
        self.rows = {name: Counts(0, 0, 0, 0, 0, 0, 0, 0) for name in MIX}

    def test_aggregate_hides_login_failures(self):
        # #31 arithmetic counterexample, not a measured run or an acceptance tier.
        for name, n in (("read", 360000), ("write", 30000), ("search", 60000), ("login", 4000)):
            self.rows[name] = Counts(n, n, 0, n, 0, 0, n, 0)
        self.rows["login"] = replace(self.rows["login"], first_ok=3546, failed=454)
        result = reconcile(1000, 3600, self.rows)
        total = result["total"]
        self.assertEqual(Fraction(454000, 3600), total["model_iterations_per_second"])
        self.assertEqual(total["model_iterations_per_second"], total["initial_rps"])
        self.assertEqual(Fraction(453546, 454000), total["success_per_started"])
        self.assertEqual(Fraction(3546, 4000), result["routes"]["login"]["success_per_started"])

    def test_retries_can_hide_dropped_work(self):
        self.rows["write"] = Counts(4, 3, 1, 2, 1, 0, 8, 2, requests_per_iteration=2)
        result = reconcile(1, 2, self.rows)
        row = result["routes"]["write"]
        self.assertEqual((2, Fraction(3, 2), 4, 3, 4), (
            row["scheduled_iterations_per_second"], row["started_iterations_per_second"],
            row["offered_rps"], row["initial_rps"], row["attempted_rps"]))
        self.assertEqual((1, 2, 2, 1, 0), tuple(row[k] for k in (
            "dropped", "retry_requests", "first_ok", "recovered", "failed")))
        self.assertEqual(1, row["success_per_started"])
        self.assertEqual(Fraction(3, 4), result["total"]["success_per_scheduled"])
        self.assertIsNone(result["routes"]["read"]["success_per_started"])

    def test_missing_starts_do_not_count_as_success(self):
        self.rows["search"] = replace(self.rows["search"], scheduled=2, dropped=2)
        total = reconcile(1, 60, self.rows)["total"]
        self.assertEqual((2, 0, 0), (total["scheduled"], total["started"], total["requests"]))
        self.assertEqual(0, total["success_per_scheduled"])
        self.assertIsNone(total["success_per_started"])
        self.assertNotEqual(total["model_iterations_per_second"], total["scheduled_iterations_per_second"])

    def test_invalid_inputs(self):
        for args in ((False, 1, self.rows), (1, 0, self.rows), (1, 1, {}),
                     (1, 1, dict(self.rows, extra=self.rows["read"]))):
            with self.assertRaises(ValueError):
                reconcile(*args)
        for change in (dict(first_ok=True), dict(retry_requests=-1), dict(scheduled=1),
                       dict(failed=1), dict(requests=1), dict(requests_per_iteration=0),
                       dict(requests=1, retry_requests=1),
                       dict(scheduled=1, started=1, requests=1, recovered=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reconcile(1, 1, dict(self.rows, login=replace(self.rows["login"], **change)))


if __name__ == "__main__":
    unittest.main()
