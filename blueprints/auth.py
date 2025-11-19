# blueprints/auth.py
from flask import Blueprint, render_template, request, redirect, url_for, session, current_app, flash
from hashlib import sha256
from datetime import datetime

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

def _hash(pwd: str) -> str:
    return sha256(pwd.encode("utf-8")).hexdigest()

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    db = current_app.config["MONGO_DB"]
    users = db["usuarios"]

    if request.method == "POST":
        u = (request.form.get("usuario") or "").strip().lower()
        p = request.form.get("password") or ""
        if not u or not p:
            flash("Usuario y contraseña son obligatorios.", "warning")
            return render_template("auth_login.html", hide_nav=True)

        doc = users.find_one({"usuario": u})
        if not doc:
            flash("Usuario no existe.", "danger")
            return render_template("auth_login.html", hide_nav=True)

        stored = doc.get("password", "")
        ok = (_hash(p) == stored) or (p == stored)  # soporta semilla simple

        if ok:
            session["usuario"] = u
            session["rol"] = doc.get("rol", "user")
            flash("¡Bienvenido!", "success")
            # >>>>>>> clave: redirige al endpoint 'home' <<<<<<<<
            return redirect(url_for("home"))
        else:
            flash("Contraseña incorrecta.", "danger")

    return render_template("auth_login.html", hide_nav=True)

@auth_bp.route("/signup", methods=["GET", "POST"])
def signup():
    db = current_app.config["MONGO_DB"]
    users = db["usuarios"]

    if request.method == "POST":
        u = (request.form.get("usuario") or "").strip().lower()
        p = request.form.get("password") or ""
        rol = (request.form.get("rol") or "user").strip()
        if len(u) < 3 or len(p) < 4:
            flash("Usuario (>=3) y contraseña (>=4).", "warning")
            return render_template("auth_signup.html", hide_nav=True)

        if users.find_one({"usuario": u}):
            flash("Ese usuario ya existe.", "danger")
            return render_template("auth_signup.html", hide_nav=True)

        users.insert_one({
            "usuario": u,
            "password": _hash(p),
            "rol": rol,
            "createdAt": datetime.utcnow()
        })
        flash("Usuario creado. Inicia sesión.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth_signup.html", hide_nav=True)

@auth_bp.route("/logout")
def logout():
    session.clear()
    flash("Sesión cerrada.", "info")
    return redirect(url_for("auth.login"))
