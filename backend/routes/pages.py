from __future__ import annotations

import json

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from ..db import get_db
from ..permissions import has_permission, login_required, permission_required
from ..utils import build_date_filter, make_code, money_to_cents, now_iso, positive_int, today_value

bp = Blueprint("pages", __name__)


def _fetch_products(db):
    return db.execute(
        """
        SELECT *
        FROM products
        WHERE active = 1
        ORDER BY name, collection_name, size
        """
    ).fetchall()


def _fetch_customers(db):
    return db.execute(
        """
        SELECT *
        FROM customers
        ORDER BY name
        """
    ).fetchall()


def _fetch_recent_sales(db, limit: int = 12):
    sales = [
        dict(row)
        for row in db.execute(
            """
            SELECT sales.*, customers.name AS customer_name, users.name AS seller_name
            FROM sales
            LEFT JOIN customers ON customers.id = sales.customer_id
            LEFT JOIN users ON users.id = sales.created_by
            ORDER BY datetime(sale_date) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    ]
    if not sales:
        return []

    sale_ids = [sale["id"] for sale in sales]
    placeholders = ",".join("?" for _ in sale_ids)
    items = db.execute(
        f"""
        SELECT *
        FROM sale_items
        WHERE sale_id IN ({placeholders})
        ORDER BY id
        """,
        sale_ids,
    ).fetchall()

    grouped: dict[int, list[dict]] = {}
    for item in items:
        grouped.setdefault(item["sale_id"], []).append(dict(item))

    for sale in sales:
        sale["items"] = grouped.get(sale["id"], [])

    return sales


def _fetch_finance_lists(db):
    expenses = db.execute(
        """
        SELECT expenses.*, users.name AS user_name
        FROM expenses
        LEFT JOIN users ON users.id = expenses.created_by
        ORDER BY datetime(expense_date) DESC
        LIMIT 20
        """
    ).fetchall()

    debts = db.execute(
        """
        SELECT debts.*, customers.name AS customer_name
        FROM debts
        LEFT JOIN customers ON customers.id = debts.customer_id
        ORDER BY paid ASC, datetime(debt_date) DESC
        LIMIT 30
        """
    ).fetchall()

    receipts = db.execute(
        """
        SELECT receipts.*, customers.name AS customer_name
        FROM receipts
        LEFT JOIN customers ON customers.id = receipts.customer_id
        ORDER BY datetime(receipt_date) DESC
        LIMIT 20
        """
    ).fetchall()

    return expenses, debts, receipts


@bp.route("/")
def home():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(url_for("pages.dashboard"))


@bp.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    period = request.args.get("period", "month")
    start_value = request.args.get("start_date")
    end_value = request.args.get("end_date")

    sales_filter, sales_params, start_date, end_date = build_date_filter("sale_date", period, start_value, end_value)
    receipts_filter, receipts_params, _, _ = build_date_filter("receipt_date", period, start_value, end_value)
    expenses_filter, expenses_params, _, _ = build_date_filter("expense_date", period, start_value, end_value)

    sales_summary = db.execute(
        f"""
        SELECT COUNT(*) AS sales_count,
               COALESCE(SUM(total_cents), 0) AS revenue,
               COALESCE(SUM(cost_cents), 0) AS cost,
               COALESCE(SUM(profit_cents), 0) AS profit
        FROM sales
        WHERE {sales_filter}
        """,
        sales_params,
    ).fetchone()

    cash_sales = db.execute(
        f"""
        SELECT COALESCE(SUM(total_cents), 0)
        FROM sales
        WHERE payment_method <> 'fiado' AND {sales_filter}
        """,
        sales_params,
    ).fetchone()[0]

    receipts_total = db.execute(
        f"SELECT COALESCE(SUM(amount_cents), 0) FROM receipts WHERE {receipts_filter}",
        receipts_params,
    ).fetchone()[0]

    expenses_total = db.execute(
        f"SELECT COALESCE(SUM(amount_cents), 0) FROM expenses WHERE {expenses_filter}",
        expenses_params,
    ).fetchone()[0]

    pending_debts = db.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM debts WHERE paid = 0"
    ).fetchone()[0]

    stock_summary = db.execute(
        """
        SELECT COALESCE(SUM(cost_cents * stock_quantity), 0) AS cost_value,
               COALESCE(SUM(price_cents * stock_quantity), 0) AS retail_value
        FROM products
        WHERE active = 1
        """
    ).fetchone()

    collection_rows = db.execute(
        f"""
        SELECT sale_items.collection_name,
               COALESCE(SUM(sale_items.quantity), 0) AS quantity,
               COALESCE(SUM(sale_items.subtotal_cents), 0) AS revenue,
               COALESCE(SUM(sale_items.profit_total_cents), 0) AS profit
        FROM sale_items
        JOIN sales ON sales.id = sale_items.sale_id
        WHERE {sales_filter}
        GROUP BY sale_items.collection_name
        ORDER BY profit DESC, revenue DESC
        """,
        sales_params,
    ).fetchall()

    low_stock = db.execute(
        """
        SELECT *
        FROM products
        WHERE active = 1 AND stock_quantity <= 3
        ORDER BY stock_quantity ASC, name
        LIMIT 10
        """
    ).fetchall()

    recent_sales = _fetch_recent_sales(db, limit=8)

    filters = {
        "period": period,
        "start_date": start_date.isoformat() if start_date else "",
        "end_date": end_date.isoformat() if end_date else "",
    }

    return render_template(
        "dashboard.html",
        title="Painel",
        summary={
            "sales_count": sales_summary["sales_count"],
            "revenue": sales_summary["revenue"],
            "cost": sales_summary["cost"],
            "profit": sales_summary["profit"],
            "cash_in": cash_sales + receipts_total,
            "expenses": expenses_total,
            "pending_debts": pending_debts,
            "stock_cost": stock_summary["cost_value"],
            "stock_retail": stock_summary["retail_value"],
        },
        filters=filters,
        collection_rows=collection_rows,
        low_stock=low_stock,
        recent_sales=recent_sales,
    )


@bp.route("/products", methods=("GET", "POST"))
@login_required
def products():
    db = get_db()
    can_manage = has_permission(g.user, "products")

    if request.method == "POST":
        if not can_manage:
            return redirect(url_for("pages.products"))

        product_id = request.form.get("product_id")
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        collection_name = request.form.get("collection_name", "").strip()
        size = request.form.get("size", "").strip().upper()
        color = request.form.get("color", "").strip()
        price_cents = money_to_cents(request.form.get("price"))
        cost_cents = money_to_cents(request.form.get("cost"))
        initial_stock = positive_int(request.form.get("initial_stock"))
        created_at = now_iso()

        if not sku or not name:
            flash("SKU e nome sao obrigatorios.", "error")
            return redirect(url_for("pages.products"))

        duplicate = db.execute(
            "SELECT id FROM products WHERE lower(sku) = lower(?) AND (? = '' OR id <> ?)",
            (sku, str(product_id or ""), int(product_id or 0)),
        ).fetchone()
        if duplicate:
            flash("Ja existe um produto com este SKU.", "error")
            return redirect(url_for("pages.products"))

        if product_id:
            db.execute(
                """
                UPDATE products
                SET sku = ?, name = ?, collection_name = ?, size = ?, color = ?, price_cents = ?, cost_cents = ?, updated_at = ?
                WHERE id = ?
                """,
                (sku, name, collection_name, size, color, price_cents, cost_cents, created_at, product_id),
            )
            db.commit()
            flash("Produto atualizado com sucesso.", "success")
        else:
            cursor = db.execute(
                """
                INSERT INTO products
                    (legacy_id, sku, name, collection_name, size, color, price_cents, cost_cents, stock_quantity, active, created_at, updated_at)
                VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (sku, name, collection_name, size, color, price_cents, cost_cents, initial_stock, created_at, created_at),
            )
            product_db_id = cursor.lastrowid
            if initial_stock > 0:
                db.execute(
                    """
                    INSERT INTO inventory_movements
                        (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                    VALUES (?, 'entry', ?, 0, ?, 'Cadastro inicial do produto', 'product', ?, ?, ?)
                    """,
                    (product_db_id, initial_stock, initial_stock, sku, created_at, g.user["id"]),
                )
            db.commit()
            flash("Produto criado com estoque inicial auditado.", "success")

        return redirect(url_for("pages.products"))

    edit_product = None
    edit_id = request.args.get("edit")
    if edit_id:
        edit_product = db.execute("SELECT * FROM products WHERE id = ?", (edit_id,)).fetchone()

    return render_template(
        "products.html",
        title="Produtos",
        can_manage=can_manage,
        products=_fetch_products(db),
        edit_product=edit_product,
    )


@bp.route("/customers", methods=("GET", "POST"))
@login_required
def customers():
    db = get_db()

    if request.method == "POST":
        action = request.form.get("action", "save")
        customer_id = request.form.get("customer_id")

        if action == "delete" and customer_id:
            has_open_debt = db.execute(
                "SELECT 1 FROM debts WHERE customer_id = ? AND paid = 0 LIMIT 1",
                (customer_id,),
            ).fetchone()
            if has_open_debt:
                flash("Nao e possivel remover cliente com debitos pendentes.", "error")
            else:
                db.execute("DELETE FROM customers WHERE id = ?", (customer_id,))
                db.commit()
                flash("Cliente removido.", "info")
            return redirect(url_for("pages.customers"))

        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        notes = request.form.get("notes", "").strip()
        stamp = now_iso()

        if not name:
            flash("Nome do cliente e obrigatorio.", "error")
            return redirect(url_for("pages.customers"))

        if customer_id:
            db.execute(
                """
                UPDATE customers
                SET name = ?, phone = ?, email = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, phone, email, notes, stamp, customer_id),
            )
            flash("Cliente atualizado.", "success")
        else:
            db.execute(
                """
                INSERT INTO customers (legacy_id, name, phone, email, notes, created_at, updated_at)
                VALUES (NULL, ?, ?, ?, ?, ?, ?)
                """,
                (name, phone, email, notes, stamp, stamp),
            )
            flash("Cliente cadastrado.", "success")

        db.commit()
        return redirect(url_for("pages.customers"))

    edit_customer = None
    edit_id = request.args.get("edit")
    if edit_id:
        edit_customer = db.execute("SELECT * FROM customers WHERE id = ?", (edit_id,)).fetchone()

    customers_list = db.execute(
        """
        SELECT customers.*,
               COALESCE(SUM(sales.total_cents), 0) AS revenue_cents,
               COUNT(DISTINCT sales.id) AS sales_count
        FROM customers
        LEFT JOIN sales ON sales.customer_id = customers.id
        GROUP BY customers.id
        ORDER BY customers.name
        """
    ).fetchall()

    return render_template(
        "customers.html",
        title="Clientes",
        customers=customers_list,
        edit_customer=edit_customer,
    )


@bp.route("/sales", methods=("GET", "POST"))
@permission_required("sales")
def sales():
    db = get_db()

    if request.method == "POST":
        sale_date = request.form.get("sale_date") or today_value()
        sale_timestamp = f"{sale_date}T12:00:00"
        payment_method = request.form.get("payment_method", "cash")
        customer_id = request.form.get("customer_id") or None
        cart_raw = request.form.get("cart_json", "[]")

        if payment_method == "fiado" and not customer_id:
            flash("Venda fiado precisa de um cliente vinculado.", "error")
            return redirect(url_for("pages.sales"))

        try:
            cart = json.loads(cart_raw)
        except json.JSONDecodeError:
            cart = []

        if not cart:
            flash("Monte um carrinho antes de concluir a venda.", "error")
            return redirect(url_for("pages.sales"))

        db.execute("BEGIN")

        sale_items = []
        total_cents = 0
        cost_cents = 0
        for entry in cart:
            product_id = int(entry.get("product_id", 0))
            quantity = positive_int(entry.get("quantity"), 0)
            if product_id <= 0 or quantity <= 0:
                continue

            product = db.execute("SELECT * FROM products WHERE id = ? AND active = 1", (product_id,)).fetchone()
            if product is None:
                db.rollback()
                flash("Um dos produtos do carrinho nao existe mais.", "error")
                return redirect(url_for("pages.sales"))
            if product["stock_quantity"] < quantity:
                db.rollback()
                flash(f"Estoque insuficiente para {product['name']} ({product['size']}).", "error")
                return redirect(url_for("pages.sales"))

            subtotal_cents = product["price_cents"] * quantity
            cost_total_cents = product["cost_cents"] * quantity
            sale_items.append((product, quantity, subtotal_cents, cost_total_cents))
            total_cents += subtotal_cents
            cost_cents += cost_total_cents

        if not sale_items:
            db.rollback()
            flash("Carrinho vazio.", "error")
            return redirect(url_for("pages.sales"))

        sale_code = make_code("VND")
        cursor = db.execute(
            """
            INSERT INTO sales
                (code, legacy_id, customer_id, payment_method, total_cents, cost_cents, profit_cents, sale_date, created_by, created_at)
            VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sale_code, customer_id, payment_method, total_cents, cost_cents, total_cents - cost_cents, sale_timestamp, g.user["id"], now_iso()),
        )
        sale_id = cursor.lastrowid

        for product, quantity, subtotal_cents, cost_total_cents in sale_items:
            db.execute(
                """
                INSERT INTO sale_items
                    (sale_id, product_id, product_name, sku, collection_name, size, color, quantity, unit_price_cents, unit_cost_cents, subtotal_cents, cost_total_cents, profit_total_cents)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sale_id,
                    product["id"],
                    product["name"],
                    product["sku"],
                    product["collection_name"],
                    product["size"],
                    product["color"],
                    quantity,
                    product["price_cents"],
                    product["cost_cents"],
                    subtotal_cents,
                    cost_total_cents,
                    subtotal_cents - cost_total_cents,
                ),
            )

            previous_stock = product["stock_quantity"]
            new_stock = previous_stock - quantity
            db.execute(
                "UPDATE products SET stock_quantity = ?, updated_at = ? WHERE id = ?",
                (new_stock, now_iso(), product["id"]),
            )
            db.execute(
                """
                INSERT INTO inventory_movements
                    (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
                VALUES (?, 'exit', ?, ?, ?, ?, 'sale', ?, ?, ?)
                """,
                (product["id"], -quantity, previous_stock, new_stock, f"Saida pela venda {sale_code}", sale_code, sale_timestamp, g.user["id"]),
            )

        if payment_method == "fiado":
            db.execute(
                """
                INSERT INTO debts
                    (legacy_id, sale_id, code, customer_id, description, amount_cents, debt_date, paid, paid_date, received_method, created_by, created_at)
                VALUES (NULL, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, ?, ?)
                """,
                (sale_id, make_code("DBT"), customer_id, f"Venda fiado {sale_code}", total_cents, sale_timestamp, g.user["id"], now_iso()),
            )

        db.commit()
        flash("Venda registrada com lucro e movimentacoes de estoque auditadas.", "success")
        return redirect(url_for("pages.sales"))

    products_list = _fetch_products(db)
    customers_list = _fetch_customers(db)
    recent_sales = _fetch_recent_sales(db, limit=15)

    return render_template(
        "sales.html",
        title="PDV",
        products=products_list,
        customers=customers_list,
        recent_sales=recent_sales,
        today=today_value(),
        products_json=[
            {
                "id": row["id"],
                "sku": row["sku"],
                "name": row["name"],
                "collection_name": row["collection_name"],
                "size": row["size"],
                "color": row["color"],
                "price_cents": row["price_cents"],
                "cost_cents": row["cost_cents"],
                "stock_quantity": row["stock_quantity"],
            }
            for row in products_list
        ],
    )


@bp.route("/inventory", methods=("GET", "POST"))
@permission_required("inventory")
def inventory():
    db = get_db()

    if request.method == "POST":
        product_id = int(request.form.get("product_id", "0"))
        movement_type = request.form.get("movement_type", "entry")
        quantity = positive_int(request.form.get("quantity"), 0)
        reason = request.form.get("reason", "").strip() or "Movimentacao manual"
        movement_date = f"{(request.form.get('movement_date') or today_value())}T12:00:00"

        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if product is None:
            flash("Produto invalido.", "error")
            return redirect(url_for("pages.inventory"))

        previous_stock = product["stock_quantity"]
        if movement_type == "entry":
            delta = quantity
            new_stock = previous_stock + quantity
        elif movement_type == "exit":
            delta = -quantity
            new_stock = previous_stock - quantity
        else:
            delta = quantity - previous_stock
            new_stock = quantity

        if new_stock < 0:
            flash("A movimentacao deixaria o estoque negativo.", "error")
            return redirect(url_for("pages.inventory"))

        if delta == 0:
            flash("Nenhuma alteracao de estoque foi aplicada.", "info")
            return redirect(url_for("pages.inventory"))

        db.execute("BEGIN")
        db.execute(
            "UPDATE products SET stock_quantity = ?, updated_at = ? WHERE id = ?",
            (new_stock, now_iso(), product_id),
        )
        db.execute(
            """
            INSERT INTO inventory_movements
                (product_id, movement_type, quantity_delta, previous_stock, new_stock, reason, reference_type, reference_code, movement_date, created_by)
            VALUES (?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)
            """,
            (product_id, movement_type, delta, previous_stock, new_stock, reason, product["sku"], movement_date, g.user["id"]),
        )
        db.commit()
        flash("Movimentacao registrada na auditoria de estoque.", "success")
        return redirect(url_for("pages.inventory"))

    products_list = _fetch_products(db)
    movements = db.execute(
        """
        SELECT inventory_movements.*, products.name AS product_name, products.sku, products.size, users.name AS user_name
        FROM inventory_movements
        JOIN products ON products.id = inventory_movements.product_id
        LEFT JOIN users ON users.id = inventory_movements.created_by
        ORDER BY datetime(movement_date) DESC, inventory_movements.id DESC
        LIMIT 60
        """
    ).fetchall()

    return render_template(
        "inventory.html",
        title="Estoque",
        products=products_list,
        movements=movements,
        today=today_value(),
    )


@bp.route("/finance")
@permission_required("finance")
def finance():
    db = get_db()

    summary = db.execute(
        """
        SELECT
            COALESCE((SELECT SUM(total_cents) FROM sales WHERE payment_method <> 'fiado'), 0) AS cash_sales,
            COALESCE((SELECT SUM(amount_cents) FROM receipts), 0) AS receipts_total,
            COALESCE((SELECT SUM(amount_cents) FROM expenses), 0) AS expenses_total,
            COALESCE((SELECT SUM(amount_cents) FROM debts WHERE paid = 0), 0) AS pending_debts
        """
    ).fetchone()
    expenses, debts, receipts = _fetch_finance_lists(db)

    return render_template(
        "finance.html",
        title="Financeiro",
        summary=summary,
        expenses=expenses,
        debts=debts,
        receipts=receipts,
        customers=_fetch_customers(db),
        today=today_value(),
    )


@bp.post("/finance/expenses")
@permission_required("finance")
def add_expense():
    db = get_db()
    description = request.form.get("description", "").strip()
    category = request.form.get("category", "").strip()
    amount_cents = money_to_cents(request.form.get("amount"))
    expense_date = f"{(request.form.get('expense_date') or today_value())}T12:00:00"

    if not description or amount_cents <= 0:
        flash("Informe descricao e valor valido para a saida.", "error")
        return redirect(url_for("pages.finance"))

    db.execute(
        """
        INSERT INTO expenses (description, category, amount_cents, expense_date, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (description, category, amount_cents, expense_date, g.user["id"], now_iso()),
    )
    db.commit()
    flash("Saida financeira registrada.", "success")
    return redirect(url_for("pages.finance"))


@bp.post("/finance/debts")
@permission_required("finance")
def add_debt():
    db = get_db()
    customer_id = request.form.get("customer_id") or None
    description = request.form.get("description", "").strip()
    amount_cents = money_to_cents(request.form.get("amount"))
    debt_date = f"{(request.form.get('debt_date') or today_value())}T12:00:00"

    if not description or amount_cents <= 0:
        flash("Informe descricao e valor valido para o debito.", "error")
        return redirect(url_for("pages.finance"))

    db.execute(
        """
        INSERT INTO debts
            (legacy_id, sale_id, code, customer_id, description, amount_cents, debt_date, paid, paid_date, received_method, created_by, created_at)
        VALUES (NULL, NULL, ?, ?, ?, ?, ?, 0, NULL, NULL, ?, ?)
        """,
        (make_code("DBT"), customer_id, description, amount_cents, debt_date, g.user["id"], now_iso()),
    )
    db.commit()
    flash("Debito manual registrado.", "success")
    return redirect(url_for("pages.finance"))


@bp.post("/finance/debts/<int:debt_id>/receive")
@permission_required("finance")
def receive_debt(debt_id: int):
    db = get_db()
    debt = db.execute("SELECT * FROM debts WHERE id = ?", (debt_id,)).fetchone()
    if debt is None or debt["paid"]:
        flash("Este debito nao pode ser recebido.", "error")
        return redirect(url_for("pages.finance"))

    receipt_date = f"{(request.form.get('receipt_date') or today_value())}T12:00:00"
    payment_method = request.form.get("payment_method", "cash")

    db.execute("BEGIN")
    db.execute(
        "UPDATE debts SET paid = 1, paid_date = ?, received_method = ? WHERE id = ?",
        (receipt_date, payment_method, debt_id),
    )
    db.execute(
        """
        INSERT INTO receipts
            (legacy_id, debt_id, customer_id, description, amount_cents, payment_method, receipt_date, source, created_by, created_at)
        VALUES (NULL, ?, ?, ?, ?, ?, ?, 'debt', ?, ?)
        """,
        (debt_id, debt["customer_id"], f"Recebimento {debt['description']}", debt["amount_cents"], payment_method, receipt_date, g.user["id"], now_iso()),
    )
    db.commit()
    flash("Recebimento registrado no caixa.", "success")
    return redirect(url_for("pages.finance"))


@bp.post("/finance/debts/<int:debt_id>/delete")
@permission_required("finance")
def delete_debt(debt_id: int):
    db = get_db()
    db.execute("DELETE FROM receipts WHERE debt_id = ?", (debt_id,))
    db.execute("DELETE FROM debts WHERE id = ?", (debt_id,))
    db.commit()
    flash("Debito removido.", "info")
    return redirect(url_for("pages.finance"))
