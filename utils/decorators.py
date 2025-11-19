# utils/decorators.py
from functools import wraps
from flask import session, redirect, url_for, flash

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "usuario" not in session:
            flash("Inicia sesión para continuar.", "warning")
            return redirect(url_for("auth.login"))
        return fn(*args, **kwargs)
    return wrapper

def role_required(role_name):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "usuario" not in session:
                flash("Inicia sesión para continuar.", "warning")
                return redirect(url_for("auth.login"))
            if session.get("rol") != role_name:
                flash("No tienes permisos para acceder a esta sección.", "danger")
                return redirect(url_for("operations.index"))
            return fn(*args, **kwargs)
        return wrapper
    return deco
