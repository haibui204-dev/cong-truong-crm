"""Loopback-only WSGI adapter for the synthetic PostgreSQL slice."""
from base64 import urlsafe_b64encode, urlsafe_b64decode
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import scrypt, sha256
from hmac import compare_digest, digest
import json
from pathlib import Path
import re
from secrets import token_urlsafe
from struct import Struct
from urllib.parse import parse_qs
from uuid import UUID

import psycopg

try:
    from psycopg_pool.errors import PoolTimeout, TooManyRequests
except ImportError:  # pragma: no cover - pool package always present in slice
    PoolTimeout = TooManyRequests = psycopg.OperationalError

from .material_requests import MaterialError, Scope, _membership, _session, command, list_requests
from . import attendance, boq, budget, cashflow, certification, claims, counterparties, diary, dossiers, payables, portfolio, progress, project_files, quantities, reports, schedule, stock, supply, tasks
from .runtime_roles import RuntimeRoleError, connect_runtime

STATIC = Path(__file__).with_name("static")
COOKIE = "crm_sandbox"
TTL = 3600
MAX_BODY = 8192
CLAIM_CURSOR_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
CLAIM_CURSOR_MICROSECOND = timedelta(microseconds=1)
CLAIM_CURSOR_SIZE = 24  # signed UTC microseconds and UUID bytes
MAX_DOSSIER_BODY = 65536
ROOT = r"/api/workspaces/([^/]+)/projects/([^/]+)/materials"
TASKS = r"/api/workspaces/([^/]+)/projects/([^/]+)/tasks(?:/([^/]+))?"
BOQ = r"/api/workspaces/([^/]+)/projects/([^/]+)/boq(?:/(preview|imports/[^/]+|[1-9][0-9]{0,9}))?"
SCHEDULE = r"/api/workspaces/([^/]+)/projects/([^/]+)/schedule(?:/(commands/[^/]+|[1-9][0-9]{0,9}))?"
DIARY = r"/api/workspaces/([^/]+)/projects/([^/]+)/diary(?:/(commands/[^/]+|[0-9]{4}-[0-9]{2}-[0-9]{2}(?:/history)?))?"
DIARY_HISTORY = Struct(">IIH")  # snapshot version, exclusive boundary, project role
DIARY_ROLES = {"member": 1, "manager": 2}
QUANTITIES = r"/api/workspaces/([^/]+)/projects/([^/]+)/quantities(?:/(commands/[^/]+))?"
PROGRESS = r"/api/workspaces/([^/]+)/projects/([^/]+)/progress"
COUNTERPARTIES = r"/api/workspaces/([^/]+)/projects/([^/]+)/counterparties"
AGREEMENTS = r"/api/workspaces/([^/]+)/projects/([^/]+)/agreements"
ALLOWANCES = r"/api/workspaces/([^/]+)/projects/([^/]+)/allowances(?:/(commands/[^/]+))?"
PURCHASE_ORDERS = r"/api/workspaces/([^/]+)/projects/([^/]+)/purchase-orders(?:/(commands/[^/]+))?"
STOCK_SITES = r"/api/workspaces/([^/]+)/projects/([^/]+)/stock-sites(?:/(commands/[^/]+))?"
DELIVERIES = r"/api/workspaces/([^/]+)/projects/([^/]+)/deliveries(?:/(commands/[^/]+))?"
STOCK = r"/api/workspaces/([^/]+)/projects/([^/]+)/stock(?:/(commands/[^/]+))?"
ATTENDANCE = r"/api/workspaces/([^/]+)/projects/([^/]+)/attendance(?:/(commands/[^/]+))?"
CERTIFICATIONS = r"/api/workspaces/([^/]+)/projects/([^/]+)/certifications(?:/(commands/[^/]+))?"
CLAIMS = r"/api/workspaces/([^/]+)/projects/([^/]+)/claims(?:/(commands/[^/]+|[0-9a-fA-F-]{36}))?"
ADVANCES = r"/api/workspaces/([^/]+)/projects/([^/]+)/advances"
SETTLEMENTS = r"/api/workspaces/([^/]+)/projects/([^/]+)/settlements"
PAYABLES = r"/api/workspaces/([^/]+)/projects/([^/]+)/payables(?:/(commands/[^/]+|[0-9a-fA-F-]{36}))?"
BUDGET = r"/api/workspaces/([^/]+)/projects/([^/]+)/budget(?:/(commands/[^/]+))?"
CASHFLOW = r"/api/workspaces/([^/]+)/projects/([^/]+)/cashflow"
REPORTS = r"/api/workspaces/([^/]+)/projects/([^/]+)/reports"
PORTFOLIO = r"/api/workspaces/([^/]+)/portfolio"
PORTFOLIO_ALERTS = r"/api/workspaces/([^/]+)/portfolio/alerts/([0-9a-f]{32})"
DOSSIERS = r"/api/workspaces/([^/]+)/projects/([^/]+)/dossiers(?:/([^/]+))?"
DOSSIER_FILES = r"/api/workspaces/([^/]+)/projects/([^/]+)/dossiers/([^/]+)/revisions/([^/]+)/files(?:/([^/]+))?"
MESSAGES = {
    400: "Kiểm tra lại dữ liệu nhập.",
    401: "Vui lòng đăng nhập bằng tài khoản thử nghiệm.",
    403: "Bạn không có quyền thực hiện thao tác này.",
    404: "Không tìm thấy hồ sơ hoặc dự án.",
    405: "Thao tác không được hỗ trợ.",
    409: "Hồ sơ đã thay đổi hoặc mã gửi đã được dùng. Hãy tải lại.",
    413: "Dữ liệu gửi vượt giới hạn.",
    503: "Hệ thống tạm bận. Bạn có thể thử lại.",
}
STATUS = {200:"OK", 201:"Created", 400:"Bad Request", 401:"Unauthorized", 403:"Forbidden",
          404:"Not Found", 405:"Method Not Allowed", 409:"Conflict", 413:"Payload Too Large",
          503:"Service Unavailable"}


def password_verifier(password, salt):
    return scrypt(password.encode("utf-8"), salt=bytes(salt), n=2**14, r=8, p=1, dklen=32)


def uuid(value):
    try:
        if not isinstance(value, str) or len(value) != 36:
            raise ValueError
        result = UUID(value)
        if str(result) != value:
            raise ValueError
        return result
    except ValueError as error:
        raise MaterialError(400, "Invalid ID") from error


def no_duplicate_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON fields")
    return result


def body(env, maximum=MAX_BODY):
    if env.get("CONTENT_TYPE", "").split(";")[0].strip() != "application/json":
        raise MaterialError(400, "JSON required")
    size = env.get("CONTENT_LENGTH") or ""
    if not re.fullmatch(r"[0-9]{1,8}", size):
        raise MaterialError(400, "Content length required")
    size = int(size)
    if size > maximum:
        raise MaterialError(413, "Too large")
    try:
        raw = env["wsgi.input"].read(size)
        if len(raw) != size:
            raise ValueError
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicate_fields)
        if not isinstance(record, dict):
            raise ValueError
        return record
    except (ValueError, RecursionError) as error:
        raise MaterialError(400, "Invalid JSON") from error


def json_default(value):
    if isinstance(value, UUID):
        return str(value)
    return value.isoformat()


class App:
    _claims_pilot = None
    _payables_api_only = False

    def __init__(self, dsn, schema, origin, cursor_key, *, object_store=None):
        if not re.fullmatch(r"crm_(?:sandbox|test)_[a-z0-9_]{1,40}", schema):
            raise ValueError("Use a dedicated synthetic schema")
        if not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", origin) or len(cursor_key) < 32:
            raise ValueError("Use an explicit loopback origin and shared signing key")
        self.dsn, self.schema = dsn, schema
        self.origin, self.host, self.cursor_key = origin, origin.removeprefix("http://"), cursor_key
        self.object_store = object_store

    def connect(self):
        return connect_runtime(self.dsn, self.schema)

    def connection(self):
        return closing(self.connect())

    def __call__(self, env, respond):
        headers = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Referrer-Policy", "no-referrer"),
                   ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")]
        mime = "application/json; charset=utf-8"
        try:
            if env.get("HTTP_HOST") != self.host:
                raise MaterialError(403, "Unexpected host")
            method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
            if len(path) > 300 or len(env.get("QUERY_STRING", "")) > 1024:
                raise MaterialError(400, "URI too long")
            asset = {"/boq":("boq.html","text/html"), "/boq.js":("boq.js","text/javascript"),
                     "/schedule":("schedule.html","text/html"), "/schedule.js":("schedule.js","text/javascript"),
                     "/diary":("diary.html","text/html"), "/diary.js":("diary.js","text/javascript"),
                     "/progress":("progress.html","text/html"), "/progress.js":("progress.js","text/javascript"),
                     "/counterparties":("counterparties.html","text/html"),
                     "/counterparties.js":("counterparties.js","text/javascript"),
                     "/supply":("supply.html","text/html"),
                     "/supply.js":("supply.js","text/javascript"),
                     "/stock":("stock.html","text/html"),
                     "/stock.js":("stock.js","text/javascript"),
                     "/attendance":("attendance.html","text/html"),
                     "/attendance.js":("attendance.js","text/javascript"),
                     "/certifications":("certifications.html","text/html"),
                     "/certifications.js":("certifications.js","text/javascript"),
                     "/claims":("claims.html","text/html"),
                     "/claims.js":("claims.js","text/javascript"),
                     "/payables":("payables.html","text/html"),
                     "/payables.js":("payables.js","text/javascript"),
                     "/budget":("budget.html","text/html"),
                     "/budget.js":("budget.js","text/javascript"),
                     "/cashflow":("cashflow.html","text/html"),
                     "/cashflow.js":("cashflow.js","text/javascript"),
                     "/portfolio":("portfolio.html","text/html"),
                     "/portfolio.js":("portfolio.js","text/javascript"),
                     "/reports":("reports.html","text/html"),
                     "/reports.js":("reports.js","text/javascript"),
                     "/tasks":("tasks.html","text/html"), "/tasks.js":("tasks.js","text/javascript"),
                     "/dossiers":("dossiers.html","text/html"), "/dossiers.js":("dossiers.js","text/javascript"),
                     "/":("index.html","text/html"), "/app.js":("app.js","text/javascript"),
                     "/style.css":("style.css","text/css")}.get(path)
            if (asset and method == "GET" and self._claims_pilot is None
                    and not self._payables_api_only):
                filename, media = asset
                status, payload, mime = 200, (STATIC / filename).read_bytes(), media + "; charset=utf-8"
            else:
                if method in {"POST", "DELETE"} and env.get("HTTP_ORIGIN") != self.origin:
                    raise MaterialError(403, "Unexpected origin")
                status, result, extra = self.api(env, method, path)
                headers += extra
                if isinstance(result, bytes):
                    payload, mime = result, None
                else:
                    payload = json.dumps(result, ensure_ascii=False, default=json_default).encode()
        except boq.RowErrors as error:
            status = error.status
            payload = json.dumps({"message": MESSAGES[status], "errors": error.errors}, ensure_ascii=False).encode()
        except MaterialError as error:
            status = error.status
            payload = json.dumps({"message":MESSAGES[status]}, ensure_ascii=False).encode()
        except (RuntimeRoleError, psycopg.OperationalError, psycopg.errors.QueryCanceled,
                psycopg.errors.LockNotAvailable, PoolTimeout, TooManyRequests):
            # Pool acquisition failures (timeout while waiting for a
            # connection, queue full) are admission control, not crashes:
            # report the existing JSON 503 so callers can retry.
            status = 503
            payload = json.dumps({"message":MESSAGES[status]}, ensure_ascii=False).encode()
        if mime is not None:
            headers.append(("Content-Type", mime))
        respond(f"{status} {STATUS[status]}", headers + [("Content-Length",str(len(payload)))])
        return [payload]

    def token_hash(self, env):
        m = re.search(rf"(?:^|;\s*){COOKIE}=([A-Za-z0-9_-]{{43}})(?=;|$)",
                      env.get("HTTP_COOKIE",""))
        return sha256(m[1].encode()).digest() if m else None

    def set_cookie(self, token="", age=0):
        # Deliberately HTTP loopback only. Production needs HTTPS and Secure cookies.
        return [("Set-Cookie",f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}")]

    def login(self, db, env):
        record = body(env)
        if set(record) != {"login","password"}:
            raise MaterialError(400,"Invalid login payload")
        login, password = record["login"], record["password"]
        if not isinstance(login,str) or not re.fullmatch(r"[a-z0-9_-]{1,40}",login):
            raise MaterialError(401,"Login failed")
        if not isinstance(password,str) or not 1 <= len(password) <= 128:
            raise MaterialError(401,"Login failed")
        try:
            password.encode("utf-8")
        except UnicodeEncodeError as error:
            raise MaterialError(401,"Login failed") from error
        row = db.execute("SELECT account_id,display_name,salt,verifier FROM sandbox_credentials WHERE login=%s AND enabled",
                         (login,)).fetchone()
        check = password_verifier(password, row["salt"] if row else b"\0"*16)
        if not compare_digest(check, bytes(row["verifier"]) if row else b"\0"*32) or not row:
            raise MaterialError(401,"Login failed")
        token = token_urlsafe(32)
        db.execute("""INSERT INTO sandbox_sessions VALUES (%s,%s,clock_timestamp()+make_interval(secs=>%s))
            ON CONFLICT (account_id) DO UPDATE SET token_hash=EXCLUDED.token_hash, expires_at=EXCLUDED.expires_at""",
                   (row["account_id"],sha256(token.encode()).digest(),TTL))
        return 200, {"id":row["account_id"],"display_name":row["display_name"]}, self.set_cookie(token,TTL)

    def identity(self, db, env):
        row = db.execute("""SELECT c.account_id AS id,c.display_name FROM sandbox_sessions s
            JOIN sandbox_credentials c USING (account_id) WHERE s.token_hash=%s AND c.enabled
            AND s.expires_at > clock_timestamp()""", (self.token_hash(env),)).fetchone()
        if not row:
            raise MaterialError(401,"Session required")
        return row

    def cursor(self, binding, anchor=None, token=None, size=16):
        binding = binding.encode()
        if token is None:
            if anchor is None:
                return None
            return urlsafe_b64encode(anchor + digest(self.cursor_key,binding+anchor,"sha256")).decode().rstrip("=")
        encoded_size = ((size + 32) * 8 + 5) // 6
        if not re.fullmatch(r"[A-Za-z0-9_-]{"+str(encoded_size)+r"}",token):
            raise MaterialError(400,"Invalid cursor")
        raw = urlsafe_b64decode(token + "=" * (-len(token)%4))
        if not compare_digest(raw[size:], digest(self.cursor_key,binding+raw[:size],"sha256")):
            raise MaterialError(400,"Invalid cursor")
        return raw[:size]

    def require_account(self, env, identity):
        expected = env.get("HTTP_X_CRM_ACCOUNT")
        if expected is not None and expected != str(identity["id"]):
            raise MaterialError(403, "Account changed")

    def api(self, env, method, path):
        query = env.get("QUERY_STRING","")
        dossier_match = re.fullmatch(DOSSIERS,path)
        boq_match = re.fullmatch(BOQ, path)
        schedule_match = re.fullmatch(SCHEDULE, path)
        diary_match = re.fullmatch(DIARY, path)
        quantity_match = re.fullmatch(QUANTITIES, path)
        progress_match = re.fullmatch(PROGRESS, path)
        counterparty_match = re.fullmatch(COUNTERPARTIES, path)
        agreement_match = re.fullmatch(AGREEMENTS, path)
        allowance_match = re.fullmatch(ALLOWANCES, path)
        purchase_order_match = re.fullmatch(PURCHASE_ORDERS, path)
        stock_site_match = re.fullmatch(STOCK_SITES, path)
        delivery_match = re.fullmatch(DELIVERIES, path)
        stock_match = re.fullmatch(STOCK, path)
        attendance_match = re.fullmatch(ATTENDANCE, path)
        certification_match = re.fullmatch(CERTIFICATIONS, path)
        claims_match = re.fullmatch(CLAIMS, path)
        advances_match = re.fullmatch(ADVANCES, path)
        settlements_match = re.fullmatch(SETTLEMENTS, path)
        payables_match = re.fullmatch(PAYABLES, path)
        budget_match = re.fullmatch(BUDGET, path)
        cashflow_match = re.fullmatch(CASHFLOW, path)
        reports_match = re.fullmatch(REPORTS, path)
        portfolio_match = re.fullmatch(PORTFOLIO, path)
        portfolio_alert_match = re.fullmatch(PORTFOLIO_ALERTS, path)
        file_match = re.fullmatch(DOSSIER_FILES,path)
        if query and path != "/api/projects" and not re.fullmatch(ROOT + r"(?:/[^/]+)?", path) and not re.fullmatch(TASKS,path) and not dossier_match and not boq_match and not diary_match and not quantity_match and not progress_match and not counterparty_match and not agreement_match and not allowance_match and not purchase_order_match and not stock_site_match and not delivery_match and not stock_match and not attendance_match and not certification_match and not claims_match and not advances_match and not settlements_match and not payables_match and not budget_match and not cashflow_match and not reports_match and not portfolio_match and not portfolio_alert_match:
            raise MaterialError(400,"Unexpected query")
        dossier_record = None
        if dossier_match and method == "POST" and dossier_match[3] is None:
            if query:
                raise MaterialError(400,"Unexpected query")
            dossier_record = body(env, maximum=MAX_DOSSIER_BODY)
        # Pre-read every new feature POST body before identity(), matching the
        # Slice A task/material/dossier ordering: a logout, rotation or expiry
        # during the network read must be observed by identity() as 401.
        boq_record = None
        if boq_match and method == "POST" and boq_match[3] in (None, "preview"):
            if query:
                raise MaterialError(400, "Unexpected query")
            boq_record = body(env, maximum=boq.MAX_BODY)
        schedule_record = None
        if schedule_match and method == "POST" and schedule_match[3] is None:
            schedule_record = body(env, maximum=schedule.MAX_BODY)
        diary_record = None
        if diary_match and method == "POST" and diary_match[3] is None:
            if query:
                raise MaterialError(400, "Unexpected query")
            diary_record = body(env, maximum=diary.MAX_BODY)
        quantity_record = None
        if quantity_match and method == "POST" and quantity_match[3] is None:
            if query:
                raise MaterialError(400, "Unexpected query")
            quantity_record = body(env, maximum=quantities.MAX_BODY)
        counterparty_record = None
        if counterparty_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            counterparty_record = body(env, maximum=counterparties.MAX_BODY)
        agreement_record = None
        if agreement_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            agreement_record = body(env, maximum=counterparties.MAX_BODY)
        allowance_record = None
        if allowance_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            allowance_record = body(env, maximum=supply.MAX_BODY)
        purchase_order_record = None
        if purchase_order_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            purchase_order_record = body(env, maximum=supply.MAX_BODY)
        stock_site_record = None
        if stock_site_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            stock_site_record = body(env, maximum=stock.MAX_BODY)
        delivery_record = None
        if delivery_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            delivery_record = body(env, maximum=stock.MAX_BODY)
        stock_record = None
        if stock_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            stock_record = body(env, maximum=stock.MAX_BODY)
        attendance_record = None
        if attendance_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            attendance_record = body(env, maximum=attendance.MAX_BODY)
        certification_record = None
        if certification_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            certification_record = body(env, maximum=certification.MAX_BODY)
        claims_record = None
        if claims_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            claims_record = body(env, maximum=claims.MAX_BODY)
        advances_record = None
        if advances_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            advances_record = body(env, maximum=claims.MAX_BODY)
        settlements_record = None
        if settlements_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            settlements_record = body(env, maximum=claims.MAX_BODY)
        payables_record = None
        if payables_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            payables_record = body(env, maximum=payables.MAX_BODY)
        budget_record = None
        if budget_match and method == "POST":
            if query:
                raise MaterialError(400, "Unexpected query")
            budget_record = body(env, maximum=budget.MAX_BODY)
        # Read task/material bodies before resolving identity: a logout,
        # rotation or expiry during the network read must deny with 401
        # before any authority check or write (same as dossier POST above).
        task_record = None
        task_pre = re.fullmatch(TASKS, path)
        if task_pre and method == "POST" and task_pre[3] is None and not query:
            task_record = body(env, maximum=32768)
        material_record = None
        material_pre = re.fullmatch(ROOT, path)
        if material_pre and method == "POST":
            if query:
                raise MaterialError(400,"Unexpected query")
            material_record = body(env)
        with self.connection() as db:
            if path == "/api/session" and method == "POST":
                return self.login(db,env)
            if path == "/api/session" and method == "DELETE":
                if env.get("HTTP_X_CRM_ACCOUNT") is not None:
                    # A stale tab must not sign out its replacement: validate
                    # the supplied binding before touching the session.
                    # Revoke only the submitted token and leave the browser
                    # cookie alone: an in-flight logout sent with the old
                    # cookie must not clear a replacement cookie set after
                    # the request was dispatched. The initiating tab resets
                    # its own visible state locally. Headerless clients keep
                    # the legacy clear for back-compat.
                    self.require_account(env, self.identity(db, env))
                    db.execute("DELETE FROM sandbox_sessions WHERE token_hash=%s",(self.token_hash(env),))
                    return 200,{"ok":True},[]
                db.execute("DELETE FROM sandbox_sessions WHERE token_hash=%s",(self.token_hash(env),))
                return 200,{"ok":True},self.set_cookie()
            identity = self.identity(db,env)
            if path == "/api/session" and method == "GET":
                result = identity
            elif path == "/api/projects" and method == "GET":
                self.require_account(env, identity)
                # Discover at most 50 per page; never silently truncate accessible projects.
                try:
                    parts = parse_qs(query,keep_blank_values=True,max_num_fields=2)
                except ValueError as error:
                    raise MaterialError(400,"Invalid project page") from error
                if set(parts) not in (set(),{"after"}) or any(len(v)!=1 for v in parts.values()):
                    raise MaterialError(400,"Invalid project page")
                anchor = parts.get("after",[None])[0]
                args = (identity["id"],)
                where = ""
                if anchor is not None:
                    raw = self.cursor(f"projects/{identity['id']}/50/",token=anchor,size=32)
                    args += (UUID(bytes=raw[:16]), UUID(bytes=raw[16:]))
                    where = " AND (p.workspace_id,p.id)>(%s,%s)"
                rows = db.execute("""SELECT p.workspace_id,p.id,p.name,m.role FROM project_members m
                    JOIN projects p ON (p.workspace_id,p.id)=(m.workspace_id,m.project_id)
                    WHERE m.account_id=%s""" + where + " ORDER BY p.workspace_id,p.id LIMIT 51",args).fetchall()
                next_key = rows[49]["workspace_id"].bytes + rows[49]["id"].bytes if len(rows)>50 else None
                result = {"items":rows[:50],"after":self.cursor(f"projects/{identity['id']}/50/",anchor=next_key)}
            elif boq_match:
                self.require_account(env, identity)
                return self.boq_api(db, identity, method, boq_match, query, boq_record,
                                    session_hash=self.token_hash(env))
            elif schedule_match:
                self.require_account(env, identity)
                return self.schedule_api(db, identity, method, schedule_match, schedule_record,
                                         session_hash=self.token_hash(env))
            elif diary_match:
                self.require_account(env, identity)
                return self.diary_api(db, identity, method, diary_match, query, diary_record,
                                      session_hash=self.token_hash(env))
            elif quantity_match:
                self.require_account(env, identity)
                return self.quantity_api(db, identity, method, quantity_match, query,
                                         quantity_record, session_hash=self.token_hash(env))
            elif progress_match:
                self.require_account(env, identity)
                return self.progress_api(db, identity, method, progress_match, query,
                                         session_hash=self.token_hash(env))
            elif counterparty_match:
                self.require_account(env, identity)
                return self.counterparty_api(db, identity, method, counterparty_match, query,
                                             counterparty_record, "counterparties",
                                             session_hash=self.token_hash(env))
            elif agreement_match:
                self.require_account(env, identity)
                return self.counterparty_api(db, identity, method, agreement_match, query,
                                             agreement_record, "agreements",
                                             session_hash=self.token_hash(env))
            elif allowance_match:
                self.require_account(env, identity)
                return self.supply_api(db, identity, method, allowance_match, query,
                                       allowance_record, "allowances",
                                       session_hash=self.token_hash(env))
            elif purchase_order_match:
                self.require_account(env, identity)
                return self.supply_api(db, identity, method, purchase_order_match, query,
                                       purchase_order_record, "orders",
                                       session_hash=self.token_hash(env))
            elif stock_site_match:
                self.require_account(env, identity)
                return self.stock_api(db, identity, method, stock_site_match, query,
                                      stock_site_record, "sites",
                                      session_hash=self.token_hash(env))
            elif delivery_match:
                self.require_account(env, identity)
                return self.stock_api(db, identity, method, delivery_match, query,
                                      delivery_record, "deliveries",
                                      session_hash=self.token_hash(env))
            elif stock_match:
                self.require_account(env, identity)
                return self.stock_api(db, identity, method, stock_match, query,
                                      stock_record, "stock",
                                      session_hash=self.token_hash(env))
            elif attendance_match:
                self.require_account(env, identity)
                return self.attendance_api(db, identity, method, attendance_match, query,
                                           attendance_record,
                                           session_hash=self.token_hash(env))
            elif certification_match:
                self.require_account(env, identity)
                return self.certification_api(db, identity, method, certification_match, query,
                                              certification_record,
                                              session_hash=self.token_hash(env))
            elif claims_match:
                self.require_account(env, identity)
                return self.claims_api(db, identity, method, claims_match, query, claims_record,
                                       session_hash=self.token_hash(env))
            elif advances_match:
                self.require_account(env, identity)
                return self.commercial_api(db, identity, method, "advance", advances_match, query,
                                           advances_record, session_hash=self.token_hash(env))
            elif settlements_match:
                self.require_account(env, identity)
                return self.commercial_api(db, identity, method, "settlement", settlements_match,
                                           query, settlements_record,
                                           session_hash=self.token_hash(env))
            elif payables_match:
                self.require_account(env, identity)
                return self.payables_api(db, identity, method, payables_match, query,
                                         payables_record, session_hash=self.token_hash(env))
            elif budget_match:
                self.require_account(env, identity)
                return self.budget_api(db, identity, method, budget_match, query,
                                       budget_record, session_hash=self.token_hash(env))
            elif cashflow_match:
                self.require_account(env, identity)
                return self.cashflow_api(db, identity, method, cashflow_match, query,
                                         session_hash=self.token_hash(env))
            elif reports_match:
                self.require_account(env, identity)
                return self.reports_api(db, identity, method, reports_match, query,
                                        session_hash=self.token_hash(env))
            elif portfolio_match or portfolio_alert_match:
                self.require_account(env, identity)
                return self.portfolio_api(db, identity, method,
                                          portfolio_match or portfolio_alert_match,
                                          query, session_hash=self.token_hash(env))
            elif dossier_match or file_match:
                self.require_account(env, identity)
                if file_match:
                    return self.dossier_file_api(db, identity, method, file_match,
                                                 session_hash=self.token_hash(env))
                return self.dossier_api(db, identity, method, dossier_match, query, dossier_record,
                                        session_hash=self.token_hash(env))
            elif match := re.fullmatch(TASKS,path):
                scope = Scope(uuid(match[1]),uuid(match[2]),identity["id"])
                item = match[3]
                self.require_account(env, identity)
                if method == "POST" and item is None and not query:
                    if task_record is None:
                        raise MaterialError(400,"Invalid task payload")
                    # Pre-read body is used so a session invalidation during
                    # the network read is observed by identity() above as 401.
                    # The in-txn session row lock below covers an invalidation
                    # committing while this write waits for project/record locks.
                    return 200,tasks.change(db,scope,task_record, session_hash=self.token_hash(env)),[]
                if method != "GET":
                    raise MaterialError(405,"Unsupported")
                binding = f"tasks/{scope.workspace}/{scope.project}/{scope.actor}/{item}/"
                history = item not in (None,"members")
                session_hash = self.token_hash(env)
                mine = False
                anchor = None
                if item is None and query:
                    try:
                        fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                    except ValueError as error:
                        raise MaterialError(400, "Invalid page") from error
                    if (set(fields) - {"view", "after"} or len(fields.get("after", [])) > 1
                            or ("view" in fields and fields["view"] != ["mine"])):
                        raise MaterialError(400, "Invalid page")
                    mine = "view" in fields
                    if mine:
                        # Preserve the all-project cursor contract; never reuse it for personal pages.
                        binding += f"mine/{session_hash.hex()}/"
                    if "after" in fields:
                        anchor = UUID(bytes=self.cursor(binding, token=fields["after"][0]))
                elif query:
                    if not re.fullmatch(r"after=[A-Za-z0-9_-]+",query):
                        raise MaterialError(400,"Invalid page")
                    raw = self.cursor(binding,token=query[6:],size=4 if history else 16)
                    anchor = int.from_bytes(raw,"big") if history else UUID(bytes=raw)
                try:
                    result, after = tasks.read(db,scope,item,anchor,session_hash=session_hash,mine=mine)
                    if mine:
                        result.update(view="mine", account_id=scope.actor)
                except psycopg.errors.SerializationFailure as error:
                    # A task read raced a committed revocation/demotion: fail
                    # closed as 404 so the browser clears private task state
                    # instead of keeping it on a retryable 503.
                    raise MaterialError(404,"Project not found") from error
                result["after"] = self.cursor(binding,anchor=(after.to_bytes(4,"big") if history else after.bytes)) if after else None
            elif match := re.fullmatch(ROOT,path):
                scope = Scope(uuid(match[1]),uuid(match[2]),identity["id"])
                self.require_account(env, identity)
                if method == "POST":
                    if query:
                        raise MaterialError(400,"Unexpected query")
                    if material_record is None:
                        raise MaterialError(400,"Invalid purchase payload")
                    # Pre-read body is used so a session invalidation during
                    # the network read is observed by identity() above as 401.
                    # The in-txn session row lock below covers an invalidation
                    # committing while this write waits for project/record locks.
                    return self.execute(db,scope,material_record, session_hash=self.token_hash(env))
                if method != "GET":
                    raise MaterialError(405,"Unsupported")
                try:
                    fields = parse_qs(query,keep_blank_values=True,max_num_fields=3)
                    if set(fields)-{"limit","after","view"} or any(len(v)!=1 for v in fields.values()):
                        raise ValueError
                    view = fields.get("view", ["all"])[0]
                    if view not in ("all", "mine"):
                        raise ValueError
                    size = fields.get("limit",["50"])[0]
                    if not re.fullmatch(r"[0-9]{1,3}",size) or not 1<=int(size)<=100:
                        raise ValueError
                    limit = int(size)
                except ValueError as error:
                    raise MaterialError(400,"Invalid page") from error
                token = fields.get("after",[None])[0]
                binding = f"materials/{scope.workspace}/{scope.project}/{scope.actor}/{limit}/"
                if view == "mine":
                    binding += "mine/"
                anchor = UUID(bytes=self.cursor(binding,token=token)) if token is not None else None
                result = list_requests(db,scope,limit=limit,after=anchor, actionable=view=="mine", session_hash=self.token_hash(env))
                after = result["after"]
                result["after"] = self.cursor(binding,anchor=after.bytes if after else None)
            elif match := re.fullmatch(ROOT+r"/([^/]+)",path):
                if method != "GET":
                    raise MaterialError(405,"Unsupported")
                scope = Scope(uuid(match[1]),uuid(match[2]),identity["id"])
                self.require_account(env, identity)
                request = uuid(match[3])
                binding = f"history/{scope.workspace}/{scope.project}/{scope.actor}/{request}/"
                before = None
                if query:
                    if not re.fullmatch(r"before=[A-Za-z0-9_-]+", query):
                        raise MaterialError(400, "Invalid history page")
                    before = int.from_bytes(self.cursor(binding, token=query[7:], size=8), "big")
                result = detail(db, scope, request, before=before, session_hash=self.token_hash(env))
                result["history_after"] = None
                if result["history_truncated"]:
                    version = result["history"][-1]["version"]
                    result["history_after"] = self.cursor(binding, anchor=version.to_bytes(8, "big"))
            else:
                raise MaterialError(404,"Unknown page")
        return 200, result, []

    def boq_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        route = match[3]
        if record is not None:
            preview = route == "preview"
            if not preview:
                record["key"] = uuid(record.get("key"))
            result = boq.change(db, scope, record, preview=preview, session_hash=session_hash)
            return (200 if preview else 201), result, []
        if method != "GET" or route == "preview":
            raise MaterialError(405, "Unsupported")
        if route and route.startswith("imports/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, boq.import_status(db, scope, uuid(route.split("/")[1]),
                                          session_hash=session_hash), []
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            size = fields.get("limit", ["50"])[0]
            if (set(fields) - {"limit", "after"} or any(len(v) != 1 for v in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid BoQ page") from error
        limit = int(size)
        binding = f"boq/{scope.workspace}/{scope.project}/{scope.actor}/{route}/{limit}/"
        anchor = None
        if "after" in fields:
            anchor = int.from_bytes(self.cursor(binding, token=fields["after"][0], size=4), "big")
        if route:
            if int(route) > boq.MAX_VERSION:
                raise MaterialError(400, "Invalid baseline version")
            result = boq.detail(db, scope, int(route), limit, anchor, session_hash=session_hash)
        else:
            result = boq.history(db, scope, limit, anchor, session_hash=session_hash)
            result.update(account_id=identity["id"], account_name=identity["display_name"])
        after = result["after"]
        result["after"] = self.cursor(binding, anchor=after.to_bytes(4, "big") if after else None)
        return 200, result, []

    def schedule_api(self, db, identity, method, match, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            return 201, schedule.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            return 200, schedule.command_status(db, scope, uuid(route.split("/")[1]),
                                                session_hash=session_hash), []
        result = schedule.read(db, scope, int(route) if route else None, session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def diary_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            receipt = diary.change(db, scope, record, session_hash=session_hash)
            return (201 if record.get("action") == "save" else 200), receipt, []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, diary.command_status(db, scope, uuid(route.split("/")[1]),
                                             session_hash=session_hash), []
        if route:
            if session_hash is None:
                raise MaterialError(401, "Session required")
            day = route.removesuffix("/history")
            more = day != route
            revision = None
            if query or more:
                try:
                    fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                except ValueError as error:
                    raise MaterialError(400, "Invalid diary revision page") from error
                expected = {"revision", "after"} if more else {"revision"}
                size = fields.get("revision", [""])[0]
                if (set(fields) != expected or any(len(v) != 1 for v in fields.values())
                        or not re.fullmatch(r"[1-9][0-9]{0,9}", size)):
                    raise MaterialError(400, "Invalid diary revision page")
                revision = int(size)

            # The session is signed context only, never bytes in the cursor.
            def history_binding(selected):
                return (f"diary-history/v1/{scope.workspace}/{scope.project}/{scope.actor}/"
                        f"{session_hash.hex()}/{day}/{selected}/version-desc/{diary.HISTORY_SIZE}/")

            if more:
                raw = self.cursor(history_binding(revision), token=fields["after"][0],
                                  size=DIARY_HISTORY.size)
                upper, before, marker = DIARY_HISTORY.unpack(raw)
                role = next((k for k, v in DIARY_ROLES.items() if v == marker), None)
                result = diary.read_history(db, scope, day, revision, upper, before, role,
                                            session_hash=session_hash)
            else:
                result = diary.read(db, scope, day, revision, session_hash=session_hash)
            result["history_after"] = None
            if result["history_truncated"]:
                anchor = DIARY_HISTORY.pack(result["history_upper_version"],
                                            result["history"][-1]["version"], DIARY_ROLES[result["role"]])
                result["history_after"] = self.cursor(history_binding(result["selected_revision"]),
                                                      anchor=anchor)
        else:
            try:
                fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
                size = fields.get("limit", ["50"])[0]
                if (set(fields) - {"limit", "after"} or any(len(v) != 1 for v in fields.values())
                        or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100):
                    raise ValueError
            except ValueError as error:
                raise MaterialError(400, "Invalid diary page") from error
            limit = int(size)
            binding = f"diary/{scope.workspace}/{scope.project}/{scope.actor}/{limit}/"
            after = None
            if "after" in fields:
                ordinal = int.from_bytes(self.cursor(binding, token=fields["after"][0], size=4), "big")
                try:
                    after = date.fromordinal(ordinal)
                except ValueError as error:
                    raise MaterialError(400, "Invalid diary page") from error
            result = diary.read(db, scope, limit=limit, after=after, session_hash=session_hash)
            result["after"] = (self.cursor(binding, anchor=result["after"].toordinal().to_bytes(4, "big"))
                               if result["after"] else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def quantity_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            return 201, quantities.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, quantities.command_status(db, scope, uuid(route.split("/")[1]),
                                                  session_hash=session_hash), []
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=5)
            size = fields.get("limit", ["50"])[0]
            selectors = [key for key in ("diary_date", "version", "measurement_id") if key in fields]
            if (set(fields) - {"limit", "after", "diary_date", "version", "measurement_id",
                               "revision", "as_of"}
                    or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100
                    or len(selectors) != 1
                    or ("revision" in fields and "diary_date" not in fields)
                    or ("as_of" in fields and "version" not in fields)
                    or ("as_of" in fields and not re.fullmatch(
                        r"[0-9T:.+Z-]{20,40}", fields["as_of"][0]))
                    or ("diary_date" in fields and not re.fullmatch(
                        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["diary_date"][0]))
                    or ("revision" in fields and not re.fullmatch(
                        r"[1-9][0-9]{0,9}", fields["revision"][0]))
                    or ("version" in fields and not re.fullmatch(
                        r"[1-9][0-9]{0,9}", fields["version"][0]))):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid quantity page") from error
        limit = int(size)
        selector = selectors[0]
        binding = f"quantities/{scope.workspace}/{scope.project}/{scope.actor}/{selector}/"
        if selector == "diary_date":
            binding += f"{fields['diary_date'][0]}/{fields.get('revision', [''])[0]}/{limit}/"
            anchor = None
            if "after" in fields:
                raw = self.cursor(binding, token=fields["after"][0], size=20)
                anchor = (UUID(bytes=raw[:16]), int.from_bytes(raw[16:], "big"))
            result = quantities.read(db, scope, diary_date=fields["diary_date"][0],
                                     revision=int(fields["revision"][0]) if "revision" in fields else None,
                                     limit=limit, after=anchor, session_hash=session_hash)
            after = result["after"]
            result["after"] = (self.cursor(binding, anchor=after[0].bytes + after[1].to_bytes(4, "big"))
                               if after else None)
        elif selector == "version":
            binding += f"{fields['version'][0]}/{limit}/"
            anchor = None
            if "after" in fields:
                anchor = int.from_bytes(self.cursor(binding, token=fields["after"][0], size=4), "big")
            result = quantities.read(db, scope, version=int(fields["version"][0]), limit=limit,
                                     after=anchor, as_of=fields.get("as_of", [None])[0],
                                     session_hash=session_hash)
            result["after"] = (self.cursor(binding, anchor=result["after"].to_bytes(4, "big"))
                               if result["after"] else None)
        else:
            measurement = uuid(fields["measurement_id"][0])
            binding += f"{measurement}/{limit}/"
            anchor = None
            if "after" in fields:
                anchor = int.from_bytes(self.cursor(binding, token=fields["after"][0], size=4), "big")
            result = quantities.read(db, scope, measurement_id=measurement, limit=limit,
                                     after=anchor, session_hash=session_hash)
            result["after"] = (self.cursor(binding, anchor=result["after"].to_bytes(4, "big"))
                               if result["after"] else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def progress_api(self, db, identity, method, match, query, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
            size = fields.get("limit", ["50"])[0]
            revision = fields.get("revision", [None])[0]
            if (set(fields) - {"limit", "after", "as_of", "revision"}
                    or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= progress.MAX_LIMIT
                    or (revision is not None and not re.fullmatch(r"[1-9][0-9]{0,9}", revision))
                    or ("as_of" in fields and not re.fullmatch(
                        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["as_of"][0]))):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid progress page") from error
        limit = int(size)
        as_of = progress.as_of_date(fields["as_of"][0]) if "as_of" in fields else progress.business_today()
        selected = int(revision) if revision is not None else None
        # The cursor binds the exact project, account, revision, cut-off and page
        # size; a cursor minted for another projection is refused.
        binding = (f"progress/{scope.workspace}/{scope.project}/{scope.actor}/"
                   f"{selected if selected is not None else 'current'}/{as_of}/{limit}/")
        anchor = None
        if "after" in fields:
            anchor = int.from_bytes(self.cursor(binding, token=fields["after"][0], size=4), "big")
        result = progress.read(db, scope, revision=selected, as_of=as_of, limit=limit,
                               after=anchor, session_hash=session_hash)
        result["after"] = (self.cursor(binding, anchor=result["after"].to_bytes(4, "big"))
                           if result["after"] else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def counterparty_api(self, db, identity, method, match, query, record, view,
                         session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            action = record.get("action")
            if view == "counterparties" and action != "counterparty":
                raise MaterialError(400, "Unknown counterparty action")
            if view == "agreements" and action not in ("agreement", "revise"):
                raise MaterialError(400, "Unknown agreement action")
            return 201, counterparties.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            size = fields.get("limit", ["50"])[0]
            if (set(fields) - {"limit", "after"} or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid counterparty page") from error
        limit = int(size)
        binding = (f"counterparties/{scope.workspace}/{scope.project}/{scope.actor}/"
                   f"{view}/{limit}/")
        anchor = None
        if "after" in fields:
            anchor = UUID(bytes=self.cursor(binding, token=fields["after"][0], size=16))
        result = counterparties.read(db, scope, view=view, limit=limit, after=anchor,
                                     session_hash=session_hash)
        after = result["after"]
        result["after"] = self.cursor(binding, anchor=after.bytes if after else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def supply_api(self, db, identity, method, match, query, record, view, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        route = match[3]
        if route and route.startswith("commands/"):
            if record is not None or method != "GET":
                raise MaterialError(400, "Unexpected supply path")
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, supply.command_status(db, scope, route.split("/")[1],
                                              session_hash=session_hash), []
        if record is not None:
            action = record.get("action")
            if view == "allowances" and action not in ("allowance", "revise_allowance", "approve_allowance"):
                raise MaterialError(400, "Unknown allowance action")
            if view == "orders" and action not in ("purchase_order", "issue", "cancel"):
                raise MaterialError(400, "Unknown purchase order action")
            return 201, supply.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            size = fields.get("limit", ["50"])[0]
            if (set(fields) - {"limit", "after"} or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid supply page") from error
        limit = int(size)
        binding = f"supply/{scope.workspace}/{scope.project}/{scope.actor}/{view}/{limit}/"
        anchor = None
        if "after" in fields:
            anchor = UUID(bytes=self.cursor(binding, token=fields["after"][0], size=16))
        result = supply.read(db, scope, view=view, limit=limit, after=anchor,
                             session_hash=session_hash)
        after = result["after"]
        result["after"] = self.cursor(binding, anchor=after.bytes if after else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def stock_api(self, db, identity, method, match, query, record, page, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        route = match[3]
        if route and route.startswith("commands/"):
            if record is not None or method != "GET":
                raise MaterialError(400, "Unexpected stock path")
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, stock.command_status(db, scope, route.split("/")[1],
                                             session_hash=session_hash), []
        if record is not None:
            action = record.get("action")
            if page == "sites" and action != "site":
                raise MaterialError(400, "Unknown stock site action")
            if page == "deliveries" and action != "receipt":
                raise MaterialError(400, "Unknown delivery action")
            if page == "stock" and action not in ("issue", "transfer", "reverse"):
                raise MaterialError(400, "Unknown stock action")
            return 201, stock.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=3)
            size = fields.get("limit", ["50"])[0]
            view = fields.get("view", ["balances" if page == "stock" else page])[0]
            allowed = {"balances", "movements"} if page == "stock" else {page}
            if (set(fields) - ({"limit", "after", "view"} if page == "stock" else {"limit", "after"})
                    or view not in allowed or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size) or not 1 <= int(size) <= 100):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid stock page") from error
        limit = int(size)
        binding = f"stock/{scope.workspace}/{scope.project}/{scope.actor}/{view}/{limit}/"
        anchor = None
        if "after" in fields:
            anchor = UUID(bytes=self.cursor(binding, token=fields["after"][0], size=16))
        result = stock.read(db, scope, view=view, limit=limit, after=anchor,
                            session_hash=session_hash)
        after = result["after"]
        result["after"] = self.cursor(binding, anchor=after.bytes if after else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def certification_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            if match[3] is not None:
                raise MaterialError(400, "Unexpected certification path")
            return 201, certification.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, certification.command_status(db, scope, route.split("/")[1],
                                                       session_hash=session_hash), []
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            if (set(fields) != {"measurement_id"} or len(fields["measurement_id"]) != 1
                    or not re.fullmatch(r"[0-9a-fA-F-]{36}", fields["measurement_id"][0])):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid certification page") from error
        result = certification.read(db, scope, measurement_id=fields["measurement_id"][0],
                                    session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def claims_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            if match[3] is not None:
                raise MaterialError(400, "Unexpected claim path")
            return 201, claims.change(db, scope, record, session_hash=session_hash,
                                      pilot=self._claims_pilot), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, claims.command_status(db, scope, route.split("/")[1],
                                              session_hash=session_hash,
                                              pilot=self._claims_pilot), []
        if route:
            if query:
                raise MaterialError(400, "Unexpected query")
            result = claims.read(db, scope, route, session_hash=session_hash,
                                 pilot=self._claims_pilot)
            result.update(account_id=identity["id"], account_name=identity["display_name"])
            return 200, result, []
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=4)
            if (set(fields) - {"party_type", "party_id", "limit", "after"}
                    or any(len(value) != 1 for value in fields.values())
                    or ("party_type" in fields) != ("party_id" in fields)):
                raise ValueError
            size = fields.get("limit", [str(claims.DEFAULT_LIST_LIMIT)])[0]
            if not re.fullmatch(r"[1-9][0-9]{0,2}", size):
                raise ValueError
            limit = int(size)
            if limit > claims.MAX_LIST_LIMIT:
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid claim page") from error
        party_type = fields.get("party_type", [None])[0]
        if party_type is not None and party_type not in claims.PARTY_TYPES:
            raise MaterialError(400, "Invalid party filter")
        party_id = uuid(fields["party_id"][0].lower()) if "party_id" in fields else None
        binding = (f"claims/v1/{scope.workspace}/{scope.project}/{scope.actor}/"
                   f"{party_type or '-'}/{party_id or '-'}/{limit}/")
        anchor = None
        if "after" in fields:
            raw = self.cursor(binding, token=fields["after"][0], size=CLAIM_CURSOR_SIZE)
            ticks = int.from_bytes(raw[:8], "big", signed=True)
            anchor = (CLAIM_CURSOR_EPOCH + ticks * CLAIM_CURSOR_MICROSECOND,
                      UUID(bytes=raw[8:]))
        result = claims.list_claims(db, scope, party_type=party_type, party_id=party_id,
                                   limit=limit, after=anchor, session_hash=session_hash,
                                   pilot=self._claims_pilot)
        next_anchor = result["after"]
        if next_anchor is not None:
            created_at, claim_id = next_anchor
            ticks = (created_at - CLAIM_CURSOR_EPOCH) // CLAIM_CURSOR_MICROSECOND
            result["after"] = self.cursor(
                binding, anchor=ticks.to_bytes(8, "big", signed=True) + claim_id.bytes)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def commercial_api(self, db, identity, method, kind, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            if record.get("action") != kind:
                raise MaterialError(400, "Unexpected commercial action")
            return 201, claims.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=1)
            if fields and (set(fields) != {"counterparty_id"}
                           or len(fields["counterparty_id"]) != 1
                           or not re.fullmatch(r"[0-9a-fA-F-]{36}",
                                               fields["counterparty_id"][0])):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid commercial page") from error
        counterparty_id = fields.get("counterparty_id", [None])[0]
        reader = claims.read_advances if kind == "advance" else claims.read_settlements
        result = reader(db, scope, counterparty_id=counterparty_id,
                        session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def payables_api(self, db, identity, method, match, query, record, session_hash=None,
                     *, pilot=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if pilot is not None:
            pilot.visible(scope)
        if record is not None:
            if match[3] is not None:
                raise MaterialError(400, "Unexpected payable path")
            return 201, payables.change(db, scope, record, session_hash=session_hash,
                                        pilot=pilot), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, payables.command_status(db, scope, route.split("/")[1],
                                                session_hash=session_hash, pilot=pilot), []
        if route:
            if query:
                raise MaterialError(400, "Unexpected query")
            result = payables.read(db, scope, route, session_hash=session_hash, pilot=pilot)
            result.update(account_id=identity["id"], account_name=identity["display_name"])
            return 200, result, []
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=2)
            if fields and (set(fields) != {"party_type", "party_id"}
                           or any(len(value) != 1 for value in fields.values())):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid payable page") from error
        result = payables.list_payables(
            db, scope, party_type=fields.get("party_type", [None])[0],
            party_id=fields.get("party_id", [None])[0], session_hash=session_hash,
            pilot=pilot)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def budget_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None:
            if match[3] is not None:
                raise MaterialError(400, "Unexpected budget path")
            return 201, budget.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        route = match[3]
        if route and route.startswith("commands/"):
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, budget.command_status(db, scope, route.split("/")[1],
                                              session_hash=session_hash), []
        if query:
            raise MaterialError(400, "Unexpected query")
        result = budget.read(db, scope, session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def cashflow_api(self, db, identity, method, match, query, session_hash=None):
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=3)
            if (set(fields) - {"from", "to", "verified_through"}
                    or "from" not in fields or "to" not in fields
                    or any(len(value) != 1 for value in fields.values())):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid cash-flow period") from error
        result = cashflow.read(db, scope, date_from=fields["from"][0],
                               date_to=fields["to"][0],
                               verified_through=fields.get("verified_through", [None])[0],
                               session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def reports_api(self, db, identity, method, match, query, session_hash=None):
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=4)
            if (set(fields) - {"from", "to", "format", "verified_through"} or "from" not in fields
                    or "to" not in fields
                    or any(len(value) != 1 for value in fields.values())
                    or fields.get("format", ["json"])[0] not in ("json", "csv")):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid report period") from error
        result = reports.read(db, scope, date_from=fields["from"][0],
                              date_to=fields["to"][0],
                              verified_through=fields.get("verified_through", [None])[0],
                              session_hash=session_hash)
        if fields.get("format", ["json"])[0] == "csv":
            return 200, reports.csv_export(result), [
                ("Content-Type", "text/csv; charset=utf-8"),
                ("Content-Disposition", "attachment; filename=report.csv")]
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def portfolio_api(self, db, identity, method, match, query, session_hash=None):
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                              max_num_fields=1)
            if set(fields) - {"as_of"} or any(len(value) != 1 for value in fields.values()):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid portfolio query") from error
        as_of = fields.get("as_of", [None])[0]
        workspace = uuid(match[1])
        if match.lastindex == 2:
            result = portfolio.alert(db, workspace, identity["id"], match[2], as_of=as_of,
                                     session_hash=session_hash)
            result.update(account_id=identity["id"], account_name=identity["display_name"])
            return 200, result, []
        result = portfolio.read(db, workspace, identity["id"], as_of=as_of,
                                session_hash=session_hash)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def attendance_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        route = match[3]
        if route and route.startswith("commands/"):
            if record is not None or method != "GET":
                raise MaterialError(400, "Unexpected attendance path")
            if query:
                raise MaterialError(400, "Unexpected query")
            return 200, attendance.command_status(db, scope, route.split("/")[1],
                                                  session_hash=session_hash), []
        if record is not None:
            action = record.get("action")
            if action not in ("record", "correct"):
                raise MaterialError(400, "Unknown attendance action")
            return 201, attendance.change(db, scope, record, session_hash=session_hash), []
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        try:
            fields = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=4)
            size = fields.get("limit", ["50"])[0]
            if (set(fields) - {"from", "to", "limit", "after"}
                    or "from" not in fields or "to" not in fields
                    or any(len(value) != 1 for value in fields.values())
                    or not re.fullmatch(r"[0-9]{1,3}", size)
                    or not 1 <= int(size) <= attendance.MAX_PAGE
                    or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["from"][0])
                    or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fields["to"][0])):
                raise ValueError
        except ValueError as error:
            raise MaterialError(400, "Invalid attendance page") from error
        limit = int(size)
        binding = (f"attendance/{scope.workspace}/{scope.project}/{scope.actor}/"
                   f"{fields['from'][0]}/{fields['to'][0]}/{limit}/")
        anchor = None
        if "after" in fields:
            anchor = UUID(bytes=self.cursor(binding, token=fields["after"][0], size=16))
        result = attendance.read(db, scope, start=fields["from"][0], end=fields["to"][0],
                                 limit=limit, after=anchor, session_hash=session_hash)
        after = result["after"]
        result["after"] = self.cursor(binding, anchor=after.bytes if after else None)
        result.update(account_id=identity["id"], account_name=identity["display_name"])
        return 200, result, []

    def dossier_api(self, db, identity, method, match, query, record, session_hash=None):
        scope = Scope(uuid(match[1]),uuid(match[2]),identity["id"])
        if record is not None:
            receipt = dossiers.change(db, scope, record, object_store=self.object_store, session_hash=session_hash)
            return (201 if record["action"] == "submit" else 200), receipt, []
        if method != "GET":
            raise MaterialError(405,"Unsupported")
        binding = f"dossiers/{scope.workspace}/{scope.project}/{scope.actor}/"
        if match[3] is not None:
            dossier = uuid(match[3])
            binding += f"{dossier}/history/"
            before = None
            if query:
                if not re.fullmatch(r"after=[A-Za-z0-9_-]+",query):
                    raise MaterialError(400,"Invalid dossier history page")
                before = int.from_bytes(self.cursor(binding,token=query[6:],size=4),"big")
            result = dossiers.detail(db, scope, dossier, before=before)
            after = result["after"]
            result["after"] = self.cursor(binding,anchor=after.to_bytes(4,"big") if after else None)
        else:
            try:
                fields = parse_qs(query,keep_blank_values=True,max_num_fields=3)
                if set(fields) - {"after","limit","view"} or any(len(value) != 1 for value in fields.values()):
                    raise ValueError
                view = fields.get("view",["all"])[0]
                size = fields.get("limit",["50"])[0]
                if view not in ("all","mine") or not re.fullmatch(r"[0-9]{1,3}",size) or not 1 <= int(size) <= 100:
                    raise ValueError
            except ValueError as error:
                raise MaterialError(400,"Invalid dossier page") from error
            limit = int(size)
            binding += f"{view}/{limit}/"
            token = fields.get("after",[None])[0]
            anchor = UUID(bytes=self.cursor(binding,token=token)) if token is not None else None
            result = dossiers.list_dossiers(db,scope,limit=limit,after=anchor,actionable=view=="mine")
            after = result["after"]
            result["after"] = self.cursor(binding,anchor=after.bytes if after else None)
            result["account_id"] = identity["id"]
            result["account_name"] = identity["display_name"]
        return 200,result,[]

    def dossier_file_api(self, db, identity, method, match, session_hash=None):
        if method != "GET":
            raise MaterialError(405, "Unsupported")
        if not re.fullmatch(r"[1-9][0-9]{0,9}", match[4]):
            raise MaterialError(400, "Invalid revision")
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        file_id = uuid(match[5]) if match[5] is not None else None
        result = dossiers.revision_files(db, scope, uuid(match[3]), int(match[4]), file_id,
                                         object_store=self.object_store, session_hash=session_hash)
        if file_id is None:
            return 200, result, []
        metadata, content = result
        return 200, content, [("Content-Type", metadata["media_type"]),
                              ("Content-Disposition", project_files.attachment_header(metadata)),
                              ("Cross-Origin-Resource-Policy", "same-origin")]

    def execute(self, db, scope, record, session_hash=None):
        action = record.get("action")
        submit = {"title","justification","estimate"}
        target = {"request","version"}
        if action == "submit":
            required = submit
        elif action == "resubmit":
            required = submit | target
        elif action in ("approve","return"):
            required = target | {"reason"}
        else:
            raise MaterialError(400,"Unknown action")
        if set(record) != required | {"action","key"}:
            raise MaterialError(400,"Unexpected fields")
        record["key"] = uuid(record["key"])
        if "request" in record:
            record["request"] = uuid(record["request"])
        result = command(db,scope, session_hash=session_hash, **record)
        return (201 if action=="submit" else 200),result,[]


class SyntheticClaimsApp(App):
    """One-project HTTP harness, constructed explicitly by synthetic fixtures.

    It is API-only and not wired into the launcher. Other routes stay closed,
    so legacy Payables/Budget receipt paths cannot read a Claims pilot receipt.
    A test fixture may seed before this harness starts; do not serve a legacy
    listener against the same pilot schema outside controlled regression tests.
    """

    def __init__(self, dsn, schema, origin, cursor_key, *, pilot):
        from .claims_pilot import ClaimsPilot

        match = re.fullmatch(r"crm_test_([0-9a-f]{32})", schema)
        parts = psycopg.conninfo.conninfo_to_dict(dsn)
        if (type(pilot) is not ClaimsPilot or not match or parts.get("host") != "127.0.0.1"
                or set(parts) - {"host", "port", "dbname", "user", "password"}
                or not re.fullmatch(r"[0-9]+", parts.get("port", ""))
                or parts.get("user") != f"crm_test_runtime_{match[1]}"):
            raise ValueError("Use the explicit isolated loopback Claims fixture")
        super().__init__(dsn, schema, origin, cursor_key)
        self._claims_pilot = pilot

    def api(self, env, method, path):
        if path != "/api/session" and not re.fullmatch(CLAIMS, path):
            raise MaterialError(404, "Outside the synthetic Claims pilot")
        return super().api(env, method, path)

def detail(db, scope, request, before=None, session_hash=None):
    # One snapshot, at most 20 immutable events plus continuation indication.
    with db.transaction():
        if session_hash is not None:
            db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            db.execute("SET LOCAL lock_timeout = '2s'")
            db.execute("SET LOCAL statement_timeout = '5s'")
            _session(db, scope, session_hash)
            _membership(db, scope)
            # FOR SHARE serializes logout/rotation but not wall-clock expiry
            # during the membership wait above. Recheck with a fresh
            # clock_timestamp() while retaining the session share lock,
            # before any row return.
            _session(db, scope, session_hash)
        else:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        match = db.execute("""SELECT r.id,r.author_id,r.state,r.version,r.revision,v.title,v.justification,v.estimate_vnd,
            m.role
            FROM material_requests r JOIN project_members m
                ON (m.workspace_id,m.project_id)=(r.workspace_id,r.project_id)
            JOIN material_revisions v ON (v.workspace_id,v.project_id,v.request_id,v.revision)
                =(r.workspace_id,r.project_id,r.id,r.revision)
            WHERE r.workspace_id=%s AND r.project_id=%s AND r.id=%s AND m.account_id=%s
            AND (m.role='manager' OR r.author_id=m.account_id)""",
                           (scope.workspace,scope.project,request,scope.actor)).fetchone()
        if match is None:
            raise MaterialError(404,"Unknown request")
        own = match.pop("author_id")==scope.actor
        role = match.pop("role")
        match["actions"] = (["resubmit"] if own and match["state"]=="returned" else
                            ["approve","return"] if not own and role=="manager" and match["state"]=="submitted" else [])
        rows = db.execute("""SELECT e.version,e.revision,e.state,e.reason,e.occurred_at,e.policy_version,
            COALESCE(c.display_name,'Tài khoản cũ') AS actor,
            v.title,v.justification,v.estimate_vnd FROM material_events e JOIN material_revisions v
            ON (v.workspace_id,v.project_id,v.request_id,v.revision)
              =(e.workspace_id,e.project_id,e.request_id,e.revision)
            LEFT JOIN sandbox_credentials c ON c.account_id=e.actor_id
            WHERE e.workspace_id=%s AND e.project_id=%s AND e.request_id=%s
            AND e.version < %s
            ORDER BY e.version DESC LIMIT 21""",(scope.workspace,scope.project,request,
                                               before if before is not None else 2**63-1)).fetchall()
        match["history"] = rows[:20]
        match["history_truncated"] = len(rows)>20
        return match
