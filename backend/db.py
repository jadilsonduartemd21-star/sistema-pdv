from __future__ import annotations

import sqlite3

from flask import current_app, g
from werkzeug.security import generate_password_hash

from .utils import now_iso


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'manager', 'seller')),
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id TEXT,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    collection_name TEXT NOT NULL DEFAULT '',
    size TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    price_cents INTEGER NOT NULL DEFAULT 0,
    cost_cents INTEGER NOT NULL DEFAULT 0,
    stock_quantity INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id TEXT,
    name TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    legacy_id TEXT,
    customer_id INTEGER,
    payment_method TEXT NOT NULL CHECK (payment_method IN ('cash', 'pix', 'card', 'fiado')),
    total_cents INTEGER NOT NULL,
    cost_cents INTEGER NOT NULL,
    profit_cents INTEGER NOT NULL,
    sale_date TEXT NOT NULL,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers (id),
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL,
    product_id INTEGER,
    product_name TEXT NOT NULL,
    sku TEXT NOT NULL,
    collection_name TEXT NOT NULL,
    size TEXT NOT NULL,
    color TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    unit_cost_cents INTEGER NOT NULL,
    subtotal_cents INTEGER NOT NULL,
    cost_total_cents INTEGER NOT NULL,
    profit_total_cents INTEGER NOT NULL,
    FOREIGN KEY (sale_id) REFERENCES sales (id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES products (id)
);

CREATE TABLE IF NOT EXISTS inventory_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    movement_type TEXT NOT NULL CHECK (movement_type IN ('entry', 'exit', 'adjust')),
    quantity_delta INTEGER NOT NULL,
    previous_stock INTEGER NOT NULL,
    new_stock INTEGER NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    reference_type TEXT NOT NULL DEFAULT '',
    reference_code TEXT NOT NULL DEFAULT '',
    movement_date TEXT NOT NULL,
    created_by INTEGER,
    FOREIGN KEY (product_id) REFERENCES products (id),
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    expense_date TEXT NOT NULL,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS debts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id TEXT,
    sale_id INTEGER,
    code TEXT NOT NULL UNIQUE,
    customer_id INTEGER,
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    debt_date TEXT NOT NULL,
    paid INTEGER NOT NULL DEFAULT 0,
    paid_date TEXT,
    received_method TEXT,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (sale_id) REFERENCES sales (id),
    FOREIGN KEY (customer_id) REFERENCES customers (id),
    FOREIGN KEY (created_by) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id TEXT,
    debt_id INTEGER,
    customer_id INTEGER,
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    payment_method TEXT NOT NULL CHECK (payment_method IN ('cash', 'pix', 'card', 'fiado')),
    receipt_date TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    created_by INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (debt_id) REFERENCES debts (id),
    FOREIGN KEY (customer_id) REFERENCES customers (id),
    FOREIGN KEY (created_by) REFERENCES users (id)
);
"""


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_: object | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def seed_default_users(db: sqlite3.Connection) -> None:
    count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count:
        return

    created_at = now_iso()
    defaults = [
        ("Administrador", "admin", generate_password_hash("admin123"), "admin"),
        ("Gerente", "gerente", generate_password_hash("gerente123"), "manager"),
        ("Vendedor", "vendedor", generate_password_hash("vendedor123"), "seller"),
    ]
    db.executemany(
        "INSERT INTO users (name, username, password_hash, role, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
        [(name, username, password_hash, role, created_at) for name, username, password_hash, role in defaults],
    )


def init_db() -> None:
    db = get_db()
    db.executescript(SCHEMA)
    seed_default_users(db)

    from .services.legacy import seed_from_legacy_html

    seed_from_legacy_html(db)
    db.commit()


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
