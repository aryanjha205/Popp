"""Database layer for Popp supporting both PostgreSQL and SQLite."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import ssl
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

from werkzeug.security import generate_password_hash

logger = logging.getLogger("popp.database")

PARAM_PATTERN = re.compile(r"(?<!:):([a-zA-Z_][a-zA-Z0-9_]*)")


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DBConnection:
    """Unified database wrapper for SQLite and PostgreSQL (psycopg or pg8000)."""

    def __init__(self, conn: Any, backend: str, driver: str = "sqlite3") -> None:
        self.conn = conn
        self.backend = backend
        self.driver = driver

    def _prepare(self, sql: str, params: dict[str, Any] | None = None) -> tuple[str, Any]:
        params = params or {}
        if self.driver == "psycopg":
            return PARAM_PATTERN.sub(r"%(\1)s", sql), params
        if self.driver == "pg8000":
            values: list[Any] = []

            def _repl(match: re.Match[str]) -> str:
                values.append(params[match.group(1)])
                return "%s"

            return PARAM_PATTERN.sub(_repl, sql), tuple(values)
        return sql, params

    @staticmethod
    def _normalize_row(row: Any, description: Any = None) -> dict[str, Any]:
        if row is None:
            return {}
        if isinstance(row, (list, tuple)) and description:
            cols = [d[0] for d in description]
            data = dict(zip(cols, row))
        else:
            data = dict(row)
        for key, value in data.items():
            if isinstance(value, datetime):
                data[key] = value.strftime("%Y-%m-%d %H:%M:%S")
        return data

    def fetch_one(self, sql: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        prepared, bound = self._prepare(sql, params)
        cur = self.conn.cursor()
        cur.execute(prepared, bound)
        row = cur.fetchone()
        if row is None:
            return None
        return self._normalize_row(row, cur.description)

    def fetch_all(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        prepared, bound = self._prepare(sql, params)
        cur = self.conn.cursor()
        cur.execute(prepared, bound)
        rows = cur.fetchall()
        return [self._normalize_row(r, cur.description) for r in rows]

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> int:
        prepared, bound = self._prepare(sql, params)
        cur = self.conn.cursor()
        cur.execute(prepared, bound)
        return cur.rowcount

    def insert_returning_id(self, sql: str, params: dict[str, Any] | None = None) -> int:
        prepared, bound = self._prepare(sql, params)
        cur = self.conn.cursor()
        if self.backend == "postgres":
            cur.execute(f"{prepared} RETURNING id", bound)
            row = cur.fetchone()
            normalized = self._normalize_row(row, cur.description)
            return int(normalized["id"])
        cur.execute(prepared, bound)
        return int(cur.lastrowid)

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def close(self) -> None:
        self.conn.close()


class DatabaseManager:
    """Manages connections, schema setup, and idempotent seeding."""

    def __init__(self) -> None:
        default_sqlite = "/tmp/popp.db" if os.getenv("VERCEL") else os.path.join(os.path.dirname(__file__), "popp.db")
        self.sqlite_path = os.getenv("SQLITE_PATH", default_sqlite)
        self.database_url = os.getenv("DATABASE_URL", "").strip()
        self.pg_driver = ""
        self.backend = self._detect_backend()

    def _connect_pg8000(self) -> Any:
        import pg8000.dbapi

        parsed = urlparse(self.database_url)
        ssl_ctx = ssl.create_default_context() if "sslmode=require" in self.database_url else None
        return pg8000.dbapi.connect(
            user=unquote(parsed.username or ""),
            password=unquote(parsed.password or ""),
            host=parsed.hostname or "localhost",
            port=parsed.port or 5432,
            database=parsed.path.lstrip("/"),
            ssl_context=ssl_ctx,
            timeout=6,
        )

    def _detect_backend(self) -> str:
        forced = os.getenv("DB_BACKEND", "").strip().lower()
        if forced == "sqlite":
            return "sqlite"
        if self.database_url.startswith(("postgres://", "postgresql://")):
            try:
                import psycopg
                from psycopg.rows import dict_row

                with psycopg.connect(
                    self.database_url,
                    connect_timeout=5,
                    row_factory=dict_row,
                ) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1")
                self.pg_driver = "psycopg"
                logger.info("Connected to PostgreSQL backend (psycopg).")
                return "postgres"
            except Exception as exc:
                logger.info("psycopg unavailable (%s), trying pure-Python pg8000.", exc)

            try:
                conn = self._connect_pg8000()
                cur = conn.cursor()
                cur.execute("SELECT 1")
                conn.close()
                self.pg_driver = "pg8000"
                logger.info("Connected to PostgreSQL backend (pg8000).")
                return "postgres"
            except Exception as exc:
                logger.warning("PostgreSQL unreachable (%s). Falling back to SQLite at %s.", exc, self.sqlite_path)
        return "sqlite"

    def connect(self) -> DBConnection:
        if self.backend == "postgres":
            if self.pg_driver == "psycopg":
                import psycopg
                from psycopg.rows import dict_row

                conn = psycopg.connect(self.database_url, row_factory=dict_row)
                return DBConnection(conn, "postgres", "psycopg")
            conn = self._connect_pg8000()
            return DBConnection(conn, "postgres", "pg8000")

        conn = sqlite3.connect(self.sqlite_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return DBConnection(conn, "sqlite", "sqlite3")

    @contextmanager
    def session(self) -> Iterator[DBConnection]:
        db = self.connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def init_db(self) -> None:
        """Create tables if missing and seed initial data if empty."""
        with self.session() as db:
            id_col = "SERIAL PRIMARY KEY" if db.backend == "postgres" else "INTEGER PRIMARY KEY AUTOINCREMENT"
            statements = [
                f"""
                CREATE TABLE IF NOT EXISTS users (
                    id {id_col},
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    phone TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('client', 'decorator', 'admin')),
                    city TEXT NOT NULL DEFAULT 'Mumbai',
                    is_verified INTEGER NOT NULL DEFAULT 1,
                    avg_rating REAL NOT NULL DEFAULT 5.0,
                    completed_jobs_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS packages (
                    id {id_col},
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    budget_tier TEXT NOT NULL CHECK (budget_tier IN ('Express', 'Classic', 'Luxe')),
                    price_inr INTEGER NOT NULL,
                    setup_duration_mins INTEGER NOT NULL DEFAULT 60,
                    description TEXT NOT NULL,
                    image_url TEXT NOT NULL,
                    is_available INTEGER NOT NULL DEFAULT 1
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS addons (
                    id {id_col},
                    name TEXT NOT NULL,
                    price_inr INTEGER NOT NULL,
                    description TEXT NOT NULL,
                    is_available INTEGER NOT NULL DEFAULT 1
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS bookings (
                    id {id_col},
                    client_id INTEGER NOT NULL REFERENCES users(id),
                    decorator_id INTEGER REFERENCES users(id),
                    is_dispatched INTEGER NOT NULL DEFAULT 0,
                    package_id INTEGER NOT NULL REFERENCES packages(id),
                    addon_ids TEXT NOT NULL DEFAULT '[]',
                    event_date TEXT NOT NULL,
                    time_slot TEXT NOT NULL,
                    address TEXT NOT NULL,
                    city TEXT NOT NULL,
                    contact_phone TEXT NOT NULL DEFAULT '',
                    contact_email TEXT NOT NULL DEFAULT '',
                    subtotal_inr REAL NOT NULL,
                    tax_inr REAL NOT NULL,
                    total_price_inr REAL NOT NULL,
                    decorator_payout_inr REAL NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'Pending'
                        CHECK (status IN ('Pending', 'Assigned', 'En Route', 'In Progress', 'Completed', 'Cancelled')),
                    payout_status TEXT NOT NULL DEFAULT 'Not Ready'
                        CHECK (payout_status IN ('Not Ready', 'Unpaid', 'Paid')),
                    payout_ref TEXT,
                    paid_at TEXT,
                    client_rating INTEGER,
                    client_review TEXT,
                    created_at TEXT NOT NULL
                )
                """,
                f"""
                CREATE TABLE IF NOT EXISTS notification_logs (
                    id {id_col},
                    booking_id INTEGER REFERENCES bookings(id),
                    recipient_email TEXT NOT NULL,
                    recipient_role TEXT NOT NULL,
                    email_type TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    html_preview TEXT NOT NULL,
                    delivery_status TEXT NOT NULL DEFAULT 'logged',
                    sent_at TEXT NOT NULL
                )
                """,
            ]
            for stmt in statements:
                db.execute(stmt)

            self._ensure_optional_columns(db)
            self._seed_if_empty(db)

    def _ensure_optional_columns(self, db: DBConnection) -> None:
        """Add backward-compatible columns if connecting to an older schema."""
        if db.backend == "postgres":
            db.execute("ALTER TABLE addons ADD COLUMN IF NOT EXISTS is_available INTEGER NOT NULL DEFAULT 1")
            db.execute("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS contact_phone TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE bookings ADD COLUMN IF NOT EXISTS contact_email TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS delivery_status TEXT NOT NULL DEFAULT 'logged'")
            return

        def has_col(table: str, col: str) -> bool:
            rows = db.fetch_all(f"PRAGMA table_info({table})")
            return any(r["name"] == col for r in rows)

        if not has_col("addons", "is_available"):
            db.execute("ALTER TABLE addons ADD COLUMN is_available INTEGER NOT NULL DEFAULT 1")
        if not has_col("bookings", "contact_phone"):
            db.execute("ALTER TABLE bookings ADD COLUMN contact_phone TEXT NOT NULL DEFAULT ''")
        if not has_col("bookings", "contact_email"):
            db.execute("ALTER TABLE bookings ADD COLUMN contact_email TEXT NOT NULL DEFAULT ''")
        if not has_col("notification_logs", "delivery_status"):
            db.execute("ALTER TABLE notification_logs ADD COLUMN delivery_status TEXT NOT NULL DEFAULT 'logged'")

    def _seed_if_empty(self, db: DBConnection) -> None:
        user_count = db.fetch_one("SELECT COUNT(*) AS cnt FROM users")
        if user_count and int(user_count["cnt"]) > 0:
            return

        now = utc_now_iso()
        demo_pw_hash = generate_password_hash("popp1234")

        users_seed = [
            {
                "name": "Aarav Mehta",
                "email": "admin@popp.in",
                "phone": "+919820010001",
                "password_hash": demo_pw_hash,
                "role": "admin",
                "city": "Mumbai",
                "is_verified": 1,
                "avg_rating": 5.0,
                "completed_jobs_count": 0,
                "created_at": now,
            },
            {
                "name": "Rhea Kapoor",
                "email": "decorator@popp.in",
                "phone": "+919820020001",
                "password_hash": demo_pw_hash,
                "role": "decorator",
                "city": "Mumbai",
                "is_verified": 1,
                "avg_rating": 4.9,
                "completed_jobs_count": 48,
                "created_at": now,
            },
            {
                "name": "Kabir Sharma",
                "email": "kabir@popp.in",
                "phone": "+919820020002",
                "password_hash": demo_pw_hash,
                "role": "decorator",
                "city": "Mumbai",
                "is_verified": 1,
                "avg_rating": 4.6,
                "completed_jobs_count": 31,
                "created_at": now,
            },
            {
                "name": "Naina Verma",
                "email": "naina@popp.in",
                "phone": "+919820020003",
                "password_hash": demo_pw_hash,
                "role": "decorator",
                "city": "Mumbai",
                "is_verified": 1,
                "avg_rating": 4.2,
                "completed_jobs_count": 19,
                "created_at": now,
            },
            {
                "name": "Ananya Iyer",
                "email": "client@popp.in",
                "phone": "+919820030001",
                "password_hash": demo_pw_hash,
                "role": "client",
                "city": "Mumbai",
                "is_verified": 1,
                "avg_rating": 5.0,
                "completed_jobs_count": 0,
                "created_at": now,
            },
        ]

        user_ids: dict[str, int] = {}
        for u in users_seed:
            uid = db.insert_returning_id(
                """
                INSERT INTO users (name, email, phone, password_hash, role, city, is_verified, avg_rating, completed_jobs_count, created_at)
                VALUES (:name, :email, :phone, :password_hash, :role, :city, :is_verified, :avg_rating, :completed_jobs_count, :created_at)
                """,
                u,
            )
            user_ids[u["email"]] = uid

        packages_seed = [
            {
                "title": "Midnight Confetti Express",
                "category": "Birthday",
                "budget_tier": "Express",
                "price_inr": 2499,
                "setup_duration_mins": 45,
                "description": "Metallic coral & champagne balloon cluster, LED 'Happy Birthday' neon sign, and table scatter accents for quick apartment celebrations.",
                "image_url": "https://images.unsplash.com/photo-1530103862676-de8c9debad1d?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Velvet Rose Birthday Lounge",
                "category": "Birthday",
                "budget_tier": "Classic",
                "price_inr": 5499,
                "setup_duration_mins": 90,
                "description": "Organic balloon arch in rose-gold and plum, shimmer sequin backdrop panel, cake pedestal plinth, and warm ambient uplighting.",
                "image_url": "https://images.unsplash.com/photo-1464349153735-7db50ed83c84?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Candlelight Canopy Anniversary",
                "category": "Anniversary",
                "budget_tier": "Luxe",
                "price_inr": 8999,
                "setup_duration_mins": 120,
                "description": "Draped sheer canopy with 60+ flameless pillar candles, fresh red rose petal aisle, photo memory string lights, and luxury dining table styling.",
                "image_url": "https://images.unsplash.com/photo-1519741497674-611481863552?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Marry Me Rooftop Arch",
                "category": "Proposal",
                "budget_tier": "Luxe",
                "price_inr": 11999,
                "setup_duration_mins": 120,
                "description": "2.4m floral & pampas proposal ring arch, illuminated 'MARRY ME' marquee letters, rose-lined walkway, and champagne toast setup.",
                "image_url": "https://images.unsplash.com/photo-1511285560929-80b456fea0bc?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Cloud Nine Pastel Shower",
                "category": "Baby Shower",
                "budget_tier": "Classic",
                "price_inr": 6499,
                "setup_duration_mins": 90,
                "description": "Soft sage, cream, and butter-yellow balloon clouds, 'Oh Baby' wooden arch backdrop, teddy props, and dessert table risers.",
                "image_url": "https://images.unsplash.com/photo-1513151233558-d860c5398176?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Marigold & Brass Griha Pravesh",
                "category": "Housewarming",
                "budget_tier": "Classic",
                "price_inr": 4999,
                "setup_duration_mins": 75,
                "description": "Fresh marigold & jasmine toran doorway framing, brass urli bowl with floating candles, and warm foyer floral runners.",
                "image_url": "https://images.unsplash.com/photo-1604608672516-f1b9b1d37076?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Diwali Lantern & Fairy Aura",
                "category": "Festive",
                "budget_tier": "Express",
                "price_inr": 2999,
                "setup_duration_mins": 60,
                "description": "Moroccan-cut golden lanterns, warm waterfall fairy lights across balcony railings, and marigold floral accents.",
                "image_url": "https://images.unsplash.com/photo-1514525253161-7a46d19cd819?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Brand Pop-Up Balloon Garland",
                "category": "Corporate",
                "budget_tier": "Luxe",
                "price_inr": 14999,
                "setup_duration_mins": 120,
                "description": "Custom brand-color 4m entrance balloon installation, acrylic welcome easel signage, and retail display podium styling.",
                "image_url": "https://images.unsplash.com/photo-1540575467063-178a50c2df87?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
            {
                "title": "Neon Glow Milestone Bash",
                "category": "Birthday",
                "budget_tier": "Luxe",
                "price_inr": 9499,
                "setup_duration_mins": 120,
                "description": "UV-reactive metallic balloon wall, custom age neon glow backdrop, disco mirror balls, and cocktail table glow centerpieces.",
                "image_url": "https://images.unsplash.com/photo-1492684223066-81342ee5ff30?auto=format&fit=crop&w=900&q=80",
                "is_available": 1,
            },
        ]

        pkg_ids: list[int] = []
        for p in packages_seed:
            pid = db.insert_returning_id(
                """
                INSERT INTO packages (title, category, budget_tier, price_inr, setup_duration_mins, description, image_url, is_available)
                VALUES (:title, :category, :budget_tier, :price_inr, :setup_duration_mins, :description, :image_url, :is_available)
                """,
                p,
            )
            pkg_ids.append(pid)

        addons_seed = [
            {
                "name": "Fairy Light Curtain",
                "price_inr": 699,
                "description": "3m x 3m warm-white cascading micro-LED curtain backdrop.",
                "is_available": 1,
            },
            {
                "name": "Helium Bouquet",
                "price_inr": 899,
                "description": "12 floating chrome & confetti helium balloons with satin ribbons.",
                "is_available": 1,
            },
            {
                "name": "Next-Day Cleanup Slot",
                "price_inr": 599,
                "description": "Zero-hassle eco-friendly teardown & disposal pickup next morning.",
                "is_available": 1,
            },
            {
                "name": "Mini Photo Shoot",
                "price_inr": 1999,
                "description": "30-minute candid celebration shoot with 25 edited digital photos.",
                "is_available": 1,
            },
        ]

        addon_ids: list[int] = []
        for a in addons_seed:
            aid = db.insert_returning_id(
                """
                INSERT INTO addons (name, price_inr, description, is_available)
                VALUES (:name, :price_inr, :description, :is_available)
                """,
                a,
            )
            addon_ids.append(aid)

        today = datetime.now(timezone.utc).date()
        tomorrow = (today + timedelta(days=1)).strftime("%Y-%m-%d")
        in_two_days = (today + timedelta(days=2)).strftime("%Y-%m-%d")
        yesterday = (today - timedelta(days=1)).strftime("%Y-%m-%d")

        client_id = user_ids["client@popp.in"]
        rhea_id = user_ids["decorator@popp.in"]

        # 1. Pending booking (unassigned, hidden from all decorators)
        b1_sub = 8999 + 699 + 899
        b1_tax = round(b1_sub * 0.18, 2)
        b1_tot = round(b1_sub + b1_tax, 2)
        db.insert_returning_id(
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
                "client_id": client_id,
                "package_id": pkg_ids[2],  # Candlelight Canopy Anniversary
                "addon_ids": json.dumps([addon_ids[0], addon_ids[1]]),
                "event_date": in_two_days,
                "time_slot": "05:00 PM - 07:00 PM",
                "address": "1402 Sea Breeze Tower, Carter Road, Bandra West",
                "city": "Mumbai",
                "contact_phone": "+919820030001",
                "contact_email": "client@popp.in",
                "subtotal_inr": b1_sub,
                "tax_inr": b1_tax,
                "total_price_inr": b1_tot,
                "created_at": now,
            },
        )

        # 2. Assigned booking (dispatched ONLY to 4.9★ Rhea Kapoor)
        b2_sub = 5499 + 699
        b2_tax = round(b2_sub * 0.18, 2)
        b2_tot = round(b2_sub + b2_tax, 2)
        db.insert_returning_id(
            """
            INSERT INTO bookings (
                client_id, decorator_id, is_dispatched, package_id, addon_ids,
                event_date, time_slot, address, city, contact_phone, contact_email,
                subtotal_inr, tax_inr, total_price_inr, decorator_payout_inr,
                status, payout_status, created_at
            ) VALUES (
                :client_id, :decorator_id, 1, :package_id, :addon_ids,
                :event_date, :time_slot, :address, :city, :contact_phone, :contact_email,
                :subtotal_inr, :tax_inr, :total_price_inr, 3400,
                'Assigned', 'Not Ready', :created_at
            )
            """,
            {
                "client_id": client_id,
                "decorator_id": rhea_id,
                "package_id": pkg_ids[1],  # Velvet Rose Birthday Lounge
                "addon_ids": json.dumps([addon_ids[0]]),
                "event_date": tomorrow,
                "time_slot": "03:00 PM - 05:00 PM",
                "address": "704 Emerald Crest, Powai Lakeview",
                "city": "Mumbai",
                "contact_phone": "+919820030001",
                "contact_email": "client@popp.in",
                "subtotal_inr": b2_sub,
                "tax_inr": b2_tax,
                "total_price_inr": b2_tot,
                "created_at": now,
            },
        )

        # 3. Completed booking with Unpaid payout (ready for Admin to pay)
        b3_sub = 6499 + 599
        b3_tax = round(b3_sub * 0.18, 2)
        b3_tot = round(b3_sub + b3_tax, 2)
        db.insert_returning_id(
            """
            INSERT INTO bookings (
                client_id, decorator_id, is_dispatched, package_id, addon_ids,
                event_date, time_slot, address, city, contact_phone, contact_email,
                subtotal_inr, tax_inr, total_price_inr, decorator_payout_inr,
                status, payout_status, created_at
            ) VALUES (
                :client_id, :decorator_id, 1, :package_id, :addon_ids,
                :event_date, :time_slot, :address, :city, :contact_phone, :contact_email,
                :subtotal_inr, :tax_inr, :total_price_inr, 3900,
                'Completed', 'Unpaid', :created_at
            )
            """,
            {
                "client_id": client_id,
                "decorator_id": rhea_id,
                "package_id": pkg_ids[4],  # Cloud Nine Pastel Shower
                "addon_ids": json.dumps([addon_ids[2]]),
                "event_date": yesterday,
                "time_slot": "11:00 AM - 01:00 PM",
                "address": "301 Lotus Enclave, Juhu Tara Road",
                "city": "Mumbai",
                "contact_phone": "+919820030001",
                "contact_email": "client@popp.in",
                "subtotal_inr": b3_sub,
                "tax_inr": b3_tax,
                "total_price_inr": b3_tot,
                "created_at": now,
            },
        )
