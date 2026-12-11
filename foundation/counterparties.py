"""Project counterparties and revisioned owner/subcontract agreements.

Row 11 keeps the organizations a project deals with (client, supplier,
subcontractor) together with their contacts. Organizations are workspace-scoped
so the same organization can hold a different project role on another project.
Row 12 keeps agreements whose lines pin the exact BoQ baseline version, work
item and published unit; each revision appends a version with a reason and the
prior awarded quantity/rate stays readable.
"""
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
MAX_VERSION = 2**31 - 1
MAX_CONTACTS = 20
MAX_LINES = 50
MAX_HISTORY = 20
ROLES = ("client", "supplier", "subcontractor")
KINDS = ("owner", "subcontract")
UNITS = ("m", "m2", "m3", "kg", "t", "cai", "bo", "cong", "ls")
QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,3})?")
RATE = re.compile(r"0|[1-9][0-9]{0,14}")
CODE = re.compile(r"[A-Z0-9][A-Z0-9._/-]{0,31}")
TAX_CODE = re.compile(r"[0-9]{10}(?:-[0-9]{3})?")
PHONE = re.compile(r"[0-9+(). -]{3,40}")
EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}")


def _expect(record, fields, message):
    if not isinstance(record, dict) or set(record) != fields:
        raise MaterialError(400, message)


def _uuid(value):
    return identifier(value)


def _quantity(value):
    if not isinstance(value, str) or not QUANTITY.fullmatch(value):
        raise MaterialError(400, "Invalid awarded quantity")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise MaterialError(400, "Invalid awarded quantity") from error
    if parsed <= 0 or parsed > Decimal("999999999.999"):
        raise MaterialError(400, "Invalid awarded quantity")
    return parsed


def _rate(value):
    if not isinstance(value, str) or not RATE.fullmatch(value):
        raise MaterialError(400, "Invalid awarded rate")
    parsed = int(value)
    if parsed > 999999999999999:
        raise MaterialError(400, "Invalid awarded rate")
    return parsed


def _unit(value):
    if value not in UNITS:
        raise MaterialError(400, "Invalid agreement unit")
    return value


def _boq_version(value):
    if type(value) is not int or not 1 <= value <= MAX_VERSION:
        raise MaterialError(400, "Invalid BoQ version")
    return value


def _tax_code(value):
    if value is None:
        return None
    if not isinstance(value, str) or not TAX_CODE.fullmatch(value):
        raise MaterialError(400, "Invalid tax code")
    return value


def _contact(source):
    _expect(source, {"name", "position", "phone", "email"}, "Invalid contact fields")
    position = source["position"]
    if position is not None:
        position = _short(position, 100)
    phone = source["phone"]
    if phone is not None:
        if not isinstance(phone, str) or not PHONE.fullmatch(phone):
            raise MaterialError(400, "Invalid contact phone")
    email = source["email"]
    if email is not None:
        if not isinstance(email, str) or not EMAIL.fullmatch(email):
            raise MaterialError(400, "Invalid contact email")
    return {"name": _short(source["name"], 100), "position": position,
            "phone": phone, "email": email}


def _parse_counterparty(record):
    _expect(record, {"action", "key", "role", "name", "tax_code", "contacts"},
            "Invalid counterparty fields")
    role = record["role"]
    if role not in ROLES:
        raise MaterialError(400, "Invalid counterparty role")
    contacts = record["contacts"]
    if not isinstance(contacts, list) or len(contacts) > MAX_CONTACTS:
        raise MaterialError(400, "Invalid contacts")
    return {"role": role, "name": _short(record["name"], 150),
            "tax_code": _tax_code(record["tax_code"]),
            "contacts": [_contact(item) for item in contacts]}


def _parse_line(source):
    _expect(source, {"boq_version", "boq_item_id", "quantity", "unit", "rate_vnd"},
            "Invalid agreement line fields")
    return {"boq_version": _boq_version(source["boq_version"]),
            "boq_item_id": _uuid(source["boq_item_id"]),
            "quantity": _quantity(source["quantity"]),
            "unit": _unit(source["unit"]),
            "rate_vnd": _rate(source["rate_vnd"])}


def _parse_agreement(record):
    _expect(record, {"action", "key", "counterparty_id", "kind", "code", "title", "lines"},
            "Invalid agreement fields")
    kind = record["kind"]
    if kind not in KINDS:
        raise MaterialError(400, "Invalid agreement kind")
    code = record["code"]
    if not isinstance(code, str) or not CODE.fullmatch(code):
        raise MaterialError(400, "Invalid agreement code")
    lines = record["lines"]
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES:
        raise MaterialError(400, "Invalid agreement lines")
    return {"counterparty_id": _uuid(record["counterparty_id"]), "kind": kind, "code": code,
            "title": _short(record["title"], 150), "lines": [_parse_line(item) for item in lines]}


def _parse_revise(record):
    _expect(record, {"action", "key", "agreement_id", "line_id", "expected_version",
                     "quantity", "unit", "rate_vnd", "reason"}, "Invalid revision fields")
    version = record["expected_version"]
    if type(version) is not int or not 1 <= version <= MAX_VERSION:
        raise MaterialError(400, "Invalid agreement line version")
    return {"agreement_id": _uuid(record["agreement_id"]), "line_id": _uuid(record["line_id"]),
            "expected_version": version, "quantity": _quantity(record["quantity"]),
            "unit": _unit(record["unit"]), "rate_vnd": _rate(record["rate_vnd"]),
            "reason": _short(record["reason"], 1000)}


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


def _receipt(db, scope, key):
    return db.execute("""SELECT action, fingerprint, result FROM counterparty_commands
        WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                      (scope.workspace, scope.project, scope.actor, key)).fetchone()


def _save_receipt(db, scope, project, action, key, fingerprint, result):
    db.execute("""INSERT INTO counterparty_commands
        (workspace_id, project_id, actor_id, command_key, action, fingerprint, result)
        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
               (*project, scope.actor, key, action, fingerprint, Jsonb(result)))


def _create_counterparty(db, scope, project, data, key, fingerprint):
    organization = db.execute("""SELECT id, tax_code FROM counterparty_organizations
        WHERE workspace_id=%s AND name=%s""", (scope.workspace, data["name"])).fetchone()
    if organization is None:
        organization_id = uuid4()
        db.execute("""INSERT INTO counterparty_organizations
            (workspace_id, id, name, tax_code, created_by) VALUES (%s,%s,%s,%s,%s)""",
                   (scope.workspace, organization_id, data["name"], data["tax_code"],
                    scope.actor))
    else:
        if (data["tax_code"] is not None and organization["tax_code"] is not None
                and organization["tax_code"] != data["tax_code"]):
            raise MaterialError(409, "Organization tax code differs")
        organization_id = organization["id"]
    if db.execute("""SELECT 1 FROM project_counterparties
            WHERE workspace_id=%s AND project_id=%s AND organization_id=%s AND role=%s""",
                  (*project, organization_id, data["role"])).fetchone():
        raise MaterialError(409, "Counterparty already holds this role on the project")
    counterparty = uuid4()
    db.execute("""INSERT INTO project_counterparties
        (workspace_id, project_id, id, organization_id, role, created_by)
        VALUES (%s,%s,%s,%s,%s,%s)""",
               (*project, counterparty, organization_id, data["role"], scope.actor))
    contacts = []
    for item in data["contacts"]:
        contact_id = uuid4()
        db.execute("""INSERT INTO counterparty_contacts
            (workspace_id, project_id, counterparty_id, id, name, position, phone, email,
             created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project, counterparty, contact_id, item["name"], item["position"],
                    item["phone"], item["email"], scope.actor))
        contacts.append({"id": str(contact_id), **item})
    result = {"action": "counterparty", "counterparty_id": str(counterparty),
              "organization_id": str(organization_id), "name": data["name"],
              "role": data["role"], "tax_code": data["tax_code"], "contacts": contacts}
    _save_receipt(db, scope, project, "counterparty", key, fingerprint, result)
    return result


def _create_agreement(db, scope, project, data, key, fingerprint):
    counterparty = db.execute("""SELECT role FROM project_counterparties
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                              (*project, data["counterparty_id"])).fetchone()
    if counterparty is None:
        raise MaterialError(404, "Unknown counterparty")
    role = counterparty["role"]
    if data["kind"] == "owner" and role != "client":
        raise MaterialError(409, "Owner agreement requires a client counterparty")
    if data["kind"] == "subcontract" and role not in ("supplier", "subcontractor"):
        raise MaterialError(409, "Subcontract agreement requires a supplier or subcontractor")
    if db.execute("""SELECT 1 FROM agreements
            WHERE workspace_id=%s AND project_id=%s AND code=%s""",
                  (*project, data["code"])).fetchone():
        raise MaterialError(409, "Agreement code already used on the project")
    agreement = uuid4()
    db.execute("""INSERT INTO agreements
        (workspace_id, project_id, id, counterparty_id, kind, code, title, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, agreement, data["counterparty_id"], data["kind"], data["code"],
                data["title"], scope.actor))
    lines = []
    for item in data["lines"]:
        line = db.execute("""SELECT unit FROM boq_lines
            WHERE workspace_id=%s AND project_id=%s AND version=%s AND work_item_id=%s""",
                          (*project, item["boq_version"], item["boq_item_id"])).fetchone()
        if line is None or line["unit"] == "":
            raise MaterialError(409, "Agreement line is not pinned to a measured BoQ line")
        if line["unit"] != item["unit"]:
            raise MaterialError(409, "Agreement line unit does not match the pinned BoQ line")
        line_id = uuid4()
        db.execute("""INSERT INTO agreement_lines
            (workspace_id, project_id, agreement_id, id, created_by)
            VALUES (%s,%s,%s,%s,%s)""", (*project, agreement, line_id, scope.actor))
        db.execute("""INSERT INTO agreement_line_versions
            (workspace_id, project_id, agreement_id, line_id, version, boq_version,
             boq_item_id, unit, quantity, rate_vnd, actor_id)
            VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,%s)""",
                   (*project, agreement, line_id, item["boq_version"], item["boq_item_id"],
                    item["unit"], str(item["quantity"]), item["rate_vnd"], scope.actor))
        lines.append({"line_id": str(line_id), "version": 1,
                      "boq_version": item["boq_version"],
                      "boq_item_id": str(item["boq_item_id"]), "unit": item["unit"],
                      "quantity": format(item["quantity"], ".3f"),
                      "rate_vnd": item["rate_vnd"],
                      "amount_vnd": (int(item["quantity"] * 1000) * item["rate_vnd"]
                                     + 500) // 1000})
    result = {"action": "agreement", "agreement_id": str(agreement),
              "counterparty_id": str(data["counterparty_id"]), "kind": data["kind"],
              "code": data["code"], "title": data["title"], "lines": lines}
    _save_receipt(db, scope, project, "agreement", key, fingerprint, result)
    return result


def _revise_line(db, scope, project, data, key, fingerprint):
    agreement = db.execute("""SELECT id FROM agreements
        WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                           (*project, data["agreement_id"])).fetchone()
    if agreement is None:
        raise MaterialError(404, "Unknown agreement")
    if db.execute("""SELECT 1 FROM agreement_lines WHERE workspace_id=%s AND project_id=%s
            AND agreement_id=%s AND id=%s""",
                  (*project, data["agreement_id"], data["line_id"])).fetchone() is None:
        raise MaterialError(404, "Unknown agreement line")
    head = db.execute("""SELECT version, boq_version, boq_item_id, unit, quantity::text AS quantity,
            rate_vnd::text AS rate_vnd
        FROM agreement_line_versions
        WHERE workspace_id=%s AND project_id=%s AND agreement_id=%s AND line_id=%s
        ORDER BY version DESC LIMIT 1""",
                      (*project, data["agreement_id"], data["line_id"])).fetchone()
    if head is None or head["version"] != data["expected_version"]:
        raise MaterialError(409, "Agreement line changed; reload before retry")
    if head["unit"] != data["unit"]:
        raise MaterialError(400, "Agreement line unit does not match the pinned unit")
    version = head["version"] + 1
    db.execute("""INSERT INTO agreement_line_versions
        (workspace_id, project_id, agreement_id, line_id, version, supersedes_version,
         boq_version, boq_item_id, unit, quantity, rate_vnd, reason, actor_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (*project, data["agreement_id"], data["line_id"], version, head["version"],
                head["boq_version"], head["boq_item_id"], head["unit"], str(data["quantity"]),
                data["rate_vnd"], data["reason"], scope.actor))
    result = {"action": "revise", "agreement_id": str(data["agreement_id"]),
              "line_id": str(data["line_id"]), "version": version,
              "supersedes_version": head["version"], "unit": head["unit"],
              "quantity": format(data["quantity"], ".3f"), "rate_vnd": data["rate_vnd"],
              "reason": data["reason"]}
    _save_receipt(db, scope, project, "revise", key, fingerprint, result)
    return result


def change(db, scope, record, session_hash=None):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid counterparty command")
    action = record.get("action")
    if action == "counterparty":
        data = _parse_counterparty(record)
    elif action == "agreement":
        data = _parse_agreement(record)
    elif action == "revise":
        data = _parse_revise(record)
    else:
        raise MaterialError(400, "Unknown counterparty action")
    key = identifier(record["key"])
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    fingerprint = sha256(canonical.encode("utf-8")).digest()
    project = (scope.workspace, scope.project)
    try:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            _authorize(db, scope, manager=True, session_hash=session_hash)
            db.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
                current_schema() || '/counterparty/' || %s, 4711))""",
                       (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
            if session_hash is not None:
                _session(db, scope, session_hash)
            if receipt := _receipt(db, scope, key):
                if receipt["fingerprint"] != fingerprint:
                    raise MaterialError(409, "Counterparty command key reused")
                return receipt["result"]
            if action == "counterparty":
                return _create_counterparty(db, scope, project, data, key, fingerprint)
            if action == "agreement":
                return _create_agreement(db, scope, project, data, key, fingerprint)
            return _revise_line(db, scope, project, data, key, fingerprint)
    except UniqueViolation as error:
        # A competing writer won the organization/role/code/version unique key:
        # the whole command rolled back, so report a reloadable conflict.
        raise MaterialError(409, "Counterparty or agreement changed; reload before retry") from error


def _counterparty_rows(db, project, limit, after):
    rows = db.execute("""SELECT c.id, c.role, c.organization_id, o.name, o.tax_code,
            c.created_at
        FROM project_counterparties c
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (c.workspace_id, c.organization_id)
        WHERE c.workspace_id=%s AND c.project_id=%s AND c.id > %s
        ORDER BY c.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    ids = [row["id"] for row in items]
    contacts = db.execute("""SELECT counterparty_id, id, name, position, phone, email
        FROM counterparty_contacts
        WHERE workspace_id=%s AND project_id=%s AND counterparty_id = ANY(%s)
        ORDER BY name, id""", (*project, ids)).fetchall() if ids else []
    by_counterparty = {id_: [] for id_ in ids}
    for contact in contacts:
        by_counterparty[contact.pop("counterparty_id")].append(contact)
    for row in items:
        row["contacts"] = by_counterparty[row["id"]]
        row["counterparty_id"] = row.pop("id")
    return {"items": items, "after": items[-1]["counterparty_id"] if len(rows) > limit else None}


def _agreement_rows(db, project, limit, after):
    rows = db.execute("""SELECT a.id, a.kind, a.code, a.title, a.counterparty_id, a.created_at,
            c.role, o.id AS organization_id, o.name AS organization_name
        FROM agreements a
        JOIN project_counterparties c
          ON (c.workspace_id, c.project_id, c.id)
           = (a.workspace_id, a.project_id, a.counterparty_id)
        JOIN counterparty_organizations o
          ON (o.workspace_id, o.id) = (c.workspace_id, c.organization_id)
        WHERE a.workspace_id=%s AND a.project_id=%s AND a.id > %s
        ORDER BY a.id LIMIT %s""",
                      (*project, after or UUID(int=0), limit + 1)).fetchall()
    items = rows[:limit]
    ids = [row["id"] for row in items]
    versions = db.execute("""SELECT l.agreement_id, l.id AS line_id, lv.version,
            lv.supersedes_version, lv.boq_version, lv.boq_item_id, lv.unit,
            lv.quantity::text AS quantity, lv.rate_vnd, lv.amount_vnd, lv.reason, lv.created_at,
            w.code AS boq_code, b.name AS boq_name,
            COALESCE(a.display_name, 'Tài khoản cũ') AS actor
        FROM agreement_lines l
        JOIN agreement_line_versions lv
          ON (lv.workspace_id, lv.project_id, lv.agreement_id, lv.line_id)
           = (l.workspace_id, l.project_id, l.agreement_id, l.id)
        JOIN boq_work_items w
          ON (w.workspace_id, w.project_id, w.id)
           = (lv.workspace_id, lv.project_id, lv.boq_item_id)
        JOIN boq_lines b
          ON (b.workspace_id, b.project_id, b.version, b.work_item_id)
           = (lv.workspace_id, lv.project_id, lv.boq_version, lv.boq_item_id)
        LEFT JOIN sandbox_credentials a ON a.account_id = lv.actor_id
        WHERE l.workspace_id=%s AND l.project_id=%s AND l.agreement_id = ANY(%s)
        ORDER BY l.agreement_id, l.id, lv.version""",
                          (*project, ids)).fetchall() if ids else []
    lines = {}
    for row in versions:
        line = lines.setdefault((row.pop("agreement_id"), row.pop("line_id")), [])
        row["quantity"] = format(Decimal(row["quantity"]), ".3f")
        row["rate_vnd"] = int(row["rate_vnd"])
        row["amount_vnd"] = int(row["amount_vnd"])
        line.append(row)
    grouped = {}
    for (agreement, line_id), history in lines.items():
        current = history[-1]
        grouped.setdefault(agreement, []).append({
            "line_id": line_id, "version": current["version"],
            "supersedes_version": current["supersedes_version"],
            "boq_version": current["boq_version"], "boq_item_id": current["boq_item_id"],
            "boq_code": current["boq_code"], "boq_name": current["boq_name"],
            "unit": current["unit"], "quantity": current["quantity"],
            "rate_vnd": current["rate_vnd"], "amount_vnd": current["amount_vnd"],
            "reason": current["reason"],
            "history": history[-MAX_HISTORY:],
            "history_truncated": len(history) > MAX_HISTORY})
    for row in items:
        row["lines"] = sorted(grouped.get(row["id"], []), key=lambda line: line["line_id"])
    return {"items": items, "after": items[-1]["id"] if len(rows) > limit else None}


def read(db, scope, *, view="counterparties", limit=50, after=None, session_hash=None):
    if view not in ("counterparties", "agreements"):
        raise MaterialError(400, "Unknown counterparty view")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise MaterialError(400, "Invalid counterparty page")
    if after is not None and not isinstance(after, UUID):
        raise MaterialError(400, "Invalid counterparty page")
    project = (scope.workspace, scope.project)
    with db.transaction():
        role = _authorize(db, scope, session_hash=session_hash)
        project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",
                                  project).fetchone()["name"]
        result = {"role": role, "project_name": project_name, "view": view}
        if view == "agreements":
            return {**result, **_agreement_rows(db, project, limit, after)}
        return {**result, **_counterparty_rows(db, project, limit, after)}
