"""Bounded live-view pages. Cursors are scoped positions, never access grants."""
import base64
import hashlib
import hmac
import json
import re
import secrets
import unicodedata
from urllib.parse import parse_qsl, urlsplit

_LOCAL_KEY = secrets.token_bytes(32)


class Error(Exception):
    status = 400
    message = "Trang hoặc bộ lọc không hợp lệ. Hãy tải lại từ trang đầu."


def folded(value):
    value = unicodedata.normalize("NFD", str(value or "").casefold())
    return "".join(c for c in value if not unicodedata.combining(c)).replace("đ", "d")


def request_target(target):
    try:
        parts = urlsplit(target)
        if parts.scheme or parts.netloc or parts.fragment or len(parts.query) > 4096:
            raise Error()
        if re.search(r"%(?![0-9a-fA-F]{2})", parts.query):
            raise Error()
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=5)
        params = dict(pairs)
        if len(params) != len(pairs):
            raise Error()
        json.dumps(params, ensure_ascii=False).encode("utf-8")
        return parts.path, params
    except (ValueError, UnicodeError):
        raise Error() from None


def search(sql, fields, query):
    """Wrap an authorized query; identifiers are fixed by the calling code."""
    if not query:
        return sql, ()
    expression = " || ' ' || ".join("COALESCE(" + field + ",'')" for field in fields)
    return "SELECT * FROM (" + sql + ") WHERE instr(search_fold(" + expression + "),?)>0", (folded(query),)


class Page:
    def __init__(self, params, uid, path, key=None, allowed=("q",), extra_scope=None):
        if set(params) - {"limit", "cursor", *allowed}:
            raise Error()
        raw_limit = params.get("limit", "50")
        if not re.fullmatch(r"[0-9]{1,3}", raw_limit):
            raise Error()
        self.limit = int(raw_limit)
        if not 1 <= self.limit <= 100:
            raise Error()
        self.q = params.get("q", "").strip()
        if len(self.q) > 100 or "\x00" in self.q:
            raise Error()
        self.due = params.get("due", "all")
        if "due" in allowed and self.due not in ("all", "overdue", "today", "week", "undated"):
            raise Error()
        scope = [uid, path, self.limit, self.q, self.due, extra_scope]
        self.scope = hashlib.sha256(json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.key = key if key is not None else _LOCAL_KEY
        self.position = None
        token = params.get("cursor")
        if token is not None:
            self.position = self.decode(token)

    def decode(self, token):
        try:
            if len(token) > 2048 or re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token) is None:
                raise Error()
            payload, signature = token.split(".")
            expected = self.sign(payload)
            if not hmac.compare_digest(signature, expected):
                raise Error()
            value = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            if (not isinstance(value, dict) or value.get("v") != 1 or value.get("scope") != self.scope
                    or not isinstance(value.get("last"), list) or not isinstance(value.get("order"), list)):
                raise Error()
            return value
        except (ValueError, UnicodeError, TypeError):
            raise Error() from None

    def sign(self, payload):
        digest = hmac.new(self.key, payload.encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def token(self, row, order):
        value = {"v": 1, "scope": self.scope, "last": [row[name] for name, _ in order], "order": order}
        payload = base64.urlsafe_b64encode(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii").rstrip("=")
        return payload + "." + self.sign(payload)

    def select(self, con, sql, args, order, transform=None):
        # The SQL and ordering columns come only from fixed route definitions.
        if not order or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field) for field, _ in order):
            raise ValueError("Invalid internal page order")
        query = "SELECT * FROM (" + sql + ") AS page"
        values = list(args)
        if self.position is not None:
            expected = [[field, descending] for field, descending in order]
            last = self.position["last"]
            if (self.position["order"] != expected or len(last) != len(order)
                    or any(type(value) not in (str, int) for value in last)):
                raise Error()
            clauses = []
            for i, (field, descending) in enumerate(order):
                clause = [previous + "=?" for previous, _ in order[:i]]
                clause.append(field + ("<?" if descending else ">?"))
                clauses.append("(" + " AND ".join(clause) + ")")
                values.extend(last[:i + 1])
            query += " WHERE " + " OR ".join(clauses)
        query += " ORDER BY " + ",".join(field + (" DESC" if descending else " ASC") for field, descending in order)
        query += " LIMIT ?"
        rows = [dict(row) for row in con.execute(query, (*values, self.limit + 1))]
        more = len(rows) > self.limit
        rows = rows[:self.limit]
        cursor = self.token(rows[-1], order) if more else None
        items = []
        for row in rows:
            item = transform(row) if transform else row
            items.append({field: value for field, value in item.items() if not field.startswith("_cursor_")})
        return {"items": items, "next_cursor": cursor, "limit": self.limit}


def history_fields(page, name="history"):
    return {name: page["items"], name + "_next_cursor": page["next_cursor"], name + "_limit": page["limit"]}
