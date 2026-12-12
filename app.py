"""Popp PWA Backend - Flask REST API with strict Role-Based Access Control (RBAC)."""

from __future__ import annotations

import json
import logging
import os
from functools import wraps
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlparse

from dotenv import load_dotenv
from flask import Flask, Response, g, jsonify, make_response, request, send_from_directory, session
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import check_password_hash, generate_password_hash

from database import DBConnection, DatabaseManager, utc_now_iso
from mailer import MailerService, build_booking_whatsapp_links, dispatch_whatsapp_webhook

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("popp.app")

PUBLIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public")
STATIC_DIR = os.path.join(PUBLIC_DIR, "static")

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "popp-dev-secret-change-in-production")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
if os.getenv("VERCEL"):
    app.config["SESSION_COOKIE_SECURE"] = True

db_manager = DatabaseManager()
db_manager.init_db()
mailer = MailerService()
token_serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="popp-api-token")

ALLOWED_CATEGORIES = {
    "Birthday",
    "Anniversary",
    "Proposal",
    "Baby Shower",
    "Housewarming",
    "Festive",
    "Corporate",
}
ALLOWED_TIERS = {"Express", "Classic", "Luxe"}
ALLOWED_STATUS_TRANSITIONS = {
    "Assigned": {"En Route", "In Progress"},
    "En Route": {"In Progress", "Completed"},
    "In Progress": {"Completed"},
}
STATUS_ALIASES = {
    "Setup In Progress": "In Progress",
    "Decorator Assigned": "Assigned",
}


def sanitize_user(user: dict[str, Any] | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {
        "id": int(user["id"]),
        "name": user["name"],
        "email": user["email"],
        "phone": user["phone"],
        "role": user["role"],
        "city": user["city"],
        "is_verified": bool(user["is_verified"]),
        "avg_rating": round(float(user["avg_rating"]), 2),
        "completed_jobs_count": int(user["completed_jobs_count"]),
        "created_at": user["created_at"],
    }


def _issue_token(user: dict[str, Any]) -> str:
    return token_serializer.dumps({"uid": int(user["id"]), "role": user["role"]})


def _resolve_current_user(db: DBConnection) -> dict[str, Any] | None:
    user_id = session.get("user_id")
    auth_header = request.headers.get("Authorization", "")
    if not user_id and auth_header.startswith("Bearer "):
        raw_token = auth_header.split(" ", 1)[1].strip()
        try:
            payload = token_serializer.loads(raw_token, max_age=60 * 60 * 24 * 7)
            user_id = payload.get("uid")
        except (BadSignature, SignatureExpired):
            return None

    if not user_id:
        return None

    return db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": int(user_id)})


def require_auth(roles: tuple[str, ...] | None = None) -> Callable:
    """Enforce authentication and optional strict role check on every protected route."""

    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with db_manager.session() as db:
                user = _resolve_current_user(db)
                if not user:
                    return jsonify({"error": "Authentication required."}), 401
                if roles and user["role"] not in roles:
                    return jsonify({"error": f"Forbidden: requires role {', '.join(roles)}."}), 403
                g.db = db
                g.current_user = user
                return fn(*args, **kwargs)

        return wrapper

    return decorator


def _fetch_addons_map(db: DBConnection) -> dict[int, dict[str, Any]]:
    rows = db.fetch_all("SELECT * FROM addons ORDER BY id ASC")
    return {int(r["id"]): r for r in rows}


def _hydrate_booking(
    booking: dict[str, Any],
    addons_map: dict[int, dict[str, Any]],
    *,
    mask_decorator_if_pending: bool = False,
    include_whatsapp: bool = True,
) -> dict[str, Any]:
    raw_addon_ids = booking.get("addon_ids") or "[]"
    try:
        addon_id_list = [int(x) for x in json.loads(raw_addon_ids)]
    except (ValueError, TypeError):
        addon_id_list = []

    selected_addons = [
        {
            "id": int(addons_map[aid]["id"]),
            "name": addons_map[aid]["name"],
            "price_inr": float(addons_map[aid]["price_inr"]),
        }
        for aid in addon_id_list
        if aid in addons_map
    ]

    pkg_price = float(booking.get("package_price_inr") or 0)
    is_dispatched = bool(booking.get("is_dispatched"))

    decorator_info = None
    if booking.get("decorator_id") and (is_dispatched or not mask_decorator_if_pending):
        decorator_info = {
            "id": int(booking["decorator_id"]),
            "name": booking.get("decorator_name"),
            "phone": booking.get("decorator_phone"),
            "email": booking.get("decorator_email"),
            "avg_rating": round(float(booking.get("decorator_avg_rating") or 5.0), 2),
            "completed_jobs_count": int(booking.get("decorator_completed_jobs_count") or 0),
        }

    hydrated = {
        "id": int(booking["id"]),
        "client_id": int(booking["client_id"]),
        "client_name": booking.get("client_name"),
        "client_email": booking.get("client_email"),
        "client_phone": booking.get("client_phone"),
        "decorator_id": int(booking["decorator_id"]) if booking.get("decorator_id") else None,
        "decorator": decorator_info,
        "is_dispatched": is_dispatched,
        "package_id": int(booking["package_id"]),
        "package_title": booking.get("package_title"),
        "package_description": booking.get("package_description"),
        "category": booking.get("category"),
        "budget_tier": booking.get("budget_tier"),
        "package_price_inr": pkg_price,
        "setup_duration_mins": int(booking.get("setup_duration_mins") or 60),
        "addon_ids": addon_id_list,
        "addons": selected_addons,
        "event_date": booking["event_date"],
        "time_slot": booking["time_slot"],
        "address": booking["address"],
        "city": booking["city"],
        "contact_phone": booking.get("contact_phone") or booking.get("client_phone") or "",
        "contact_email": booking.get("contact_email") or booking.get("client_email") or "",
        "subtotal_inr": round(float(booking["subtotal_inr"]), 2),
        "tax_inr": round(float(booking["tax_inr"]), 2),
        "total_price_inr": round(float(booking["total_price_inr"]), 2),
        "decorator_payout_inr": round(float(booking["decorator_payout_inr"] or 0), 2),
        "status": booking["status"],
        "payout_status": booking["payout_status"],
        "payout_ref": booking.get("payout_ref"),
        "paid_at": booking.get("paid_at"),
        "client_rating": int(booking["client_rating"]) if booking.get("client_rating") is not None else None,
        "client_review": booking.get("client_review"),
        "created_at": booking["created_at"],
    }

    if include_whatsapp:
        hydrated["whatsapp_links"] = build_booking_whatsapp_links(
            hydrated,
            client={
                "name": hydrated["client_name"],
                "phone": hydrated["contact_phone"] or hydrated["client_phone"],
            },
            decorator=decorator_info,
        )
    return hydrated


BOOKING_JOIN_SQL = """
    SELECT
        b.*,
        c.name AS client_name,
        c.email AS client_email,
        c.phone AS client_phone,
        d.name AS decorator_name,
        d.email AS decorator_email,
        d.phone AS decorator_phone,
        d.avg_rating AS decorator_avg_rating,
        d.completed_jobs_count AS decorator_completed_jobs_count,
        p.title AS package_title,
        p.description AS package_description,
        p.category AS category,
        p.budget_tier AS budget_tier,
        p.price_inr AS package_price_inr,
        p.setup_duration_mins AS setup_duration_mins
    FROM bookings b
    JOIN users c ON c.id = b.client_id
    LEFT JOIN users d ON d.id = b.decorator_id
    JOIN packages p ON p.id = b.package_id
"""


def _fetch_hydrated_booking(db: DBConnection, booking_id: int, *, mask_decorator_if_pending: bool = False) -> dict[str, Any] | None:
    row = db.fetch_one(f"{BOOKING_JOIN_SQL} WHERE b.id = :id", {"id": booking_id})
    if not row:
        return None
    addons_map = _fetch_addons_map(db)
    return _hydrate_booking(row, addons_map, mask_decorator_if_pending=mask_decorator_if_pending)


# ---------------------------------------------------------------------------
# PWA & Static Shell Routes
# ---------------------------------------------------------------------------

@app.get("/")
@app.get("/index.html")
def serve_index() -> Any:
    return send_from_directory(PUBLIC_DIR, "index.html")


@app.get("/manifest.json")
def serve_manifest() -> Response:
    resp = make_response(send_from_directory(PUBLIC_DIR, "manifest.json"))
    resp.headers["Content-Type"] = "application/manifest+json"
    return resp


@app.get("/service-worker.js")
def serve_service_worker() -> Response:
    resp = make_response(send_from_directory(PUBLIC_DIR, "service-worker.js"))
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/offline.html")
def serve_offline() -> Any:
    return send_from_directory(PUBLIC_DIR, "offline.html")


@app.get("/favicon.ico")
def serve_favicon() -> Any:
    return send_from_directory(PUBLIC_DIR, "favicon.ico")


@app.get("/api/health")
def health_check() -> Any:
    return jsonify({"status": "ok", "service": "popp-pwa", "database_backend": db_manager.backend})


# ---------------------------------------------------------------------------
# Authentication Routes
# ---------------------------------------------------------------------------

@app.get("/api/auth/me")
def auth_me() -> Any:
    with db_manager.session() as db:
        user = _resolve_current_user(db)
        if not user:
            return jsonify({"user": None})
        return jsonify({"user": sanitize_user(user)})


@app.post("/api/auth/login")
def auth_login() -> Any:
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    if not email or not password:
        return jsonify({"error": "Email and password are required."}), 400

    with db_manager.session() as db:
        user = db.fetch_one("SELECT * FROM users WHERE LOWER(email) = :email", {"email": email})
        if not user or not check_password_hash(user["password_hash"], password):
            return jsonify({"error": "Invalid email or password."}), 401

        session["user_id"] = int(user["id"])
        session["role"] = user["role"]
        return jsonify({"user": sanitize_user(user), "token": _issue_token(user)})


@app.post("/api/auth/demo-login")
def auth_demo_login() -> Any:
    data = request.get_json(silent=True) or {}
    role = (data.get("role") or "").strip().lower()
    requested_email = (data.get("email") or "").strip().lower()

    demo_map = {
        "client": "client@popp.in",
        "decorator": "decorator@popp.in",
        "admin": "admin@popp.in",
    }
    target_email = requested_email or demo_map.get(role)
    if not target_email:
        return jsonify({"error": "Specify role ('client', 'decorator', or 'admin')."}), 400

    with db_manager.session() as db:
        user = db.fetch_one("SELECT * FROM users WHERE LOWER(email) = :email", {"email": target_email})
        if not user:
            return jsonify({"error": "Demo account not found."}), 404

        session["user_id"] = int(user["id"])
        session["role"] = user["role"]
        return jsonify({"user": sanitize_user(user), "token": _issue_token(user)})


@app.post("/api/auth/register")
def auth_register() -> Any:
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    phone = (data.get("phone") or "").strip()
    password = data.get("password") or ""
    role = (data.get("role") or "client").strip().lower()
    city = (data.get("city") or "Mumbai").strip()

    if role not in ("client", "decorator"):
        return jsonify({"error": "Registration role must be 'client' or 'decorator'."}), 400
    if not name or not email or not phone or len(password) < 6:
        return jsonify({"error": "Name, email, phone, and password (min 6 chars) are required."}), 400

    with db_manager.session() as db:
        existing = db.fetch_one("SELECT id FROM users WHERE LOWER(email) = :email", {"email": email})
        if existing:
            return jsonify({"error": "An account with this email already exists."}), 409

        is_verified = 1 if role == "client" else 0
        uid = db.insert_returning_id(
            """
            INSERT INTO users (name, email, phone, password_hash, role, city, is_verified, avg_rating, completed_jobs_count, created_at)
            VALUES (:name, :email, :phone, :password_hash, :role, :city, :is_verified, 5.0, 0, :created_at)
            """,
            {
                "name": name,
                "email": email,
                "phone": phone,
                "password_hash": generate_password_hash(password),
                "role": role,
                "city": city,
                "is_verified": is_verified,
                "created_at": utc_now_iso(),
            },
        )
        user = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": uid})
        session["user_id"] = int(uid)
        session["role"] = role
        return jsonify({"user": sanitize_user(user), "token": _issue_token(user)}), 201


@app.post("/api/auth/logout")
def auth_logout() -> Any:
    session.clear()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Catalog Route (Public + Client Browse)
# ---------------------------------------------------------------------------

@app.get("/api/catalog")
def get_catalog() -> Any:
    category = (request.args.get("category") or "").strip()
    tier = (request.args.get("tier") or "").strip()
    keyword = (request.args.get("q") or "").strip().lower()

    with db_manager.session() as db:
        clauses = ["is_available = 1"]
        params: dict[str, Any] = {}
        if category and category != "All":
            clauses.append("category = :category")
            params["category"] = category
        if tier and tier != "All":
            clauses.append("budget_tier = :tier")
            params["budget_tier"] = tier
            params["tier"] = tier
        if keyword:
            clauses.append("(LOWER(title) LIKE :kw OR LOWER(description) LIKE :kw OR LOWER(category) LIKE :kw)")
            params["kw"] = f"%{keyword}%"

        where_sql = " AND ".join(clauses)
        packages = db.fetch_all(f"SELECT * FROM packages WHERE {where_sql} ORDER BY price_inr ASC", params)
        addons = db.fetch_all("SELECT * FROM addons WHERE is_available = 1 ORDER BY price_inr ASC")
        return jsonify({"packages": packages, "addons": addons})


# ---------------------------------------------------------------------------
# Client Portal Routes
# ---------------------------------------------------------------------------

@app.post("/api/client/bookings")
@require_auth(("client",))
def client_create_booking() -> Any:
    db: DBConnection = g.db
    client = g.current_user
    data = request.get_json(silent=True) or {}

    try:
        package_id = int(data.get("package_id"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid package_id is required."}), 400

    pkg = db.fetch_one("SELECT * FROM packages WHERE id = :id AND is_available = 1", {"id": package_id})
    if not pkg:
        return jsonify({"error": "Selected decoration package is unavailable."}), 404

    raw_addons = data.get("addon_ids") or []
    if not isinstance(raw_addons, list):
        return jsonify({"error": "addon_ids must be a list."}), 400

    addons_map = _fetch_addons_map(db)
    valid_addon_ids: list[int] = []
    addons_total = 0.0
    for raw_aid in raw_addons:
        try:
            aid = int(raw_aid)
        except (TypeError, ValueError):
            continue
        if aid in addons_map and bool(addons_map[aid].get("is_available", 1)) and aid not in valid_addon_ids:
            valid_addon_ids.append(aid)
            addons_total += float(addons_map[aid]["price_inr"])

    event_date = (data.get("event_date") or "").strip()
    time_slot = (data.get("time_slot") or "").strip()
    address = (data.get("address") or "").strip()
    city = (data.get("city") or client.get("city") or "Mumbai").strip()
    contact_phone = (data.get("contact_phone") or client.get("phone") or "").strip()
    contact_email = (data.get("contact_email") or client.get("email") or "").strip()

    if not event_date or not time_slot or not address or not city or not contact_phone or not contact_email:
        return jsonify({"error": "Event date, time slot, address, city, phone, and email are required."}), 400

    subtotal_inr = round(float(pkg["price_inr"]) + addons_total, 2)
    tax_inr = round(subtotal_inr * 0.18, 2)
    total_price_inr = round(subtotal_inr + tax_inr, 2)

    booking_id = db.insert_returning_id(
        """
        INSERT INTO bookings (
            client_id, decorator_id, is_dispatched, package_id, addon_ids,
            event_date, time_slot, address, city, contact_phone, contact_email,
            subtotal_inr, tax_inr, total_price_inr, decorator_payout_inr,
            status, payout_status, created_at
        ) VALUES (
            :client_id, NULL, 0, :package_id, :addon_ids,
            :event_date, :time_slot, :address, :city, :contact_phone, :contact_email,
            :subtotal_inr, :tax_inr, :total_price_inr, 0,
            'Pending', 'Not Ready', :created_at
        )
        """,
        {
            "client_id": int(client["id"]),
            "package_id": package_id,
            "addon_ids": json.dumps(valid_addon_ids),
            "event_date": event_date,
            "time_slot": time_slot,
            "address": address,
            "city": city,
            "contact_phone": contact_phone,
            "contact_email": contact_email,
            "subtotal_inr": subtotal_inr,
            "tax_inr": tax_inr,
            "total_price_inr": total_price_inr,
            "created_at": utc_now_iso(),
        },
    )

    booking = _fetch_hydrated_booking(db, booking_id, mask_decorator_if_pending=True)
    email_log = mailer.send_booking_confirmation(db, booking, client)
    return jsonify({"booking": booking, "email_log": email_log}), 201


@app.get("/api/client/bookings")
@require_auth(("client",))
def client_list_bookings() -> Any:
    db: DBConnection = g.db
    client = g.current_user
    rows = db.fetch_all(
        f"{BOOKING_JOIN_SQL} WHERE b.client_id = :client_id ORDER BY b.id DESC",
        {"client_id": int(client["id"])},
    )
    addons_map = _fetch_addons_map(db)
    bookings = [_hydrate_booking(r, addons_map, mask_decorator_if_pending=True) for r in rows]
    return jsonify({"bookings": bookings})


@app.post("/api/client/bookings/<int:booking_id>/review")
@require_auth(("client",))
def client_submit_review(booking_id: int) -> Any:
    db: DBConnection = g.db
    client = g.current_user
    data = request.get_json(silent=True) or {}

    try:
        rating = int(data.get("rating"))
    except (TypeError, ValueError):
        return jsonify({"error": "Rating must be an integer between 1 and 5."}), 400
    if rating < 1 or rating > 5:
        return jsonify({"error": "Rating must be between 1 and 5."}), 400

    review_text = (data.get("review") or "").strip()
    booking = db.fetch_one(
        "SELECT * FROM bookings WHERE id = :id AND client_id = :client_id",
        {"id": booking_id, "client_id": int(client["id"])},
    )
    if not booking:
        return jsonify({"error": "Booking not found."}), 404
    if booking["status"] != "Completed":
        return jsonify({"error": "You can only rate a completed setup."}), 400
    if not booking.get("decorator_id"):
        return jsonify({"error": "No decorator assigned to this booking."}), 400

    db.execute(
        """
        UPDATE bookings
        SET client_rating = :rating, client_review = :review
        WHERE id = :id AND client_id = :client_id
        """,
        {
            "rating": rating,
            "review": review_text,
            "id": booking_id,
            "client_id": int(client["id"]),
        },
    )

    stats = db.fetch_one(
        """
        SELECT AVG(client_rating) AS avg_rating
        FROM bookings
        WHERE decorator_id = :decorator_id AND client_rating IS NOT NULL
        """,
        {"decorator_id": int(booking["decorator_id"])},
    )
    new_avg = round(float(stats["avg_rating"]), 2) if stats and stats["avg_rating"] is not None else float(rating)
    db.execute(
        "UPDATE users SET avg_rating = :avg_rating WHERE id = :decorator_id",
        {"avg_rating": new_avg, "decorator_id": int(booking["decorator_id"])},
    )

    updated = _fetch_hydrated_booking(db, booking_id, mask_decorator_if_pending=True)
    return jsonify({"booking": updated, "decorator_new_avg_rating": new_avg})


@app.get("/api/client/bookings/<int:booking_id>/invoice")
@require_auth(("client", "admin"))
def get_booking_invoice(booking_id: int) -> Any:
    db: DBConnection = g.db
    user = g.current_user
    booking = _fetch_hydrated_booking(db, booking_id, mask_decorator_if_pending=True)
    if not booking:
        return jsonify({"error": "Booking not found."}), 404
    if user["role"] == "client" and int(booking["client_id"]) != int(user["id"]):
        return jsonify({"error": "Forbidden."}), 403

    addons_rows = "".join(
        f"<tr><td>+ {a['name']}</td><td class='num'>&#8377;{a['price_inr']:,.2f}</td></tr>"
        for a in booking["addons"]
    )
    dec_block = (
        f"<p><strong>Assigned Decorator:</strong> {booking['decorator']['name']} (&#9733; {booking['decorator']['avg_rating']:.1f})</p>"
        if booking.get("decorator")
        else "<p><strong>Assigned Decorator:</strong> Pending Dispatch</p>"
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Popp Invoice #POPP-{booking['id']}</title>
<style>
  body {{ font-family: 'Segoe UI', Roboto, Arial, sans-serif; background:#12131A; color:#F8F9FC; margin:0; padding:28px 16px; }}
  .card {{ max-width:680px; margin:0 auto; background:#1B1D29; border:1px solid rgba(255,255,255,0.14); border-radius:16px; padding:28px; }}
  .head {{ display:flex; justify-content:space-between; align-items:flex-start; border-bottom:1px solid rgba(255,255,255,0.12); padding-bottom:18px; margin-bottom:20px; }}
  .brand {{ color:#FF4D6D; font-weight:800; font-size:24px; letter-spacing:1px; }}
  .badge {{ background:rgba(255,183,3,0.15); color:#FFB703; border:1px solid rgba(255,183,3,0.4); padding:5px 12px; border-radius:999px; font-size:12px; font-weight:700; }}
  table {{ width:100%; border-collapse:collapse; margin-top:16px; }}
  th, td {{ padding:10px 8px; border-bottom:1px solid rgba(255,255,255,0.08); text-align:left; font-size:14px; }}
  .num {{ text-align:right; }}
  .total td {{ color:#FFB703; font-weight:800; font-size:17px; border-top:2px solid rgba(255,255,255,0.18); border-bottom:none; }}
  .actions {{ margin-top:22px; display:flex; gap:10px; }}
  button {{ background:#FF4D6D; color:#fff; border:none; padding:10px 18px; border-radius:10px; font-weight:700; cursor:pointer; }}
  @media print {{ body {{ background:#fff; color:#111; }} .card {{ border:1px solid #ddd; background:#fff; }} .actions {{ display:none; }} }}
</style>
</head>
<body>
  <div class="card">
    <div class="head">
      <div>
        <div class="brand">POPP</div>
        <div style="color:#A7ACC4;font-size:13px;">Tax Invoice &amp; Celebration Receipt</div>
      </div>
      <div style="text-align:right;">
        <span class="badge">Invoice #POPP-{booking['id']}</span>
        <div style="color:#A7ACC4;font-size:12px;margin-top:8px;">Issued: {booking['created_at']} UTC</div>
      </div>
    </div>
    <p><strong>Client:</strong> {booking['client_name']} ({booking['contact_email']} &bull; {booking['contact_phone']})</p>
    <p><strong>Event Schedule:</strong> {booking['event_date']} &bull; {booking['time_slot']}</p>
    <p><strong>Venue:</strong> {booking['address']}, {booking['city']}</p>
    {dec_block}
    <table>
      <thead><tr><th>Item Description</th><th class="num">Amount (INR)</th></tr></thead>
      <tbody>
        <tr><td>{booking['package_title']} ({booking['category']} &bull; {booking['budget_tier']})</td><td class="num">&#8377;{booking['package_price_inr']:,.2f}</td></tr>
        {addons_rows}
        <tr><td>Subtotal</td><td class="num">&#8377;{booking['subtotal_inr']:,.2f}</td></tr>
        <tr><td>GST (18%)</td><td class="num">&#8377;{booking['tax_inr']:,.2f}</td></tr>
        <tr class="total"><td>Total Amount</td><td class="num">&#8377;{booking['total_price_inr']:,.2f}</td></tr>
      </tbody>
    </table>
    <div class="actions">
      <button onclick="window.print()">Print / Save as PDF</button>
    </div>
  </div>
</body>
</html>"""

    resp = make_response(html)
    resp.headers["Content-Type"] = "text/html; charset=utf-8"
    if request.args.get("download") == "1":
        resp.headers["Content-Disposition"] = f'attachment; filename="popp-invoice-{booking_id}.html"'
    return resp


# ---------------------------------------------------------------------------
# Event Decorator Portal Routes (STRICT ISOLATION)
# ---------------------------------------------------------------------------

@app.get("/api/decorator/tasks")
@require_auth(("decorator",))
def decorator_list_tasks() -> Any:
    """Strictly returns ONLY dispatched tasks assigned to the current authenticated decorator."""
    db: DBConnection = g.db
    decorator = g.current_user
    current_user_id = int(decorator["id"])

    rows = db.fetch_all(
        f"""
        {BOOKING_JOIN_SQL}
        WHERE b.decorator_id = :current_user_id AND b.is_dispatched = 1
        ORDER BY b.event_date ASC, b.id DESC
        """,
        {"current_user_id": current_user_id},
    )
    addons_map = _fetch_addons_map(db)
    tasks = [_hydrate_booking(r, addons_map) for r in rows]
    return jsonify({"tasks": tasks, "decorator": sanitize_user(decorator)})


@app.patch("/api/decorator/tasks/<int:booking_id>/status")
@require_auth(("decorator",))
def decorator_update_task_status(booking_id: int) -> Any:
    db: DBConnection = g.db
    decorator = g.current_user
    current_user_id = int(decorator["id"])
    data = request.get_json(silent=True) or {}

    raw_status = (data.get("status") or "").strip()
    next_status = STATUS_ALIASES.get(raw_status, raw_status)

    booking = db.fetch_one(
        """
        SELECT * FROM bookings
        WHERE id = :booking_id AND decorator_id = :current_user_id AND is_dispatched = 1
        """,
        {"booking_id": booking_id, "current_user_id": current_user_id},
    )
    if not booking:
        return jsonify({"error": "Task not found or not dispatched to you."}), 404

    current_status = booking["status"]
    allowed_next = ALLOWED_STATUS_TRANSITIONS.get(current_status, set())
    if next_status not in allowed_next:
        return jsonify({"error": f"Cannot transition task from '{current_status}' to '{next_status}'."}), 400

    if next_status == "Completed":
        new_payout_status = "Paid" if booking["payout_status"] == "Paid" else "Unpaid"
        db.execute(
            """
            UPDATE bookings
            SET status = :status, payout_status = :payout_status
            WHERE id = :booking_id AND decorator_id = :current_user_id AND is_dispatched = 1
            """,
            {
                "status": next_status,
                "payout_status": new_payout_status,
                "booking_id": booking_id,
                "current_user_id": current_user_id,
            },
        )
        db.execute(
            "UPDATE users SET completed_jobs_count = completed_jobs_count + 1 WHERE id = :id",
            {"id": current_user_id},
        )
    else:
        db.execute(
            """
            UPDATE bookings
            SET status = :status
            WHERE id = :booking_id AND decorator_id = :current_user_id AND is_dispatched = 1
            """,
            {
                "status": next_status,
                "booking_id": booking_id,
                "current_user_id": current_user_id,
            },
        )

    hydrated = _fetch_hydrated_booking(db, booking_id)
    client = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": int(hydrated["client_id"])})
    updated_decorator = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": current_user_id})
    email_log = mailer.send_status_update(db, hydrated, client, updated_decorator)

    dispatch_whatsapp_webhook(
        hydrated["contact_phone"],
        f"Popp Update #POPP-{booking_id}: Your decorator {updated_decorator['name']} is now {next_status}.",
        f"status_{next_status.lower().replace(' ', '_')}",
    )

    return jsonify({"task": hydrated, "email_log": email_log, "decorator": sanitize_user(updated_decorator)})


@app.get("/api/decorator/payouts")
@require_auth(("decorator",))
def decorator_payout_ledger() -> Any:
    db: DBConnection = g.db
    current_user_id = int(g.current_user["id"])

    rows = db.fetch_all(
        f"""
        {BOOKING_JOIN_SQL}
        WHERE b.decorator_id = :current_user_id AND b.is_dispatched = 1
        ORDER BY b.id DESC
        """,
        {"current_user_id": current_user_id},
    )
    addons_map = _fetch_addons_map(db)
    tasks = [_hydrate_booking(r, addons_map) for r in rows]

    paid_inr = round(sum(t["decorator_payout_inr"] for t in tasks if t["payout_status"] == "Paid"), 2)
    unpaid_inr = round(sum(t["decorator_payout_inr"] for t in tasks if t["payout_status"] == "Unpaid"), 2)
    projected_inr = round(sum(t["decorator_payout_inr"] for t in tasks if t["status"] != "Cancelled"), 2)

    return jsonify({
        "summary": {
            "total_earned_inr": round(paid_inr + unpaid_inr, 2),
            "paid_inr": paid_inr,
            "unpaid_inr": unpaid_inr,
            "projected_inr": projected_inr,
            "completed_jobs_count": sum(1 for t in tasks if t["status"] == "Completed"),
        },
        "ledger": [t for t in tasks if t["payout_status"] in ("Unpaid", "Paid") or t["status"] == "Completed"],
    })


# ---------------------------------------------------------------------------
# Admin Portal Routes (Central Dispatch, Top-Rated Ranking, Payouts, Logs)
# ---------------------------------------------------------------------------

@app.get("/api/admin/overview")
@require_auth(("admin",))
def admin_overview() -> Any:
    db: DBConnection = g.db
    all_bookings = db.fetch_all("SELECT status, is_dispatched, event_date, total_price_inr, decorator_payout_inr, payout_status FROM bookings")
    today_str = utc_now_iso()[:10]

    total_bookings = len(all_bookings)
    unassigned_queue = sum(1 for b in all_bookings if b["status"] == "Pending" or not bool(b["is_dispatched"]))
    active_today = sum(
        1
        for b in all_bookings
        if b["event_date"] == today_str and b["status"] in ("Assigned", "En Route", "In Progress")
    )
    gross_revenue_inr = round(
        sum(float(b["total_price_inr"]) for b in all_bookings if b["status"] != "Cancelled"),
        2,
    )
    pending_payouts_inr = round(
        sum(float(b["decorator_payout_inr"]) for b in all_bookings if b["payout_status"] == "Unpaid"),
        2,
    )
    pending_payouts_count = sum(1 for b in all_bookings if b["payout_status"] == "Unpaid")

    return jsonify({
        "kpis": {
            "total_bookings": total_bookings,
            "unassigned_bookings": unassigned_queue,
            "active_setups_today": active_today,
            "gross_revenue_inr": gross_revenue_inr,
            "pending_payouts_inr": pending_payouts_inr,
            "pending_payouts_count": pending_payouts_count,
        }
    })


@app.get("/api/admin/bookings")
@require_auth(("admin",))
def admin_list_bookings() -> Any:
    db: DBConnection = g.db
    status_filter = (request.args.get("status") or "").strip()
    if status_filter and status_filter != "All":
        rows = db.fetch_all(
            f"{BOOKING_JOIN_SQL} WHERE b.status = :status ORDER BY b.id DESC",
            {"status": status_filter},
        )
    else:
        rows = db.fetch_all(f"{BOOKING_JOIN_SQL} ORDER BY b.id DESC")

    addons_map = _fetch_addons_map(db)
    bookings = [_hydrate_booking(r, addons_map) for r in rows]
    return jsonify({"bookings": bookings})


@app.get("/api/admin/decorators")
@require_auth(("admin",))
def admin_list_decorators() -> Any:
    db: DBConnection = g.db
    city = (request.args.get("city") or "").strip()
    verified_only = request.args.get("verified_only") == "1"

    clauses = ["role = 'decorator'"]
    params: dict[str, Any] = {}
    if verified_only:
        clauses.append("is_verified = 1")
    if city:
        clauses.append("LOWER(city) = LOWER(:city)")
        params["city"] = city

    where_sql = " AND ".join(clauses)
    rows = db.fetch_all(
        f"""
        SELECT * FROM users
        WHERE {where_sql}
        ORDER BY avg_rating DESC, completed_jobs_count DESC, id ASC
        """,
        params,
    )

    # Fallback if a city has no verified decorators yet: still return all verified decorators sorted by rating
    city_fallback = False
    if city and verified_only and not rows:
        city_fallback = True
        rows = db.fetch_all(
            """
            SELECT * FROM users
            WHERE role = 'decorator' AND is_verified = 1
            ORDER BY avg_rating DESC, completed_jobs_count DESC, id ASC
            """
        )

    decorators = []
    for idx, row in enumerate(rows):
        d = sanitize_user(row)
        d["is_top_rated"] = idx == 0 and bool(d["is_verified"])
        decorators.append(d)

    return jsonify({"decorators": decorators, "city_fallback": city_fallback})


@app.post("/api/admin/bookings/<int:booking_id>/assign")
@require_auth(("admin",))
def admin_assign_decorator(booking_id: int) -> Any:
    db: DBConnection = g.db
    data = request.get_json(silent=True) or {}

    try:
        decorator_id = int(data.get("decorator_id"))
        payout_inr = float(data.get("decorator_payout_inr"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid decorator_id and decorator_payout_inr are required."}), 400

    if payout_inr <= 0:
        return jsonify({"error": "Decorator payout must be greater than 0."}), 400

    booking = db.fetch_one("SELECT * FROM bookings WHERE id = :id", {"id": booking_id})
    if not booking:
        return jsonify({"error": "Booking not found."}), 404
    if booking["status"] in ("Completed", "Cancelled"):
        return jsonify({"error": f"Cannot dispatch a {booking['status']} booking."}), 400

    decorator = db.fetch_one(
        "SELECT * FROM users WHERE id = :id AND role = 'decorator'",
        {"id": decorator_id},
    )
    if not decorator:
        return jsonify({"error": "Decorator account not found."}), 404
    if not bool(decorator["is_verified"]):
        return jsonify({"error": "Cannot dispatch to an unverified or suspended decorator."}), 400

    db.execute(
        """
        UPDATE bookings
        SET decorator_id = :decorator_id,
            decorator_payout_inr = :payout_inr,
            is_dispatched = 1,
            status = 'Assigned'
        WHERE id = :booking_id
        """,
        {
            "decorator_id": decorator_id,
            "payout_inr": round(payout_inr, 2),
            "booking_id": booking_id,
        },
    )

    hydrated = _fetch_hydrated_booking(db, booking_id)
    client = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": int(hydrated["client_id"])})

    client_email_log = mailer.send_decorator_assigned(db, hydrated, client, decorator)
    decorator_email_log = mailer.send_task_dispatched(db, hydrated, client, decorator)

    dispatch_whatsapp_webhook(
        hydrated["contact_phone"],
        f"Your Popp decorator {decorator['name']} (★{decorator['avg_rating']:.1f}) is assigned for {hydrated['event_date']} ({hydrated['time_slot']})!",
        "decorator_assigned",
    )

    return jsonify({
        "booking": hydrated,
        "email_logs": [client_email_log, decorator_email_log],
    })


@app.get("/api/admin/payouts")
@require_auth(("admin",))
def admin_list_payouts() -> Any:
    db: DBConnection = g.db
    rows = db.fetch_all(
        f"""
        {BOOKING_JOIN_SQL}
        WHERE b.status = 'Completed' AND b.is_dispatched = 1
        ORDER BY CASE WHEN b.payout_status = 'Unpaid' THEN 0 ELSE 1 END, b.id DESC
        """
    )
    addons_map = _fetch_addons_map(db)
    payouts = [_hydrate_booking(r, addons_map) for r in rows]
    return jsonify({"payouts": payouts})


@app.post("/api/admin/payouts/<int:booking_id>/pay")
@require_auth(("admin",))
def admin_pay_decorator(booking_id: int) -> Any:
    db: DBConnection = g.db
    data = request.get_json(silent=True) or {}
    payout_ref = (data.get("payout_ref") or "").strip()
    if not payout_ref:
        return jsonify({"error": "UPI / Bank Transaction Reference ID is required."}), 400

    booking = db.fetch_one("SELECT * FROM bookings WHERE id = :id", {"id": booking_id})
    if not booking:
        return jsonify({"error": "Booking not found."}), 404
    if booking["status"] != "Completed":
        return jsonify({"error": "Only completed bookings can be paid out."}), 400
    if booking["payout_status"] == "Paid":
        return jsonify({"error": "This booking payout has already been settled."}), 400
    if not booking.get("decorator_id"):
        return jsonify({"error": "No decorator assigned to this booking."}), 400

    paid_at = utc_now_iso()
    db.execute(
        """
        UPDATE bookings
        SET payout_status = 'Paid', payout_ref = :payout_ref, paid_at = :paid_at
        WHERE id = :booking_id
        """,
        {"payout_ref": payout_ref, "paid_at": paid_at, "booking_id": booking_id},
    )

    hydrated = _fetch_hydrated_booking(db, booking_id)
    decorator = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": int(hydrated["decorator_id"])})
    email_log = mailer.send_payout_receipt(db, hydrated, decorator)

    return jsonify({"payout": hydrated, "email_log": email_log})


@app.get("/api/admin/catalog")
@require_auth(("admin",))
def admin_get_catalog() -> Any:
    db: DBConnection = g.db
    packages = db.fetch_all("SELECT * FROM packages ORDER BY id DESC")
    addons = db.fetch_all("SELECT * FROM addons ORDER BY id DESC")
    return jsonify({"packages": packages, "addons": addons})


@app.post("/api/admin/packages")
@require_auth(("admin",))
def admin_create_package() -> Any:
    db: DBConnection = g.db
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    category = (data.get("category") or "").strip()
    budget_tier = (data.get("budget_tier") or "").strip()
    description = (data.get("description") or "").strip()
    image_url = (data.get("image_url") or "https://images.unsplash.com/photo-1530103862676-de8c9debad1d?auto=format&fit=crop&w=900&q=80").strip()

    try:
        price_inr = int(data.get("price_inr"))
        setup_duration_mins = int(data.get("setup_duration_mins") or 60)
    except (TypeError, ValueError):
        return jsonify({"error": "Valid price_inr and setup_duration_mins are required."}), 400

    if not title or category not in ALLOWED_CATEGORIES or budget_tier not in ALLOWED_TIERS or not description:
        return jsonify({"error": "Valid title, category, budget_tier, and description are required."}), 400

    pkg_id = db.insert_returning_id(
        """
        INSERT INTO packages (title, category, budget_tier, price_inr, setup_duration_mins, description, image_url, is_available)
        VALUES (:title, :category, :budget_tier, :price_inr, :setup_duration_mins, :description, :image_url, 1)
        """,
        {
            "title": title,
            "category": category,
            "budget_tier": budget_tier,
            "price_inr": price_inr,
            "setup_duration_mins": setup_duration_mins,
            "description": description,
            "image_url": image_url,
        },
    )
    pkg = db.fetch_one("SELECT * FROM packages WHERE id = :id", {"id": pkg_id})
    return jsonify({"package": pkg}), 201


@app.put("/api/admin/packages/<int:pkg_id>")
@require_auth(("admin",))
def admin_update_package(pkg_id: int) -> Any:
    db: DBConnection = g.db
    existing = db.fetch_one("SELECT * FROM packages WHERE id = :id", {"id": pkg_id})
    if not existing:
        return jsonify({"error": "Package not found."}), 404

    data = request.get_json(silent=True) or {}
    title = (data.get("title") or existing["title"]).strip()
    category = (data.get("category") or existing["category"]).strip()
    budget_tier = (data.get("budget_tier") or existing["budget_tier"]).strip()
    description = (data.get("description") or existing["description"]).strip()
    image_url = (data.get("image_url") or existing["image_url"]).strip()
    price_inr = int(data.get("price_inr", existing["price_inr"]))
    setup_duration_mins = int(data.get("setup_duration_mins", existing["setup_duration_mins"]))
    is_available = 1 if data.get("is_available", bool(existing["is_available"])) else 0

    if category not in ALLOWED_CATEGORIES or budget_tier not in ALLOWED_TIERS:
        return jsonify({"error": "Invalid category or budget_tier."}), 400

    db.execute(
        """
        UPDATE packages
        SET title = :title, category = :category, budget_tier = :budget_tier,
            price_inr = :price_inr, setup_duration_mins = :setup_duration_mins,
            description = :description, image_url = :image_url, is_available = :is_available
        WHERE id = :id
        """,
        {
            "title": title,
            "category": category,
            "budget_tier": budget_tier,
            "price_inr": price_inr,
            "setup_duration_mins": setup_duration_mins,
            "description": description,
            "image_url": image_url,
            "is_available": is_available,
            "id": pkg_id,
        },
    )
    pkg = db.fetch_one("SELECT * FROM packages WHERE id = :id", {"id": pkg_id})
    return jsonify({"package": pkg})


@app.post("/api/admin/addons")
@require_auth(("admin",))
def admin_create_addon() -> Any:
    db: DBConnection = g.db
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    description = (data.get("description") or "").strip()
    try:
        price_inr = int(data.get("price_inr"))
    except (TypeError, ValueError):
        return jsonify({"error": "Valid price_inr is required."}), 400

    if not name or not description:
        return jsonify({"error": "Name and description are required."}), 400

    aid = db.insert_returning_id(
        "INSERT INTO addons (name, price_inr, description, is_available) VALUES (:name, :price_inr, :description, 1)",
        {"name": name, "price_inr": price_inr, "description": description},
    )
    addon = db.fetch_one("SELECT * FROM addons WHERE id = :id", {"id": aid})
    return jsonify({"addon": addon}), 201


@app.put("/api/admin/addons/<int:addon_id>")
@require_auth(("admin",))
def admin_update_addon(addon_id: int) -> Any:
    db: DBConnection = g.db
    existing = db.fetch_one("SELECT * FROM addons WHERE id = :id", {"id": addon_id})
    if not existing:
        return jsonify({"error": "Add-on not found."}), 404

    data = request.get_json(silent=True) or {}
    name = (data.get("name") or existing["name"]).strip()
    description = (data.get("description") or existing["description"]).strip()
    price_inr = int(data.get("price_inr", existing["price_inr"]))
    is_available = 1 if data.get("is_available", bool(existing.get("is_available", 1))) else 0

    db.execute(
        """
        UPDATE addons
        SET name = :name, price_inr = :price_inr, description = :description, is_available = :is_available
        WHERE id = :id
        """,
        {"name": name, "price_inr": price_inr, "description": description, "is_available": is_available, "id": addon_id},
    )
    addon = db.fetch_one("SELECT * FROM addons WHERE id = :id", {"id": addon_id})
    return jsonify({"addon": addon})


@app.patch("/api/admin/decorators/<int:user_id>/verify")
@require_auth(("admin",))
def admin_toggle_decorator_verification(user_id: int) -> Any:
    db: DBConnection = g.db
    decorator = db.fetch_one("SELECT * FROM users WHERE id = :id AND role = 'decorator'", {"id": user_id})
    if not decorator:
        return jsonify({"error": "Decorator account not found."}), 404

    data = request.get_json(silent=True) or {}
    if "is_verified" in data:
        new_verified = 1 if bool(data["is_verified"]) else 0
    else:
        new_verified = 0 if bool(decorator["is_verified"]) else 1

    db.execute("UPDATE users SET is_verified = :v WHERE id = :id", {"v": new_verified, "id": user_id})
    updated = db.fetch_one("SELECT * FROM users WHERE id = :id", {"id": user_id})
    return jsonify({"decorator": sanitize_user(updated)})


@app.get("/api/admin/notifications")
@require_auth(("admin",))
def admin_list_notifications() -> Any:
    db: DBConnection = g.db
    logs = db.fetch_all(
        """
        SELECT id, booking_id, recipient_email, recipient_role, email_type, subject, html_preview, delivery_status, sent_at
        FROM notification_logs
        ORDER BY id DESC
        LIMIT 100
        """
    )
    return jsonify({"logs": logs})


class VercelPathFixer:
    """Restores original PATH_INFO when Vercel rewrites routes to /api/index."""

    def __init__(self, wsgi_app: Any) -> None:
        self.wsgi_app = wsgi_app

    def __call__(self, environ: dict[str, Any], start_response: Any) -> Any:
        raw_qs = environ.get("QUERY_STRING", "")
        pairs = parse_qsl(raw_qs, keep_blank_values=True)
        vpath = None
        kept_pairs: list[tuple[str, str]] = []
        for k, v in pairs:
            if k == "__vpath" and vpath is None:
                vpath = v
            else:
                kept_pairs.append((k, v))

        if vpath:
            if not vpath.startswith("/"):
                vpath = f"/{vpath}"
            environ["PATH_INFO"] = vpath
            environ["QUERY_STRING"] = urlencode(kept_pairs)
        elif environ.get("PATH_INFO") in ("", "/api/index"):
            original_uri = (
                environ.get("HTTP_X_FORWARDED_URI")
                or environ.get("HTTP_X_ORIGINAL_URL")
                or environ.get("REQUEST_URI")
                or ""
            )
            if original_uri:
                parsed = urlparse(original_uri)
                if parsed.path and parsed.path != "/api/index":
                    environ["PATH_INFO"] = parsed.path
                    if parsed.query and not raw_qs:
                        environ["QUERY_STRING"] = parsed.query

        return self.wsgi_app(environ, start_response)


app.wsgi_app = VercelPathFixer(app.wsgi_app)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_ENV", "development") == "development"
    app.run(host="0.0.0.0", port=port, debug=debug)
