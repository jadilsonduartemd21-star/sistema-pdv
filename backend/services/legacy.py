from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3

from flask import current_app

from ..utils import make_code, now_iso


def _extract_js_array(text: str, const_name: str) -> list[dict]:
    match = re.search(rf"const\s+{re.escape(const_name)}\s*=\s*(\[[\s\S]*?\]);", text)
    if not match:
        return []

    raw = match.group(1)
    raw = re.sub(r"(\b[a-zA-Z_][a-zA-Z0-9_]*)\s*:", r'"\1":', raw)
    raw = re.sub(r",\s*([}\]])", r"\1", raw)
    return json.loads(raw)


def _legacy_html_path() -> Path | None:
    root_dir = Path(current_app.root_path).parent
    matches = sorted(root_dir.glob(current_app.config["LEGACY_HTML_GLOB"]))
    return matches[0] if matches else None


def seed_from_legacy_html(db: sqlite3.Connection) -> None:
    product_count = db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    customer_count = db.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    if product_count and customer_count:
        return

    legacy_path = _legacy_html_path()
    if legacy_path is None:
        return

    text = legacy_path.read_text(encoding="utf-8", errors="ignore")
    products = _extract_js_array(text, "SEED_PRODUCTS")
    customers = _extract_js_array(text, "SEED_CUSTOMERS")
    created_at = now_iso()

    if not product_count:
        for product in products:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO products
                    (legacy_id, sku, name, collection_name, size, color, price_cents, cost_cents, stock_quantity, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?)
                """,
                (
                    product.get("id"),
                    str(product.get("sku", "")).strip(),
                    str(product.get("name", "")).strip(),
                    str(product.get("collection", "")).strip(),
                    str(product.get("size", "")).strip(),
                    str(product.get("color", "")).strip(),
                    int(round(float(product.get("price", 0) or 0) * 100)),
                    int(product.get("stockQuantity", 0) or 0),
                    created_at,
                    created_at,
                ),
            )
            product_id = cursor.lastrowid
            initial_stock = int(product.get("stockQuantity", 0) or 0)
            if product_id and initial_stock > 0:
                db.execute(
                    """
                    INSERT INTO inventory_movements
                        (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                    VALUES (?, 'adjust', ?, 0, ?, 'Carga inicial do catalogo legado', 'seed', ?, ?, 1)
                    """,
                    (product_id, initial_stock, initial_stock, legacy_path.name, created_at),
                )

    if not customer_count:
        db.executemany(
            """
            INSERT INTO customers (legacy_id, name, phone, email, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, '', ?, ?)
            """,
            [
                (
                    customer.get("id"),
                    str(customer.get("name", "")).strip(),
                    str(customer.get("phone", "")).strip(),
                    str(customer.get("email", "")).strip(),
                    created_at,
                    created_at,
                )
                for customer in customers
            ],
        )


def import_legacy_backup(db: sqlite3.Connection, payload: dict, user_id: int) -> None:
    raw = payload.get("data", payload)
    if not isinstance(raw, dict):
        raise ValueError("Backup invalido: estrutura principal ausente.")
    if not isinstance(raw.get("products"), list) or not isinstance(raw.get("customers"), list):
        raise ValueError("Backup invalido: produtos ou clientes ausentes.")

    exported_at = payload.get("exportedAt") or now_iso()

    db.execute("BEGIN")
    db.execute("DELETE FROM receipts")
    db.execute("DELETE FROM debts")
    db.execute("DELETE FROM inventory_movements")
    db.execute("DELETE FROM sale_items")
    db.execute("DELETE FROM sales")
    db.execute("DELETE FROM expenses")
    db.execute("DELETE FROM customers")
    db.execute("DELETE FROM products")

    product_map: dict[str, int] = {}
    product_cost_map: dict[int, int] = {}

    for product in raw.get("products", []):
        price_cents = int(round(float(product.get("price", 0) or 0) * 100))
        cost_cents = int(round(float(product.get("cost", 0) or 0) * 100))
        stock_quantity = int(product.get("stockQuantity", 0) or 0)
        cursor = db.execute(
            """
            INSERT INTO products
                (legacy_id, sku, name, collection_name, size, color, price_cents, cost_cents, stock_quantity, active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                product.get("id"),
                str(product.get("sku", "")).strip(),
                str(product.get("name", "")).strip(),
                str(product.get("collection", "")).strip(),
                str(product.get("size", "")).strip(),
                str(product.get("color", "")).strip(),
                price_cents,
                cost_cents,
                stock_quantity,
                exported_at,
                exported_at,
            ),
        )
        product_id = cursor.lastrowid
        product_map[str(product.get("id"))] = product_id
        product_cost_map[product_id] = cost_cents
        if stock_quantity > 0:
            db.execute(
                """
                INSERT INTO inventory_movements
                    (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                VALUES (?, 'adjust', ?, 0, ?, 'Estoque inicial importado do backup legado', 'import', ?, ?, ?)
                """,
                (product_id, stock_quantity, stock_quantity, payload.get("app", "LEGACY"), exported_at, user_id),
            )

    customer_map: dict[str, int] = {}
    for customer in raw.get("customers", []):
        cursor = db.execute(
            """
            INSERT INTO customers (legacy_id, name, phone, email, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, '', ?, ?)
            """,
            (
                customer.get("id"),
                str(customer.get("name", "")).strip(),
                str(customer.get("phone", "")).strip(),
                str(customer.get("email", "")).strip(),
                exported_at,
                exported_at,
            ),
        )
        customer_map[str(customer.get("id"))] = cursor.lastrowid

    sale_id_map: dict[str, int] = {}
    for sale in sorted(raw.get("sales", []), key=lambda item: item.get("date") or ""):
        items = sale.get("items") or []
        normalized_items = []
        total_cents = 0
        cost_total_cents = 0
        for item in items:
            product_id = product_map.get(str(item.get("productId")))
            quantity = int(item.get("quantity", 1) or 1)
            unit_price_cents = int(round(float(item.get("unitPrice", 0) or 0) * 100))
            unit_cost_cents = product_cost_map.get(product_id, 0)
            subtotal_cents = int(round(float(item.get("subtotal", 0) or (quantity * unit_price_cents / 100)) * 100))
            cost_item_cents = unit_cost_cents * quantity
            normalized_items.append(
                {
                    "product_id": product_id,
                    "product_name": str(item.get("productName", "")),
                    "sku": str(item.get("sku", "")),
                    "collection_name": str(item.get("collection", "")),
                    "size": str(item.get("size", "")),
                    "color": str(item.get("color", "")),
                    "quantity": quantity,
                    "unit_price_cents": unit_price_cents,
                    "unit_cost_cents": unit_cost_cents,
                    "subtotal_cents": subtotal_cents,
                    "cost_total_cents": cost_item_cents,
                    "profit_total_cents": subtotal_cents - cost_item_cents,
                }
            )
            total_cents += subtotal_cents
            cost_total_cents += cost_item_cents

        cursor = db.execute(
            """
            INSERT INTO sales
                (code, legacy_id, customer_id, payment_method, total_cents, cost_cents, profit_cents, sale_date, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sale.get("id") or make_code("VND"),
                sale.get("id"),
                customer_map.get(str(sale.get("customerId"))) if sale.get("customerId") is not None else None,
                sale.get("paymentMethod") or "cash",
                int(round(float(sale.get("totalAmount", 0) or 0) * 100)) or total_cents,
                cost_total_cents,
                (int(round(float(sale.get("totalAmount", 0) or 0) * 100)) or total_cents) - cost_total_cents,
                sale.get("date") or exported_at,
                user_id,
                exported_at,
            ),
        )
        sale_db_id = cursor.lastrowid
        sale_id_map[str(sale.get("id"))] = sale_db_id
        for item in normalized_items:
            db.execute(
                """
                INSERT INTO sale_items
                    (sale_id, product_id, product_name, sku, collection_name, size, color, quantity, unit_price_cents, unit_cost_cents, subtotal_cents, cost_total_cents, profit_total_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sale_db_id,
                    item["product_id"],
                    item["product_name"],
                    item["sku"],
                    item["collection_name"],
                    item["size"],
                    item["color"],
                    item["quantity"],
                    item["unit_price_cents"],
                    item["unit_cost_cents"],
                    item["subtotal_cents"],
                    item["cost_total_cents"],
                    item["profit_total_cents"],
                ),
            )

    for expense in raw.get("expenses", []):
        db.execute(
            """
            INSERT INTO expenses (description, category, amount_cents, expense_date, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(expense.get("description", "")).strip(),
                str(expense.get("category", "")).strip(),
                int(round(float(expense.get("amount", 0) or 0) * 100)),
                expense.get("date") or exported_at,
                user_id,
                exported_at,
            ),
        )

    debt_map: dict[str, int] = {}
    for debt in raw.get("debts", []):
        cursor = db.execute(
            """
            INSERT INTO debts
                (legacy_id, sale_id, code, customer_id, description, amount_cents, debt_date, paid, paid_date, received_method, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                debt.get("id"),
                sale_id_map.get(str(debt.get("saleId"))),
                debt.get("id") or make_code("DBT"),
                customer_map.get(str(debt.get("customerId"))) if debt.get("customerId") is not None else None,
                str(debt.get("description", "")).strip(),
                int(round(float(debt.get("amount", 0) or 0) * 100)),
                debt.get("date") or exported_at,
                1 if debt.get("paid") else 0,
                debt.get("paidDate"),
                debt.get("receivedMethod"),
                user_id,
                exported_at,
            ),
        )
        debt_map[str(debt.get("id"))] = cursor.lastrowid

    for receipt in raw.get("receipts", []):
        db.execute(
            """
            INSERT INTO receipts
                (legacy_id, debt_id, customer_id, description, amount_cents, payment_method, receipt_date, source, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                receipt.get("id"),
                debt_map.get(str(receipt.get("debtId"))) if receipt.get("debtId") is not None else None,
                customer_map.get(str(receipt.get("customerId"))) if receipt.get("customerId") is not None else None,
                str(receipt.get("description", "")).strip(),
                int(round(float(receipt.get("amount", 0) or 0) * 100)),
                receipt.get("paymentMethod") or "cash",
                receipt.get("date") or exported_at,
                receipt.get("source") or "legacy",
                user_id,
                exported_at,
            ),
        )

    db.commit()


def export_backup(db: sqlite3.Connection) -> dict:
    products = [
        {
            "id": row["legacy_id"] or f"prd-{row['id']}",
            "sku": row["sku"],
            "name": row["name"],
            "collection": row["collection_name"],
            "size": row["size"],
            "color": row["color"],
            "price": row["price_cents"] / 100,
            "cost": row["cost_cents"] / 100,
            "stockQuantity": row["stock_quantity"],
        }
        for row in db.execute("SELECT * FROM products ORDER BY name, size").fetchall()
    ]

    customers = [
        {
            "id": row["legacy_id"] or f"cus-{row['id']}",
            "name": row["name"],
            "phone": row["phone"],
            "email": row["email"],
        }
        for row in db.execute("SELECT * FROM customers ORDER BY name").fetchall()
    ]

    sales_rows = db.execute("SELECT * FROM sales ORDER BY sale_date DESC").fetchall()
    sale_ids = [row["id"] for row in sales_rows]
    sale_items = []
    if sale_ids:
        placeholders = ",".join("?" for _ in sale_ids)
        sale_items = db.execute(f"SELECT * FROM sale_items WHERE sale_id IN ({placeholders}) ORDER BY id", sale_ids).fetchall()

    items_by_sale: dict[int, list[dict]] = {}
    for item in sale_items:
        items_by_sale.setdefault(item["sale_id"], []).append(
            {
                "productId": item["product_id"],
                "productName": item["product_name"],
                "sku": item["sku"],
                "size": item["size"],
                "color": item["color"],
                "collection": item["collection_name"],
                "quantity": item["quantity"],
                "unitPrice": item["unit_price_cents"] / 100,
                "subtotal": item["subtotal_cents"] / 100,
            }
        )

    sales = [
        {
            "id": row["legacy_id"] or row["code"],
            "customerId": row["customer_id"],
            "paymentMethod": row["payment_method"],
            "totalAmount": row["total_cents"] / 100,
            "date": row["sale_date"],
            "items": items_by_sale.get(row["id"], []),
        }
        for row in sales_rows
    ]

    expenses = [
        {
            "id": row["id"],
            "description": row["description"],
            "category": row["category"],
            "amount": row["amount_cents"] / 100,
            "date": row["expense_date"],
        }
        for row in db.execute("SELECT * FROM expenses ORDER BY expense_date DESC").fetchall()
    ]

    debts = [
        {
            "id": row["legacy_id"] or row["code"],
            "customerId": row["customer_id"],
            "description": row["description"],
            "amount": row["amount_cents"] / 100,
            "date": row["debt_date"],
            "paid": bool(row["paid"]),
            "paidDate": row["paid_date"],
            "receivedMethod": row["received_method"],
        }
        for row in db.execute("SELECT * FROM debts ORDER BY debt_date DESC").fetchall()
    ]

    receipts = [
        {
            "id": row["legacy_id"] or row["id"],
            "debtId": row["debt_id"],
            "customerId": row["customer_id"],
            "description": row["description"],
            "amount": row["amount_cents"] / 100,
            "paymentMethod": row["payment_method"],
            "date": row["receipt_date"],
            "source": row["source"],
        }
        for row in db.execute("SELECT * FROM receipts ORDER BY receipt_date DESC").fetchall()
    ]

    inventory_movements = [
        {
            "id": row["id"],
            "productId": row["product_id"],
            "movementType": row["movement_type"],
            "quantityDelta": row["quantity_delta"],
            "previousStock": row["previous_stock"],
            "newStock": row["new_stock"],
            "reason": row["reason"],
            "referenceType": row["reference_type"],
            "referenceCode": row["reference_code"],
            "movementDate": row["movement_date"],
        }
        for row in db.execute("SELECT * FROM inventory_movements ORDER BY movement_date DESC").fetchall()
    ]

    return {
        "app": "RELAXE PDV Modular",
        "version": 1,
        "exportedAt": now_iso(),
        "data": {
            "products": products,
            "customers": customers,
            "sales": sales,
            "expenses": expenses,
            "debts": debts,
            "receipts": receipts,
            "inventoryMovements": inventory_movements,
        },
    }
