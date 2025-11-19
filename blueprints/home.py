# blueprints/home.py
from flask import Blueprint, render_template, session, redirect, url_for

home_bp = Blueprint("home", __name__, url_prefix="/home")

@home_bp.route("/", endpoint="index")
def index():
    if "usuario" not in session:
        return redirect(url_for("auth.login"))
    user = session.get("usuario")
    rol = session.get("rol", "user")
    # Render del dashboard (roles muestran tarjetas distintas)
    return render_template("home.html", usuario=user, rol=rol)
