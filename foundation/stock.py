"""Deliveries, receipts and site stock (rows 15-16).

A delivery receipt posts against an issued purchase order: every line pins one
order line, raises its received quantity (outstanding = ordered - received stays
derived and cannot go negative) and appends one positive stock movement at the
receiving site. The stock ledger is append-only with signed directions; an issue
leaves a site, a transfer posts two linked legs between sites, and a reversal is
an explicit opposite movement that references the original row. Partial
reversals stay referenced per original, so nothing is netted silently.

Balances are derived state maintained by the schema trigger: for every site and
pinned BoQ line, opening_quantity + movement_quantity = closing_quantity and the
movement total always equals the signed ledger sum.

OD-6 (production decisions 2026-12-12) interpretation -- flagged for the owner:
"stock reversals require approval by someone other than the original actor"
is implemented as *executor-distinct*: the reversal is performed immediately
by a second manager who differs from the original movement actor (403
otherwise, no movement/receipt saved; the 023 trigger is the direct-SQL
backstop). This preserves the B2 single-command receipt semantics -- one
append-only opposite movement with its own command receipt -- instead of a
two-step pending-reversal state machine, and the ledger audit trail shows
reverser != original actor on every reversal. If the owner later requires a
named pending-then-approved reversal workflow, it needs its own state/table
design; that is deliberately not invented here. Likewise the receiver of
goods differs from the purchase order's issuer (403; 023 trigger backstop).
Identity is account_id, the synthetic-pilot stand-in for a person (OD-2 /
Workstream C SSO limitation documented in supply.py).
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier

MAX_BODY = 64 * 1024
MAX_LINES = 20
MAX_VERSION = 2**31 - 1
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
POSITIVE = re.compile(r"(?:0\.[0-9]{1,3}|[1-9][0-9]{0,8}(?:\.[0-9]{1,3})?)")
CODE = re.compile(r"[A-Z0-9][A-Z0-9._/-]{0,31}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ACTIONS = ("site", "receipt", "issue", "transfer", "reverse")


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _uuid(value):
    return identifier(value)


def _quantity(value, label):
    if not isinstance(value, str) or not POSITIVE.fullmatch(value):
        raise MaterialError(400, f"Invalid {label}")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, f"Invalid {label}") from error
    if parsed <= 0 or parsed > Decimal("999999999.999"):
        raise MaterialError(400, f"Invalid {label}")
    return parsed


def _unit(value):
    if value not in UNITS:
        raise MaterialError(400, "Invalid stock unit")
    return value


def _boq_version(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, "Invalid BoQ version")
    return value


def _code(value):
    if not isinstance(value, str) or not CODE.fullmatch(value):
        raise MaterialError(400, "Invalid stock site code")
    return value


def _day(value):
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise MaterialError(400, "Invalid business date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise MaterialError(400, "Invalid business date") from error
    if not date(2000, 1, 1) <= parsed <= date(2100, 12, 31):
        raise MaterialError(400, "Invalid business date")
    return value


def _parse_site(record):
    _expect(record, {"action", "key", "code", "name"}, "Invalid stock site fields")
    return {"code": _code(record["code"]), "name": _short(record["name"], 150)}


def _parse_receipt_line(source):
    _expect(source, {"order_line_id", "quantity"}, "Invalid receipt line fields")
    return {"order_line_id": _uuid(source["order_line_id"]),
            "quantity": _quantity(source["quantity"], "receipt quantity")}


def _parse_receipt(record):
    _expect(record, {"action", "key", "purchase_order_id", "site_id", "received_on", "lines"},
            "Invalid receipt fields")
    lines = record["lines"]
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES:
        raise MaterialError(400, "Invalid receipt lines")
    parsed = [_parse_receipt_line(item) for item in lines]
    if len({item["order_line_id"] for item in parsed}) != len(parsed):
        raise MaterialError(400, "Duplicate receipt line")
    return {"purchase_order_id": _uuid(record["purchase_order_id"]),
            "site_id": _uuid(record["site_id"]), "received_on": _day(record["received_on"]),
            "lines": parsed}


def _parse_movement(record, transfer):
    fields = {"action", "key", "boq_version", "boq_item_id", "unit", "quantity", "occurred_on"}
    if transfer:
        fields |= {"from_site_id", "to_site_id"}
    else:
        fields.add("site_id")
    _expect(record, fields, "Invalid stock movement fields")
    data = {"boq_version": _boq_version(record["boq_version"]),
            "boq_item_id": _uuid(record["boq_item_id"]), "unit": _unit(record["unit"]),
            "quantity": _quantity(record["quantity"], "stock quantity"),
            "occurred_on": _day(record["occurred_on"])}
    if transfer:
        data["from_site_id"] = _uuid(record["from_site_id"])
        data["to_site_id"] = _uuid(record["to_site_id"])
        if data["from_site_id"] == data["to_site_id"]:
            raise MaterialError(400, "Transfer sites must differ")
    else:
        data["site_id"] = _uuid(record["site_id"])
    return data


def _parse_reverse(record):
    _expect(record, {"action", "key", "movement_id", "quantity", "reason", "occurred_on"},
            "Invalid reversal fields")
    return {"movement_id": _uuid(record["movement_id"]),
            "quantity": _quantity(record["quantity"], "reversal quantity"),
            "reason": _short(record["reason"], 1000),
            "occurred_on": _day(record["occurred_on"])}


def _authorize(db, scope, *, manager=False, session_hash=None):
    if session_hash is not None:
        _session(db, scope, session_hash)
    role = _membership(db, scope)
    if session_hash is not None:
        _session(db, scope, session_hash)
    if not db.execute("SELECT 1 FROM sandbox_credentials WHERE account_id=%s AND enabled",
                      (scope.actor,)).fetchone():
        raise MaterialError(401, "Account disabled")
    if manager and role != "manager":
        raise MaterialError(403, "Manager required")
    return role


def _require_independent(actor, other_id, message):
    # OD-2/OD-6 pilot identity is the account_id (see module docstring and
    # supply._require_independent): distinct accounts stand in for distinct
    # people until Workstream C SSO subjects arrive.
    if other_id is not None and str(actor) == str(other_id):
        raise MaterialError(403, message)


def _receipt(db, scope, key):
    return db.execute("""SELECT action, fingerprint, result FROM stock_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""INSERT INTO stock_commands
        (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _site(db, project, site_id):
    row = db.execute("""SELECT id, code, name FROM stock_sites
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                     (*project, site_id)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown stock site")
    return row


def _pinned_unit(db, project, version, item):
    row = db.execute("""SELECT unit FROM boq_lines
        WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=%s""",
                     (*project, version, item)).fetchone()
    if row is None or row["unit"] == "":
        raise MaterialError(409, "Stock movement is not pinned to a measured BoQ line")
    return row["unit"]


def _available(db, project, site_id, version, item):
    """Closing quantity the schema trigger has already derived for this key."""
    row = db.execute("""SELECT closing_quantity::text AS closing FROM stock_balances
        WHERE workspace_id=%s AND project_id=%s AND site_id=%s
          AND boq_version=%s AND boq_item_id=%s""",
                     (*project, site_id, version, item)).fetchone()
    return Decimal(row["closing"]) if row is not None else Decimal(0)


def _lock_positions(db, scope, positions):
    """Serialize balance withdrawals per site/pinned line without UPDATE on the ledger."""
    for site_id, version, item in sorted(positions, key=str):
        db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
            current_schema() || '/stock-position/' || %s, 4711))""",
                   (f"{scope.workspace}/{scope.project}/{site_id}/{version}/{item}",))


def _create_site(db, scope, project, data, key, fingerprint):
    if db.execute("""SELECT 1 FROM stock_sites
            WHERE workspace_id=%s AND project_id=%s AND code=%s""",
                  (*project, data["code"])).fetchone():
        raise MaterialError(409, "Stock site code already used on the project")
    site = uuid4()
    db.execute("""INSERT INTO stock_sites (workspace_id, project_id, id, code, name, created_by)
        VALUES (%s,%s,%s,%s,%s,%s)""",
               (*project, site, data["code"], data["name"], scope.actor))
    result = {"action": "site", "site_id": str(site), "code": data["code"],
              "name": data["name"]}
    _save_receipt(db, scope, project, "site", key, fingerprint, result)
    return result


def _record_receipt(db, scope, project, data, key, fingerprint, *, pilot=None, session_hash=None):
    order = db.execute("""SELECT id, code, state, issued_by FROM purchase_orders
        WHERE workspace_id=%s AND project_id=%s AND id=%s FOR UPDATE""",
                       (*project, data["purchase_order_id"])).fetchone()
    if order is None:
        raise MaterialError(404, "Unknown purchase order")
    # OD-6: receiver != issuer. Checked after the receipt lookup in
    # change() (exact replays return their stored result) and before any
    # write, so a denial saves no delivery/movement/receipt.
    _require_independent(scope.actor, order["issued_by"],
                         "Purchase order issuer cannot receive its goods")
    if order["state"] != "issued":
        raise MaterialError(409, "Receipts are posted only against an issued purchase order")
    if pilot is not None:
        _session(db, scope, session_hash)
        pilot.require_independent(scope, order["id"], order["issued_by"])
    site = _site(db, project, data["site_id"])
    prepared = []
    for item in data["lines"]:
        line = db.execute("""SELECT id, boq_version, boq_item_id, unit,
                ordered_quantity::text AS ordered, received_quantity::text AS received
            FROM purchase_order_lines
            WHERE workspace_id=%s AND project_id=%s AND order_id=%s AND id=%s
            FOR UPDATE""",
                          (*project, data["purchase_order_id"], item["order_line_id"])).fetchone()
        if line is None:
            raise MaterialError(404, "Unknown purchase order line")
        ordered = Decimal(line["ordered"])
        received = Decimal(line["received"])
        outstanding = ordered - received
        if item["quantity"] > outstanding:
            raise MaterialError(409, "Receipt exceeds the outstanding quantity")
        prepared.append((item, line, received + item["quantity"]))
    receipt = uuid4()
    code = "PN-" + uuid4().hex[:10].upper()
    db.execute("""INSERT INTO delivery_receipts
        (workspace_id, project_id, id, purchase_order_id, site_id, code, received_on, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, receipt, data["purchase_order_id"], data["site_id"], code,
                data["received_on"], scope.actor))
    lines = []
    for position, (item, line, received) in enumerate(prepared, start=1):
        line_id = uuid4()
        db.execute("""INSERT INTO delivery_receipt_lines
            (workspace_id, project_id, receipt_id, id, position, order_id, order_line_id,
             boq_version, boq_item_id, unit, quantity, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, receipt, line_id, position, data["purchase_order_id"],
                    item["order_line_id"], line["boq_version"], line["boq_item_id"],
                    line["unit"], str(item["quantity"]), scope.actor))
        db.execute("""INSERT INTO stock_movements
            (workspace_id, project_id, id, kind, direction, quantity, site_id, boq_version,
             boq_item_id, unit, receipt_line_id, occurred_on, actor_id)
            VALUES (%s,%s,%s,'receipt',1,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, uuid4(), str(item["quantity"]), data["site_id"],
                    line["boq_version"], line["boq_item_id"], line["unit"], line_id,
                    data["received_on"], scope.actor))
        lines.append({"receipt_line_id": str(line_id), "order_line_id": str(line["id"]),
                      "boq_version": line["boq_version"],
                      "boq_item_id": str(line["boq_item_id"]), "unit": line["unit"],
                      "quantity": format(item["quantity"], ".3f"),
                      "received_quantity": format(received, ".3f"),
                      "outstanding_quantity": format(Decimal(line["ordered"]) - received,
                                                     ".3f")})
    result = {"action": "receipt", "receipt_id": str(receipt), "code": code,
              "purchase_order_id": str(data["purchase_order_id"]),
              "purchase_order_code": order["code"], "site_id": str(site["id"]),
              "site_code": site["code"], "received_on": data["received_on"], "lines": lines}
    _save_receipt(db, scope, project, "receipt", key, fingerprint, result)
    return result


def _move(db, scope, project, *, kind, direction, quantity, site_id, boq_version,
          boq_item_id, unit, occurred_on):
    movement = uuid4()
    db.execute("""INSERT INTO stock_movements
        (workspace_id, project_id, id, kind, direction, quantity, site_id, boq_version,
         boq_item_id, unit, occurred_on, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, movement, kind, direction, str(quantity), site_id,
                boq_version, boq_item_id, unit, occurred_on, scope.actor))
    return movement


def _issue(db, scope, project, data, key, fingerprint):
    unit = _pinned_unit(db, project, data["boq_version"], data["boq_item_id"])
    if unit != data["unit"]:
        raise MaterialError(409, "Stock unit does not match the pinned BoQ line")
    site = _site(db, project, data["site_id"])
    _lock_positions(db, scope, [(data["site_id"], data["boq_version"], data["boq_item_id"])])
    available = _available(db, project, data["site_id"], data["boq_version"],
                           data["boq_item_id"])
    if data["quantity"] > available:
        raise MaterialError(409, "Issue exceeds the available site stock")
    movement = _move(db, scope, project, kind="issue", direction=-1,
                     quantity=data["quantity"], site_id=data["site_id"],
                     boq_version=data["boq_version"], boq_item_id=data["boq_item_id"],
                     unit=unit, occurred_on=data["occurred_on"])
    result = {"action": "issue", "movement_id": str(movement), "site_id": str(site["id"]),
              "site_code": site["code"], "boq_version": data["boq_version"],
              "boq_item_id": str(data["boq_item_id"]), "unit": unit,
              "quantity": format(data["quantity"], ".3f"),
              "occurred_on": data["occurred_on"]}
    _save_receipt(db, scope, project, "issue", key, fingerprint, result)
    return result


def _transfer(db, scope, project, data, key, fingerprint):
    unit = _pinned_unit(db, project, data["boq_version"], data["boq_item_id"])
    if unit != data["unit"]:
        raise MaterialError(409, "Stock unit does not match the pinned BoQ line")
    source = _site(db, project, data["from_site_id"])
    target = _site(db, project, data["to_site_id"])
    _lock_positions(db, scope, [(data["from_site_id"], data["boq_version"], data["boq_item_id"]),
                                (data["to_site_id"], data["boq_version"], data["boq_item_id"])])
    available = _available(db, project, data["from_site_id"], data["boq_version"],
                           data["boq_item_id"])
    if data["quantity"] > available:
        raise MaterialError(409, "Transfer exceeds the available site stock")
    transfer = uuid4()
    outgoing, incoming = uuid4(), uuid4()
    db.execute("""INSERT INTO stock_movements
        (workspace_id, project_id, id, kind, direction, quantity, site_id, boq_version,
         boq_item_id, unit, transfer_id, occurred_on, actor_id)
        VALUES (%s,%s,%s,'transfer',-1,%s,%s,%s,%s,%s,%s,%s,%s),
               (%s,%s,%s,'transfer',1,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, outgoing, str(data["quantity"]), source["id"],
                data["boq_version"], data["boq_item_id"], unit, transfer,
                data["occurred_on"], scope.actor,
                *project, incoming, str(data["quantity"]), target["id"],
                data["boq_version"], data["boq_item_id"], unit, transfer,
                data["occurred_on"], scope.actor))
    result = {"action": "transfer", "transfer_id": str(transfer),
              "from_site_id": str(source["id"]), "from_site_code": source["code"],
              "to_site_id": str(target["id"]), "to_site_code": target["code"],
              "boq_version": data["boq_version"], "boq_item_id": str(data["boq_item_id"]),
              "unit": unit, "quantity": format(data["quantity"], ".3f"),
              "occurred_on": data["occurred_on"],
              "movement_ids": [str(outgoing), str(incoming)]}
    _save_receipt(db, scope, project, "transfer", key, fingerprint, result)
    return result


def _remaining(db, project, movement_id):
    row = db.execute("""SELECT COALESCE(sum(quantity), 0)::text AS reversed
        FROM stock_movements
        WHERE workspace_id=%s AND project_id=%s AND reverses_movement_id=%s""",
                     (*project, movement_id)).fetchone()
    return Decimal(row["reversed"])


def _reverse(db, scope, project, data, key, fingerprint):
    # Serialize reversals of one movement; the ledger itself stays append-only and
    # the runtime role has no UPDATE privilege, so no FOR UPDATE is possible.
    db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
        current_schema() || '/stock-reversal/' || %s, 4711))""",
               (f"{scope.workspace}/{scope.project}/{data['movement_id']}",))
    original = db.execute("""SELECT id, kind, direction, quantity::text AS quantity, site_id,
            boq_version, boq_item_id, unit, transfer_id, actor_id
        FROM stock_movements
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                          (*project, data["movement_id"])).fetchone()
    if original is None:
        raise MaterialError(404, "Unknown stock movement")
    legs = [original]
    if original["kind"] == "transfer":
        legs = db.execute("""SELECT id, kind, direction, quantity::text AS quantity, site_id,
                boq_version, boq_item_id, unit, transfer_id, actor_id
            FROM stock_movements
            WHERE workspace_id=%s AND project_id=%s AND transfer_id=%s
            ORDER BY direction""",
                          (*project, original["transfer_id"])).fetchall()
        if len(legs) != 2:
            raise MaterialError(409, "Transfer legs are incomplete")
    # OD-6 executor-distinct interpretation (module docstring): the reverser
    # differs from the original actor of every reversed leg. Checked after
    # the receipt lookup in change(), before any write, so a denial saves
    # no movement/receipt while an exact replay still returns its result.
    for leg in legs:
        _require_independent(scope.actor, leg["actor_id"],
                             "Original actor cannot reverse its movement")
    if original["kind"] == "reversal":
        raise MaterialError(409, "A reversal cannot itself be reversed")
    _lock_positions(db, scope, [(leg["site_id"], leg["boq_version"], leg["boq_item_id"])
                                for leg in legs])
    for leg in legs:
        remaining = Decimal(leg["quantity"]) - _remaining(db, project, leg["id"])
        if data["quantity"] > remaining:
            raise MaterialError(409, "Reversal exceeds the still-unreversed quantity")
        if leg["direction"] == 1:
            available = _available(db, project, leg["site_id"], leg["boq_version"],
                                   leg["boq_item_id"])
            if data["quantity"] > available:
                raise MaterialError(409, "Reversal exceeds the available site stock")
    reversals = []
    for leg in legs:
        movement = uuid4()
        db.execute("""INSERT INTO stock_movements
            (workspace_id, project_id, id, kind, direction, quantity, site_id, boq_version,
             boq_item_id, unit, reverses_movement_id, reason, occurred_on, actor_id)
            VALUES (%s,%s,%s,'reversal',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, movement, -leg["direction"], str(data["quantity"]),
                    leg["site_id"], leg["boq_version"], leg["boq_item_id"], leg["unit"],
                    leg["id"], data["reason"], data["occurred_on"], scope.actor))
        reversals.append(str(movement))
    result = {"action": "reverse", "reversal_movement_ids": reversals,
              "reverses_movement_ids": [str(leg["id"]) for leg in legs],
              "kind": original["kind"], "quantity": format(data["quantity"], ".3f"),
              "reason": data["reason"], "occurred_on": data["occurred_on"]}
    _save_receipt(db, scope, project, "reverse", key, fingerprint, result)
    return result


def _parse_command(record, action):
    if action == "site":
        data = _parse_site(record)
    elif action == "receipt":
        data = _parse_receipt(record)
    elif action == "issue":
        data = _parse_movement(record, transfer=False)
    elif action == "transfer":
        data = _parse_movement(record, transfer=True)
    elif action == "reverse":
        data = _parse_reverse(record)
    else:
        raise MaterialError(400, "Unknown stock action")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    return data, key, fingerprint


def change(db, scope, record, session_hash=None, *, pilot=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid stock command")
    action = record.get("action")
    if pilot is None:
        data, key, fingerprint = _parse_command(record, action)
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            if pilot is not None and session_hash is None:
                raise MaterialError(401, "Session required")
            _authorize(db, scope, manager=True, session_hash=session_hash)
            if pilot is not None:
                pilot.require_command(scope, "deliveries", action)
                data, key, fingerprint = _parse_command(record, action)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/stock/' || %s, 4711))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if pilot is not None and not pilot.owns("deliveries", receipt["result"]):
                    raise MaterialError(404, "Unknown stock command")
                if receipt["fingerprint"] != fingerprint:
                    raise MaterialError(409, "Stock command key reused")
                return receipt["result"]
            if action == "site":
                return _create_site(db, scope, project, data, key, fingerprint)
            if action == "receipt":
                return _record_receipt(db, scope, project, data, key, fingerprint,
                                       pilot=pilot, session_hash=session_hash)
            if action == "issue":
                return _issue(db, scope, project, data, key, fingerprint)
            if action == "transfer":
                return _transfer(db, scope, project, data, key, fingerprint)
            return _reverse(db, scope, project, data, key, fingerprint)
    except UniqueViolation as error:
        # A competing writer won a unique key: the whole command rolled back,
        # so report a reloadable conflict instead of a partial write.
        raise MaterialError(409, "Stock record changed; reload before retry") from error


def command_status(db, scope, key, session_hash=None):
    with db.transaction():
        _authorize(db, scope, session_hash=session_hash)
        receipt = _receipt(db, scope, _uuid(key))
        if receipt is None:
            raise MaterialError(404, "Unknown stock command")
        return receipt["result"]


def _site_page(db, project, limit, after):
    rows = db.execute("""SELECT id AS site_id, code, name, created_at
        FROM stock_sites
        WHERE workspace_id=%s AND project_id=%s AND id > %s
        ORDER BY id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    return items, len(rows) > limit


def _balance_rows(db, project, limit, after):
    sites, more = _site_page(db, project, limit, after)
    ids = [row["site_id"] for row in sites]
    balances = db.execute("""
        SELECT b.site_id, b.boq_version, b.boq_item_id, b.unit,
               b.opening_quantity::text AS opening_quantity,
               b.movement_quantity::text AS movement_quantity,
               b.closing_quantity::text AS closing_quantity,
               w.code AS boq_code, l.name AS boq_name
        FROM stock_balances b
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id)
           = (b.workspace_id, b.project_id, b.boq_item_id)
        JOIN boq_lines l
          ON (l.workspace_id, l.project_id, l.version, l.work_item_id)
           = (b.workspace_id, b.project_id, b.boq_version, b.boq_item_id)
        WHERE b.workspace_id=%s AND b.project_id=%s AND b.site_id = ANY(%s)
        ORDER BY b.site_id, b.boq_version, b.boq_item_id""",
                          (*project, ids)).fetchall() if ids else []
    grouped = {}
    for row in balances:
        row["opening_quantity"] = format(Decimal(row["opening_quantity"]), ".3f")
        row["movement_quantity"] = format(Decimal(row["movement_quantity"]), ".3f")
        row["closing_quantity"] = format(Decimal(row["closing_quantity"]), ".3f")
        grouped.setdefault(row.pop("site_id"), []).append(row)
    for row in sites:
        row["lines"] = grouped.get(row["site_id"], [])
    return {"items": sites, "after": sites[-1]["site_id"] if more else None}


def _movement_rows(db, project, limit, after):
    rows = db.execute("""
        SELECT m.id AS movement_id, m.kind, m.direction, m.quantity::text AS quantity,
               m.site_id, s.code AS site_code, s.name AS site_name,
               m.boq_version, m.boq_item_id, m.unit,
               w.code AS boq_code, l.name AS boq_name,
               m.receipt_line_id, m.transfer_id, m.reverses_movement_id, m.reason,
               m.occurred_on, m.created_at, COALESCE(c.display_name, 'Tài khoản cũ') AS actor,
               o.kind AS reverses_kind, o.quantity::text AS reverses_quantity
        FROM stock_movements m
        JOIN stock_sites s
          ON (s.workspace_id, s.project_id, s.id) = (m.workspace_id, m.project_id, m.site_id)
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (m.workspace_id, m.project_id, m.boq_item_id)
        JOIN boq_lines l
          ON (l.workspace_id, l.project_id, l.version, l.work_item_id)
           = (m.workspace_id, m.project_id, m.boq_version, m.boq_item_id)
        LEFT JOIN stock_movements o
          ON (o.workspace_id, o.project_id, o.id)
           = (m.workspace_id, m.project_id, m.reverses_movement_id)
        LEFT JOIN sandbox_credentials c ON c.account_id = m.actor_id
        WHERE m.workspace_id=%s AND m.project_id=%s AND m.id > %s
        ORDER BY m.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    for row in items:
        row["quantity"] = format(Decimal(row["quantity"]), ".3f")
        if row["reverses_quantity"] is not None:
            row["reverses_quantity"] = format(Decimal(row["reverses_quantity"]), ".3f")
    return {"items": items, "after": items[-1]["movement_id"] if len(rows) > limit else None}


def _delivery_rows(db, project, limit, after):
    rows = db.execute("""
        SELECT r.id AS receipt_id, r.code, r.purchase_order_id, o.code AS order_code,
               o.state AS order_state, r.site_id, s.code AS site_code, s.name AS site_name,
               r.received_on, r.created_at, COALESCE(c.display_name, 'Tài khoản cũ') AS actor
        FROM delivery_receipts r
        JOIN purchase_orders o
          ON (o.workspace_id, o.project_id, o.id)
           = (r.workspace_id, r.project_id, r.purchase_order_id)
        JOIN stock_sites s
          ON (s.workspace_id, s.project_id, s.id) = (r.workspace_id, r.project_id, r.site_id)
        LEFT JOIN sandbox_credentials c ON c.account_id = r.created_by
        WHERE r.workspace_id=%s AND r.project_id=%s AND r.id > %s
        ORDER BY r.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    ids = [row["receipt_id"] for row in items]
    lines = db.execute("""
        SELECT l.receipt_id, l.id AS receipt_line_id, l.position, l.order_line_id,
               l.boq_version, l.boq_item_id, l.unit, l.quantity::text AS quantity,
               w.code AS boq_code, b.name AS boq_name
        FROM delivery_receipt_lines l
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id) = (l.workspace_id, l.project_id, l.boq_item_id)
        JOIN boq_lines b
          ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
           = (l.workspace_id, l.project_id, l.boq_version, l.boq_item_id)
        WHERE l.workspace_id=%s AND l.project_id=%s AND l.receipt_id = ANY(%s)
        ORDER BY l.receipt_id, l.position""",
                        (*project, ids)).fetchall() if ids else []
    grouped = {}
    for row in lines:
        row["quantity"] = format(Decimal(row["quantity"]), ".3f")
        grouped.setdefault(row.pop("receipt_id"), []).append(row)
    for row in items:
        row["lines"] = grouped.get(row["receipt_id"], [])
    return {"items": items, "after": items[-1]["receipt_id"] if len(rows) > limit else None}


def read(db, scope, *, view="balances", limit=50, after=None, session_hash=None):
    if view not in ("sites", "balances", "movements", "deliveries"):
        raise MaterialError(400, "Unknown stock view")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MaterialError(400, "Invalid stock page")
    if after is not None and not isinstance(after, UUID):
        raise MaterialError(400, "Invalid stock page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        result = {"role": role, "project_name": project_name, "view": view}
        if view == "sites":
            rows = _site_page(db, project, limit, after)
            return {**result, "items": rows[0],
                    "after": rows[0][-1]["site_id"] if rows[1] else None}
        if view == "movements":
            return {**result, **_movement_rows(db, project, limit, after)}
        if view == "deliveries":
            return {**result, **_delivery_rows(db, project, limit, after)}
        return {**result, **_balance_rows(db, project, limit, after)}
