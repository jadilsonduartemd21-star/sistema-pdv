from __future__ import annotations

import io
import json
from pathlib import Path
import re
import shutil
import sqlite3
import unicodedata
from zipfile import ZipFile

from flask import current_app

from ..utils import money_to_cents, now_iso


PRODUCT_START_RE = re.compile(r'\{\s*"ProductId"\s*:')
CUSTOMER_START_RE = re.compile(r'(\d{1,3})0{10,20}\1([A-Za-z0-9() .\-_\/]+)')
CUSTOMER_PHONE_RE = re.compile(r'\+?\d[\d()\-\s]{8,20}\d')


def _strip_nulls(raw_bytes: bytes) -> str:
    return raw_bytes.replace(b"\x00", b"").decode("latin1", errors="ignore")


def _sanitize_text(value: str) -> str:
    return re.sub(r"[\x00-\x1F\x7F-\x9F]", " ", value)


def _extract_product_chunks(text: str) -> list[str]:
    starts = [match.start() for match in PRODUCT_START_RE.finditer(text)]
    chunks: list[str] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        chunks.append(text[start:end])
    return chunks


def _normalize_lookup_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    normalized = re.sub(r"[^a-z0-9]+", "", normalized.lower())
    return normalized


def _build_produto_lookup(raw_bytes: bytes) -> dict[str, dict]:
    strings = _utf16_printable_strings(raw_bytes, min_len=3)
    lookup: dict[str, dict] = {}

    for index, value in enumerate(strings):
        code = value.strip()
        if not re.fullmatch(r"\d{6}", code):
            continue

        previous_value = strings[index - 1].strip() if index > 0 else ""
        next_value = strings[index + 1].strip() if index + 1 < len(strings) else ""
        if not next_value or re.fullmatch(r"\d{6}", next_value):
            continue

        lookup.setdefault(
            code,
            {
                "raw_group": _sanitize_text(previous_value).strip(),
                "raw_name": _sanitize_text(next_value).strip(),
            },
        )

    return lookup


def _extract_chunk_value(chunk: str, key: str, kind: str = "string") -> str | None:
    if kind == "string":
        match = re.search(rf'"{re.escape(key)}"\s*:\s*"((?:\\.|[^"])*)"', chunk)
        if not match:
            return None
        return json.loads(f'"{_sanitize_text(match.group(1))}"')

    if kind == "number":
        match = re.search(rf'"{re.escape(key)}"\s*:\s*(-?\d+(?:\.\d+)?)', chunk)
        return match.group(1) if match else None

    if kind == "bool":
        match = re.search(rf'"{re.escape(key)}"\s*:\s*(true|false)', chunk)
        return match.group(1) if match else None

    if kind == "nullable_string":
        match = re.search(rf'"{re.escape(key)}"\s*:\s*(null|"((?:\\.|[^"])*)")', chunk)
        if not match or match.group(1) == "null":
            return None
        return json.loads(f'"{_sanitize_text(match.group(2))}"')

    return None


def parse_nex_products(zip_bytes: bytes) -> list[dict]:
    with ZipFile(io.BytesIO(zip_bytes)) as zf:
        raw_text = _strip_nulls(zf.read("catalogo_json.nx1"))
        produto_lookup = _build_produto_lookup(zf.read("Produto.nx1"))

    products: list[dict] = []
    seen_codes: set[str] = set()

    for chunk in _extract_product_chunks(raw_text):
        code = (_extract_chunk_value(chunk, "ProductCode") or "").strip()
        name = (_extract_chunk_value(chunk, "ProductName") or "").strip()
        if not code or not name or code in seen_codes:
            continue

        category = (_extract_chunk_value(chunk, "Category", "nullable_string") or "").strip()
        subcategory = (_extract_chunk_value(chunk, "SubCategory", "nullable_string") or "").strip()
        inactive_value = _extract_chunk_value(chunk, "Inactive", "bool")
        sale_price = _extract_chunk_value(chunk, "SalePrice", "number") or "0"
        current_stock = _extract_chunk_value(chunk, "CurrentStock", "number") or "0"
        legacy_uid = _extract_chunk_value(chunk, "ProductUId") or code
        fallback = produto_lookup.get(code, {})

        if fallback.get("raw_name"):
            name = fallback["raw_name"]

        clean_name = name
        if subcategory and clean_name.upper().startswith(f"{subcategory.upper()} "):
            clean_name = clean_name[len(subcategory) :].strip()

        products.append(
            {
                "legacy_id": legacy_uid,
                "sku": code,
                "name": clean_name or name,
                "collection_name": category,
                "size": subcategory if subcategory in {"PP", "P", "M", "G", "GG", "XG", "U"} else "",
                "color": "",
                "price_cents": money_to_cents(sale_price),
                "stock_quantity": max(int(round(float(current_stock))), 0),
                "active": 0 if inactive_value == "true" else 1,
            }
        )
        seen_codes.add(code)

    return products


def _utf16_printable_strings(raw_bytes: bytes, min_len: int = 3) -> list[str]:
    strings: list[str] = []
    buffer = bytearray()
    index = 0

    while index + 1 < len(raw_bytes):
        low = raw_bytes[index]
        high = raw_bytes[index + 1]
        if high == 0 and 32 <= low <= 126:
            buffer.extend((low, high))
        else:
            if len(buffer) >= min_len * 2:
                strings.append(buffer.decode("utf-16le", errors="ignore"))
            buffer = bytearray()
        index += 2

    if len(buffer) >= min_len * 2:
        strings.append(buffer.decode("utf-16le", errors="ignore"))

    return strings


def _clean_customer_name(raw_name: str) -> str:
    value = _sanitize_text(raw_name)
    if re.fullmatch(r"[A-Z ]+[a-z]", value):
        value = value[:-1]
    value = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", value)
    value = re.sub(r"[^A-Za-z0-9() .\-_\/]", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" -_/")
    value = re.sub(r"[0-9\-_\/]+$", "", value).strip()

    tokens = value.split()
    if tokens and len(tokens[-1]) == 1:
        tokens = tokens[:-1]
    value = " ".join(tokens).strip()
    if not value:
        return ""

    value = value.title()
    value = value.replace("( ", "(").replace(" )", ")")
    return value


def _normalize_customer_phone(raw_value: str) -> str:
    digits = re.sub(r"\D", "", raw_value or "")
    if digits.startswith("55") and len(digits) > 11:
        digits = digits[2:]
    if len(digits) > 11:
        digits = digits[:11]
    if len(digits) < 10 or re.fullmatch(r"\d{1,3}0{8,10}", digits):
        return ""
    return digits


def _format_customer_phone(digits: str) -> str:
    if len(digits) == 11:
        return f"({digits[:2]}) {digits[2:7]}-{digits[7:]}"
    if len(digits) == 10:
        return f"({digits[:2]}) {digits[2:6]}-{digits[6:]}"
    return digits


def _extract_customer_phone(segment_tail: str) -> str:
    scored: dict[str, int] = {}
    for match in CUSTOMER_PHONE_RE.finditer(segment_tail):
        raw_value = match.group(0)
        digits = _normalize_customer_phone(raw_value)
        if not digits:
            continue

        score = 0
        if raw_value.startswith("+55"):
            score += 3
        if "(" in raw_value or "-" in raw_value:
            score += 2
        score += 2 if len(digits) == 11 else 1
        scored[digits] = max(score, scored.get(digits, 0))

    if not scored:
        return ""

    best_digits = sorted(scored.items(), key=lambda item: (-item[1], -len(item[0]), item[0]))[0][0]
    return _format_customer_phone(best_digits)


def _extract_customer_note(segment_tail: str, customer_name: str) -> str:
    return ""


def _customer_name_keys(name: str) -> set[str]:
    base = _normalize_lookup_text(name)
    if not base:
        return set()
    keys = {base}
    if len(base) > 6:
        keys.add(base[:-1])
    if len(base) > 7:
        keys.add(base[:-2])
    return {key for key in keys if key}


def _customer_match(existing_rows: list[dict], imported_name: str, imported_phone: str) -> dict | None:
    phone_key = _normalize_customer_phone(imported_phone)
    if phone_key:
        for row in existing_rows:
            if _normalize_customer_phone(row.get("phone", "")) == phone_key:
                return row

    imported_keys = _customer_name_keys(imported_name)
    if not imported_keys:
        return None

    for row in existing_rows:
        existing_keys = _customer_name_keys(row.get("name", ""))
        if imported_keys & existing_keys:
            return row

        existing_base = _normalize_lookup_text(row.get("name", ""))
        imported_base = _normalize_lookup_text(imported_name)
        if existing_base and imported_base and abs(len(existing_base) - len(imported_base)) <= 2:
            if existing_base.startswith(imported_base) or imported_base.startswith(existing_base):
                return row

    return None


def _merge_customer_notes(*notes: str) -> str:
    merged: list[str] = []
    seen: set[str] = set()
    for note in notes:
        clean_note = re.sub(r"\s+", " ", (note or "").strip())
        if not clean_note:
            continue
        key = clean_note.casefold()
        if key in seen:
            continue
        seen.add(key)
        merged.append(clean_note)
    return " | ".join(merged)


def parse_nex_customers(zip_bytes: bytes) -> list[dict]:
    with ZipFile(io.BytesIO(zip_bytes)) as zf:
        raw_text = _strip_nulls(zf.read("Cliente.nx1"))

    customers: list[dict] = []
    matches = list(CUSTOMER_START_RE.finditer(raw_text))

    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(raw_text)
        segment = raw_text[start:end]
        customer_name = _clean_customer_name(match.group(2))
        if len(customer_name) < 2:
            continue

        tail = _sanitize_text(segment[match.end() - start :])
        phone = _extract_customer_phone(tail)
        note = _extract_customer_note(tail, customer_name)

        customers.append(
            {
                "legacy_id": f"nex-{match.group(1)}",
                "name": customer_name,
                "phone": phone,
                "notes": note,
                "email": "",
            }
        )

    return customers


def parse_nex_users(zip_bytes: bytes) -> list[dict]:
    with ZipFile(io.BytesIO(zip_bytes)) as zf:
        raw_bytes = zf.read("Usuario.nx1")

    strings = _utf16_printable_strings(raw_bytes, min_len=3)
    users: list[dict] = []
    index = 0

    while index + 3 < len(strings):
        username, name, password, email = [item.strip() for item in strings[index : index + 4]]
        if "@" in email and username and name and password and " " in name:
            users.append(
                {
                    "username": username.lower(),
                    "name": name.title() if name.isupper() else name,
                    "password": password,
                    "email": email.lower(),
                }
            )
            index += 4
            continue
        index += 1

    return users


def backup_database() -> Path | None:
    database_path = Path(current_app.config["DATABASE"])
    if not database_path.exists():
        return None

    backup_name = f"{database_path.stem}.backup-{now_iso().replace(':', '').replace('-', '')}.sqlite3"
    backup_path = database_path.with_name(backup_name)
    shutil.copy2(database_path, backup_path)
    return backup_path


def import_nex_products(db: sqlite3.Connection, zip_bytes: bytes, user_id: int, source_name: str) -> dict:
    products = parse_nex_products(zip_bytes)
    users = parse_nex_users(zip_bytes)
    stamp = now_iso()

    inserted = 0
    updated = 0
    stock_adjustments = 0

    for product in products:
        existing = db.execute("SELECT * FROM products WHERE lower(sku) = lower(?)", (product["sku"],)).fetchone()

        if existing is None:
            cursor = db.execute(
                """
                INSERT INTO products
                    (legacy_id, sku, name, collection_name, size, color, price_cents, cost_cents, stock_quantity, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    product["legacy_id"],
                    product["sku"],
                    product["name"],
                    product["collection_name"],
                    product["size"],
                    product["color"],
                    product["price_cents"],
                    product["stock_quantity"],
                    product["active"],
                    stamp,
                    stamp,
                ),
            )
            product_id = cursor.lastrowid
            inserted += 1

            if product["stock_quantity"] > 0:
                db.execute(
                    """
                    INSERT INTO inventory_movements
                        (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                    VALUES (?, 'entry', ?, 0, ?, ?, 'nex-import', ?, ?, ?)
                    """,
                    (
                        product_id,
                        product["stock_quantity"],
                        product["stock_quantity"],
                        f"Importacao inicial do backup {source_name}",
                        source_name,
                        stamp,
                        user_id,
                    ),
                )
                stock_adjustments += 1
            continue

        previous_stock = existing["stock_quantity"]
        new_stock = product["stock_quantity"]
        db.execute(
            """
            UPDATE products
            SET legacy_id = ?,
                name = ?,
                collection_name = ?,
                size = ?,
                color = ?,
                price_cents = ?,
                stock_quantity = ?,
                active = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                product["legacy_id"],
                product["name"],
                product["collection_name"],
                product["size"],
                product["color"],
                product["price_cents"],
                new_stock,
                product["active"],
                stamp,
                existing["id"],
            ),
        )
        updated += 1

        if previous_stock != new_stock:
            db.execute(
                """
                INSERT INTO inventory_movements
                    (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                VALUES (?, 'adjust', ?, ?, ?, ?, 'nex-import', ?, ?, ?)
                """,
                (
                    existing["id"],
                    new_stock - previous_stock,
                    previous_stock,
                    new_stock,
                    f"Ajuste de saldo pela importacao do backup {source_name}",
                    source_name,
                    stamp,
                    user_id,
                ),
            )
            stock_adjustments += 1

    return {
        "products_found": len(products),
        "products_inserted": inserted,
        "products_updated": updated,
        "stock_adjustments": stock_adjustments,
        "users_detected": users,
    }


def import_nex_customers(db: sqlite3.Connection, zip_bytes: bytes, source_name: str) -> dict:
    customers = parse_nex_customers(zip_bytes)
    existing_rows = [dict(row) for row in db.execute("SELECT * FROM customers ORDER BY id").fetchall()]
    stamp = now_iso()

    inserted = 0
    updated = 0
    skipped = 0

    for customer in customers:
        matched = _customer_match(existing_rows, customer["name"], customer["phone"])

        if matched is None:
            cursor = db.execute(
                """
                INSERT INTO customers (legacy_id, name, phone, email, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer["legacy_id"],
                    customer["name"],
                    customer["phone"],
                    customer["email"],
                    customer["notes"],
                    stamp,
                    stamp,
                ),
            )
            inserted += 1
            existing_rows.append(
                {
                    "id": cursor.lastrowid,
                    "legacy_id": customer["legacy_id"],
                    "name": customer["name"],
                    "phone": customer["phone"],
                    "email": customer["email"],
                    "notes": customer["notes"],
                }
            )
            continue

        next_phone = matched.get("phone", "") or ""
        next_notes = matched.get("notes", "") or ""
        changes = False

        imported_phone_key = _normalize_customer_phone(customer["phone"])
        current_phone_key = _normalize_customer_phone(next_phone)
        if imported_phone_key and not current_phone_key:
            next_phone = customer["phone"]
            changes = True
        elif imported_phone_key and current_phone_key and imported_phone_key != current_phone_key:
            alt_phone_note = f"Telefone NEX: {customer['phone']}"
            merged = _merge_customer_notes(next_notes, customer["notes"], alt_phone_note)
            if merged != next_notes:
                next_notes = merged
                changes = True
        else:
            merged = _merge_customer_notes(next_notes, customer["notes"])
            if merged != next_notes:
                next_notes = merged
                changes = True

        if changes:
            db.execute(
                """
                UPDATE customers
                SET phone = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (next_phone, next_notes, stamp, matched["id"]),
            )
            matched["phone"] = next_phone
            matched["notes"] = next_notes
            updated += 1
        else:
            skipped += 1

    return {
        "customers_found": len(customers),
        "customers_inserted": inserted,
        "customers_updated": updated,
        "customers_skipped": skipped,
        "source_name": source_name,
    }
