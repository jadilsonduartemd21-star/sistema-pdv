from __future__ import annotations

from flask import g, session

from .db import get_db


def serialize_user(row) -> dict | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "username": row["username"],
        "role": row["role"],
        "active": bool(row["active"]),
    }


def init_app(app) -> None:
    @app.before_request
    def load_logged_in_user() -> None:
        user_id = session.get("user_id")
        if user_id is None:
            g.user = None
            return

        row = get_db().execute(
            "SELECT id, name, username, role, active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()

        if row is None or not row["active"]:
            session.clear()
            g.user = None
            return

        g.user = serialize_user(row)
