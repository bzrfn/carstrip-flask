# blueprints/info.py
# -*- coding: utf-8 -*-
from flask import Blueprint, render_template

info_bp = Blueprint("info", __name__, url_prefix="")

@info_bp.route("/sobre-nosotros", methods=["GET"])
def sobre_nosotros():
    """
    Página estática: Sobre nosotros
    """
    return render_template("info_about.html")


@info_bp.route("/contacto", methods=["GET"])
def contacto():
    """
    Página estática: Contacto
    """
    return render_template("info_contact.html")


@info_bp.route("/equipo", methods=["GET"])
def equipo():
    """
    Página estática: Nuestro equipo
    """
    return render_template("info_team.html")
