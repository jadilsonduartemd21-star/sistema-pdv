from __future__ import annotations

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from ..db import get_db

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=("GET", "POST"))
def login():
    if session.get("user_id"):
        return redirect(url_for("pages.dashboard"))

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")

        row = get_db().execute(
            "SELECT * FROM users WHERE lower(username) = ?",
            (username,),
        ).fetchone()

        if row is None or not check_password_hash(row["password_hash"], password):
            flash("Usuario ou senha invalidos.", "error")
        elif not row["active"]:
            flash("Este usuario esta desativado.", "error")
        else:
            session.clear()
            session["user_id"] = row["id"]
            flash(f"Bem-vindo, {row['name']}!", "success")
            next_url = request.args.get("next")
            return redirect(next_url or url_for("pages.dashboard"))

    return render_template("login.html", title="Entrar")


@bp.post("/logout")
def logout():
    session.clear()
    flash("Sessao encerrada.", "info")
    return redirect(url_for("auth.login"))
