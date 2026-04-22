from __future__ import annotations

from functools import wraps

from flask import abort, g, redirect, request, url_for


ROLE_PERMISSIONS = {
    "seller": {"dashboard", "sales", "customers", "products_view"},
    "manager": {"dashboard", "sales", "customers", "products_view", "products", "inventory", "finance", "reports"},
    "admin": {"dashboard", "sales", "customers", "products_view", "products", "inventory", "finance", "reports", "users", "admin"},
}


def has_permission(user: dict | None, permission: str) -> bool:
    if not user:
        return False
    role = user.get("role")
    return permission in ROLE_PERMISSIONS.get(role, set())


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def permission_required(permission: str):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            if not has_permission(g.user, permission):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator
