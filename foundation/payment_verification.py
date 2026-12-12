"""Explicit knowledge cutoff for verified payment evidence only.

Restating verification knowledge never moves the report's allocation or physical
cutoff. Both views still select payments by their original paid-on period.
"""
from .material_requests import MaterialError
from .progress import as_of_date, cutoff_at


def verification_scope(period_end, verified_through=None):
    through = period_end
    if verified_through is not None:
        through = as_of_date(verified_through)
        if through <= period_end:
            raise MaterialError(400, "verified_through must be later than to")
    try:
        cutoff = cutoff_at(through)
    except (OverflowError, ValueError) as error:
        raise MaterialError(400, "Invalid verification cutoff date") from error
    return cutoff, {
        "payment_view": "original" if verified_through is None else "restatement",
        "verified_through": through.isoformat(),
        "verification_cutoff": cutoff.isoformat(),
    }
