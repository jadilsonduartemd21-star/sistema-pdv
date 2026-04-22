from __future__ import annotations

import json

from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from ..db import get_db
from ..permissions import permission_required
from ..services.legacy import export_backup, import_legacy_backup
from ..services.nex_import import backup_database, import_nex_customers, import_nex_products
from ..utils import now_iso

bp = Blueprint("admin", __name__)


@bp.route("/users", methods=("GET", "POST"))
@permission_required("users")
def users():
    db = get_db()

    if request.method == "POST":
        user_id = request.form.get("user_id")
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip().lower()
        role = request.form.get("role", "seller")
        password = request.form.get("password", "")
        active = 1 if request.form.get("active") == "on" else 0

        if not name or not username:
            flash("Nome e usuario sao obrigatorios.", "error")
            return redirect(url_for("admin.users"))

        duplicate = db.execute(
            "SELECT id FROM users WHERE lower(username) = lower(?) AND (? = '' OR id <> ?)",
            (username, str(user_id or ""), int(user_id or 0)),
        ).fetchone()
        if duplicate:
            flash("Ja existe um usuario com este login.", "error")
            return redirect(url_for("admin.users"))

        if user_id:
            if password:
                db.execute(
                    """
                    UPDATE users
                    SET name = ?, username = ?, role = ?, active = ?, password_hash = ?
                    WHERE id = ?
                    """,
                    (name, username, role, active, generate_password_hash(password), user_id),
                )
            else:
                db.execute(
                    """
                    UPDATE users
                    SET name = ?, username = ?, role = ?, active = ?
                    WHERE id = ?
                    """,
                    (name, username, role, active, user_id),
                )
            flash("Usuario atualizado.", "success")
        else:
            if not password:
                flash("Defina uma senha para o novo usuario.", "error")
                return redirect(url_for("admin.users"))
            db.execute(
                """
                INSERT INTO users (name, username, password_hash, role, active, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, username, generate_password_hash(password), role, active, now_iso()),
            )
            flash("Usuario criado.", "success")

        db.commit()
        return redirect(url_for("admin.users"))

    edit_user = None
    edit_id = request.args.get("edit")
    if edit_id:
        edit_user = db.execute("SELECT * FROM users WHERE id = ?", (edit_id,)).fetchone()

    users_list = db.execute(
        """
        SELECT users.*,
               COALESCE(sales.sales_count, 0) AS sales_count
        FROM users
        LEFT JOIN (
            SELECT created_by, COUNT(*) AS sales_count
            FROM sales
            GROUP BY created_by
        ) AS sales ON sales.created_by = users.id
        ORDER BY users.name
        """
    ).fetchall()

    return render_template("users.html", title="Usuarios", users=users_list, edit_user=edit_user)


@bp.post("/admin/import-legacy")
@permission_required("admin")
def import_legacy():
    file = request.files.get("backup_file")
    if file is None or not file.filename:
        flash("Selecione um arquivo JSON exportado do sistema anterior.", "error")
        return redirect(url_for("admin.users"))

    try:
        payload = json.load(file.stream)
        import_legacy_backup(get_db(), payload, g.user["id"])
    except ValueError as exc:
        get_db().rollback()
        flash(str(exc), "error")
    except json.JSONDecodeError:
        get_db().rollback()
        flash("O arquivo enviado nao e um JSON valido.", "error")
    except Exception as exc:  # pragma: no cover - fallback defensivo
        get_db().rollback()
        flash(f"Nao foi possivel importar o backup: {exc}", "error")
    else:
        flash("Backup legado importado com sucesso. A auditoria de estoque passa a valer a partir desta base inicial.", "success")

    return redirect(url_for("admin.users"))


@bp.post("/admin/import-nex")
@permission_required("admin")
def import_nex():
    file = request.files.get("nex_file")
    if file is None or not file.filename:
        flash("Selecione o arquivo ZIP do backup NEX.", "error")
        return redirect(url_for("admin.users"))

    if not file.filename.lower().endswith(".zip"):
        flash("O backup NEX precisa estar em um arquivo .zip.", "error")
        return redirect(url_for("admin.users"))

    try:
        payload = file.read()
        backup_path = backup_database()
        db = get_db()
        summary = import_nex_products(db, payload, g.user["id"], file.filename)
        customer_summary = import_nex_customers(db, payload, file.filename)
        db.commit()
    except KeyError as exc:
        get_db().rollback()
        flash(f"Backup NEX incompleto: arquivo ausente no ZIP ({exc}).", "error")
    except Exception as exc:  # pragma: no cover - fallback defensivo
        get_db().rollback()
        flash(f"Nao foi possivel importar o backup NEX: {exc}", "error")
    else:
        flash(
            (
                f"Backup NEX importado com sucesso: {summary['products_found']} produtos lidos, "
                f"{summary['products_inserted']} novos, {summary['products_updated']} atualizados e "
                f"{summary['stock_adjustments']} movimentos de estoque gerados."
            ),
            "success",
        )
        flash(
            (
                f"Clientes NEX processados: {customer_summary['customers_found']} lidos, "
                f"{customer_summary['customers_inserted']} novos, "
                f"{customer_summary['customers_updated']} atualizados e "
                f"{customer_summary['customers_skipped']} sem alteracao."
            ),
            "success",
        )
        if backup_path is not None:
            flash(f"Backup de seguranca do banco criado em {backup_path.name}.", "info")
        if summary["users_detected"]:
            usernames = ", ".join(user["username"] for user in summary["users_detected"])
            flash(f"Usuarios detectados no backup NEX: {usernames}. Nao alterei logins automaticamente.", "info")

    return redirect(url_for("admin.users"))


@bp.get("/admin/export")
@permission_required("admin")
def export_data():
    payload = export_backup(get_db())
    body = json.dumps(payload, ensure_ascii=True, indent=2)
    return Response(
        body,
        mimetype="application/json",
        headers={"Content-Disposition": 'attachment; filename="relaxe-backup-modular.json"'},
    )
