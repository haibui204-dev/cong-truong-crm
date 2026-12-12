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


def current_released_as_of(alias="q"):
    """Currently effective released rows, with successor switches strictly
    before the cut-off (one ``%s`` placeholder: the cut-off instant)."""
    return (f"{alias}.state='released' AND "
            f"{_not_replaced(alias, 'r.committed_at IS NOT NULL AND r.committed_at < %s')}")


def released_before(alias="q", *, operator="<"):
    """Rows released before ``operator %s``, excluding predecessors whose
    successor committed before ``operator %s`` (two placeholders, in order).
    Used by Progress, which additionally pins the latest released version."""
    return (f"{alias}.released_at {operator} %s AND "
            f"{_not_replaced(alias, f'r.committed_at {operator} %s')}")


def released_at_or_before_nullable(alias="q"):
    """Nullable-inclusive cut-off variant (four placeholders, in order):
    ``released_at`` check, then the committed-successor check. Used by the
    BoQ baseline read, whose ``as_of`` may be ``None`` for a current view."""
    return (f"(%s::timestamptz IS NULL OR {alias}.released_at <= %s) AND "
            f"{_not_replaced(alias, 'r.committed_at IS NOT NULL AND (%s::timestamptz IS NULL OR r.committed_at <= %s)')}")
