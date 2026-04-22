from __future__ import annotations

import os
from pathlib import Path

from flask import Flask, g, redirect, render_template, url_for

from .auth import init_app as init_auth
from .db import init_app as init_db_app, init_db
from .permissions import has_permission
from .routes.admin import bp as admin_bp
from .routes.auth import bp as auth_bp
from .routes.pages import bp as pages_bp


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(
        __name__,
        static_folder="static",
        template_folder="templates",
    )

    root_dir = Path(app.root_path).parent
    default_db = str(root_dir / "data" / "pdv.sqlite3")
    app.config.from_mapping(
        APP_TITLE="RELAXE PDV Modular",
        DATABASE=os.environ.get("PDV_DATABASE", default_db),
        SECRET_KEY=os.environ.get("PDV_SECRET_KEY", "relaxe-dev-secret"),
        LEGACY_HTML_GLOB="relaxe-pdv*.html",
    )

    if test_config:
        app.config.update(test_config)

    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    init_db_app(app)
    init_auth(app)

    with app.app_context():
        init_db()

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(admin_bp)

    @app.context_processor
    def inject_globals() -> dict:
        return {
            "app_title": app.config["APP_TITLE"],
            "current_user": getattr(g, "user", None),
            "can": lambda permission: has_permission(getattr(g, "user", None), permission),
        }

    @app.template_filter("money")
    def money_filter(value: int | None) -> str:
        cents = int(value or 0)
        return f"R$ {cents / 100:.2f}".replace(".", ",")

    @app.template_filter("datetime_br")
    def datetime_filter(value: str | None) -> str:
        if not value:
            return "-"
        text = value.replace("T", " ")
        if len(text) >= 16:
            return f"{text[8:10]}/{text[5:7]}/{text[:4]} {text[11:16]}"
        return text

    @app.template_filter("date_br")
    def date_filter(value: str | None) -> str:
        if not value:
            return "-"
        text = value[:10]
        if len(text) == 10:
            return f"{text[8:10]}/{text[5:7]}/{text[:4]}"
        return text

    @app.errorhandler(403)
    def forbidden(_: Exception):
        if getattr(g, "user", None) is None:
            return redirect(url_for("auth.login"))
        return render_template("error.html", title="Acesso negado", message="Seu perfil nao tem permissao para acessar esta area."), 403

    @app.errorhandler(404)
    def not_found(_: Exception):
        return render_template("error.html", title="Nao encontrado", message="A pagina solicitada nao existe."), 404

    return app
