"""The one effective-measurement selector shared by every physical read.

A released installed measurement is *effective* (current) when no committed
cross-ID successor replaces it. A pending replacement (``committed_at IS
NULL``) never hides its predecessor; the switch happens exactly at
``committed_at``. BoQ baseline, Progress, Reports and the supply allowance
all build their ``state='released'``/successor predicates from here so the
four views can never disagree about which measurement identity is current
(A2). Cut-off variants keep each caller's historical operator and
placeholder count; the successor condition is identical in all of them.
"""


def _not_replaced(alias, committed):
    return (f"NOT EXISTS (SELECT 1 FROM measurement_replacements r "
            f"WHERE r.workspace_id={alias}.workspace_id "
            f"AND r.project_id={alias}.project_id "
            f"AND r.predecessor_measurement_id={alias}.id AND {committed})")


def current_released(alias="q"):
    """Currently effective released rows. No placeholders."""
    return f"{alias}.state='released' AND {_not_replaced(alias, 'r.committed_at IS NOT NULL')}"


def released_before(alias="q", *, operator="<"):
    """Rows released before ``operator %s``, excluding predecessors whose
    successor committed before ``operator %s`` (two placeholders, in order).
    Used by Progress, which additionally pins the latest released version."""
    return (f"{alias}.released_at {operator} %s AND "
            f"{_not_replaced(alias, f'r.committed_at {operator} %s')}")


def latest_released_before(alias="q"):
    """Snapshot one version per effective identity, strictly before cutoff.

    Three cutoff placeholders: version release, successor commitment, and
    lookup of the latest released revision. A row superseded today can still
    be the latest released version at the requested historical cutoff.
    """
    return (f"{released_before(alias)} AND {alias}.version = "
            f"(SELECT max(q2.version) FROM quantity_measurements q2 "
            f"WHERE q2.workspace_id={alias}.workspace_id "
            f"AND q2.project_id={alias}.project_id AND q2.id={alias}.id "
            f"AND q2.released_at < %s)")


def released_at_or_before_nullable(alias="q"):
    """Nullable-inclusive cut-off variant (four placeholders, in order):
    ``released_at`` check, then the committed-successor check. Used by the
    BoQ baseline read, whose ``as_of`` may be ``None`` for a current view."""
    return (f"(%s::timestamptz IS NULL OR {alias}.released_at <= %s) AND "
            f"{_not_replaced(alias, 'r.committed_at IS NOT NULL AND (%s::timestamptz IS NULL OR r.committed_at <= %s)')}")
