#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
from datetime import datetime
import requests  # para llamar a la API de Brevo
from flask import (
    Flask,
    render_template,
    redirect,
    url_for,
    session,
    request,
    flash,
)
from pymongo import MongoClient, ASCENDING, DESCENDING, errors
from bson.objectid import ObjectId  # 👈 para manejar _id en archivar/desarchivar

# Blueprints
from blueprints.auth import auth_bp
from blueprints.vehicles import vehicles_bp
from blueprints.branches import branches_bp
from blueprints.operations import operations_bp
from blueprints.users import users_bp          # CRUD Usuarios (solo admin)
from blueprints.catalog import catalog_bp      # Catálogo para usuarios

# ---------- App ----------
app = Flask(__name__)
app.config.update(
    SECRET_KEY="dev-secret-change-me",
    MONGO_URI="mongodb://localhost:27017/",
    DB_NAME="carstripDB",
)

# 🔐 CONFIG de correo (Brevo)
app.config["BREVO_API_KEY"] = os.getenv(
    "BREVO_API_KEY",
    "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"
)
app.config["CONTACT_EMAIL"] = os.getenv(
    "CONTACT_EMAIL",
    "bzrfn120fps@gmail.com"
)

# (Definidas por si más adelante reactivas reCAPTCHA,
# pero AHORA NO SE USA ni en backend ni frontend)
app.config["RECAPTCHA_SECRET_KEY"] = os.getenv("RECAPTCHA_SECRET_KEY", "")
app.config["RECAPTCHA_SITE_KEY"] = os.getenv("RECAPTCHA_SITE_KEY", "")

# ---------- Mongo ----------
client = MongoClient(app.config["MONGO_URI"])
db = client[app.config["DB_NAME"]]
app.config["MONGO_DB"] = db


def ensure_indexes():
    """
    Crea índices necesarios para rendimiento y para que los 'hint' no fallen.
    Mongo solo crea si no existen, así que es seguro correrlo en cada arranque.
    """
    try:
        # ---- Usuarios
        db["usuarios"].create_index([("usuario", ASCENDING)], unique=True, name="usuario_1")

        # ---- Vehículos
        db["Vehiculos"].create_index([("placa", ASCENDING)], unique=True, name="placa_1")
        db["Vehiculos"].create_index(
            [("updatedAt", DESCENDING), ("placa", ASCENDING)],
            name="updatedAt_-1_placa_1"
        )
        db["Vehiculos"].create_index(
            [("placa", "text"), ("marca", "text"), ("tipo", "text")],
            name="text_placa_marca_tipo"
        )
        db["Vehiculos"].create_index([("segmento", ASCENDING)], name="segmento_1")
        db["Vehiculos"].create_index([("tipo", ASCENDING)], name="tipo_1")
        db["Vehiculos"].create_index([("combustible", ASCENDING)], name="combustible_1")
        db["Vehiculos"].create_index([("disponible", ASCENDING)], name="disponible_1")
        db["Vehiculos"].create_index([("precio_dia", ASCENDING)], name="precio_dia_1")

        # Catálogo fijo
        db["Vehiculos"].create_index(
            [("fixed_catalog", ASCENDING), ("fixed_order", ASCENDING)],
            name="fixed_1_order_1"
        )

        # ---- Sucursales
        db["sucursales"].create_index([("slug", ASCENDING)], unique=True, name="slug_1")
        db["sucursales"].create_index([("nombre", ASCENDING)], name="nombre_1")

        # ---- Rentas
        db["rentas"].create_index([("fecha", DESCENDING)], name="fecha_-1")
        db["rentas"].create_index([("createdAt", DESCENDING)], name="createdAt_-1_rentas")

        # ---- Info del sitio
        db["site_info"].create_index([("slug", ASCENDING)], unique=True, name="slug_info_1")

        # ---- Mensajes de contacto
        db["contacto_mensajes"].create_index(
            [("created_at", DESCENDING)], name="created_at_-1"
        )

    except errors.PyMongoError as e:
        print(f"[WARN] No se pudieron crear índices: {e}")


ensure_indexes()  # crea índices al iniciar


# ---------- Contenido por defecto de las páginas informativas ----------

DEFAULT_SOBRE_NOSOTROS = {
    "titulo": "Sobre Carstrip",
    "historia": (
        "Carstrip nació como una solución para administrar y rentar vehículos de forma "
        "profesional, clara y 100% digital. Comenzó como un proyecto enfocado a empresas "
        "que necesitaban visibilidad sobre su flota y procesos más ordenados; con el "
        "tiempo evolucionó hacia una plataforma pensada también para usuarios finales "
        "que buscan reservas rápidas y sin complicaciones."
    ),
    "mision": (
        "Ofrecer una experiencia de renta y gestión de vehículos sencilla, transparente y "
        "segura, combinando tecnología moderna con un servicio cercano y confiable."
    ),
    "vision": (
        "Ser la plataforma de referencia en gestión y renta de vehículos en México, "
        "integrando datos, procesos y experiencia de usuario en un solo lugar."
    ),
    "valores": (
        "• Servicio al cliente\n"
        "• Transparencia y honestidad\n"
        "• Innovación continua\n"
        "• Confianza y seguridad\n"
        "• Responsabilidad en el uso de los vehículos"
    ),
}

DEFAULT_EQUIPO = {
    "intro": (
        "Carstrip está impulsado por un equipo pequeño pero apasionado por la tecnología, "
        "los datos y la experiencia del cliente. Cada integrante aporta una pieza clave "
        "para que la plataforma funcione de forma estable, clara y útil para quienes la usan."
    ),
    "miembro1_nombre": "Juan Carlos",
    "miembro1_rol": "Fundador & Arquitecto de Soluciones",
    "miembro1_desc": (
        "Responsable del diseño de la plataforma, la arquitectura de datos y la integración "
        "con otros sistemas. Le apasiona alinear la tecnología con necesidades reales del negocio."
    ),
    "miembro2_nombre": "Brandon",
    "miembro2_rol": "Desarrollador Full Stack",
    "miembro2_desc": (
        "Encargado del desarrollo del backend y frontend, creación de APIs, flujos de renta "
        "y paneles administrativos. Cuida el detalle técnico y la experiencia de uso."
    ),
    "miembro3_nombre": "Carlos",
    "miembro3_rol": "Operaciones & Soporte",
    "miembro3_desc": (
        "Supervisa el día a día de la operación, uso de la plataforma y soporte a usuarios. "
        "Ayuda a traducir problemas de negocio en mejoras concretas del sistema."
    ),
    "miembro4_nombre": "Alejandra",
    "miembro4_rol": "Experiencia de Usuario & Comunicación",
    "miembro4_desc": (
        "Se enfoca en que la comunicación, interfaz y mensajes de la plataforma sean claros "
        "y fáciles de entender. Conecta la propuesta de valor de Carstrip con las personas."
    ),
}

DEFAULT_CONTACTO = {
    "direccion": "Av. Ejemplo 123, Col. Centro, Ciudad de México, CDMX, México",
    "telefono": "+52 (55) 0000 0000",
    "email": "contacto@carstrip.mx",
    "horario": "Lunes a sábado de 9:00 a 19:00 hrs (hora CDMX)",
    "texto_extra": (
        "Si tienes dudas sobre reservas, facturación, integración con tus sistemas o deseas "
        "una demostración personalizada de la plataforma Carstrip, escríbenos y con gusto "
        "nos pondremos en contacto."
    ),
    "mapa_embed": "",
}


def get_site_info(slug: str, defaults: dict) -> dict:
    """Obtiene la info desde Mongo y mezcla con valores por defecto."""
    col = db["site_info"]
    doc = col.find_one({"slug": slug}) or {}
    data = defaults.copy()
    for k, v in doc.items():
        if k not in ("_id", "slug"):
            data[k] = v
    return data


# ---------- Helpers correo ----------

def send_contact_email(nombre: str, email: str, mensaje: str) -> bool:
    """
    Envía correo de contacto usando Brevo (Sendinblue).
    Usa la API key configurada en BREVO_API_KEY.
    """
    api_key = app.config.get("BREVO_API_KEY") or ""
    to_email = app.config.get("CONTACT_EMAIL") or "contacto@carstrip.mx"

    if not api_key:
        print("[WARN] BREVO_API_KEY vacío: no se envía correo.")
        return False

    url = "https://api.brevo.com/v3/smtp/email"
    headers = {
        "accept": "application/json",
        "api-key": api_key,
        "content-type": "application/json",
    }

    subject = f"Nuevo mensaje de contacto - Carstrip ({nombre})"
    html_content = f"""
    <h3>Nuevo mensaje de contacto desde Carstrip</h3>
    <p><strong>Nombre:</strong> {nombre}</p>
    <p><strong>Correo:</strong> {email}</p>
    <p><strong>Mensaje:</strong></p>
    <p>{mensaje}</p>
    """

    payload = {
        "sender": {"name": "Carstrip", "email": to_email},
        "to": [{"email": to_email, "name": "Carstrip contacto"}],
        "replyTo": {"email": email, "name": nombre},
        "subject": subject,
        "htmlContent": html_content,
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        print("[DEBUG] Brevo status:", resp.status_code)
        print("[DEBUG] Brevo resp:", resp.text)
        return 200 <= resp.status_code < 300
    except Exception as e:
        print(f"[ERROR] No se pudo enviar correo con Brevo: {e}")
        return False


# ---------- Blueprints ----------
app.register_blueprint(auth_bp)
app.register_blueprint(vehicles_bp)
app.register_blueprint(branches_bp)
app.register_blueprint(operations_bp)
app.register_blueprint(users_bp)
app.register_blueprint(catalog_bp)  # Catálogo


# ---------- Inyección de contexto ----------
@app.context_processor
def inject_globals():
    """Variables útiles globales en templates."""
    return {
        "now_year": datetime.now().year,
        "ses_usuario": session.get("usuario"),
        "ses_rol": session.get("rol", "user"),
        "recaptcha_site_key": app.config.get("RECAPTCHA_SITE_KEY", ""),
    }


# ---------- Rutas Home ----------
@app.route("/")
def index():
    """Redirige siempre al home (panel)."""
    return redirect(url_for("home"))


@app.route("/home/")
def home():
    """
    Si hay sesión:
      - admin  -> home_admin.html
      - user   -> home_user.html
    Si no hay sesión -> login.
    """
    if not session.get("usuario"):
        return redirect(url_for("auth.login"))

    usuario = session.get("usuario")
    rol = session.get("rol", "user")

    if rol == "admin":
        return render_template("home_admin.html", usuario=usuario, rol=rol)
    else:
        return render_template("home_user.html", usuario=usuario, rol=rol)


# ---------- Rutas informativas (públicas) ----------

@app.route("/sobre-nosotros")
def sobre_nosotros():
    info = get_site_info("sobre_nosotros", DEFAULT_SOBRE_NOSOTROS)
    return render_template("info_sobre_nosotros.html", info=info)


@app.route("/equipo")
def equipo():
    info = get_site_info("equipo", DEFAULT_EQUIPO)
    return render_template("info_equipo.html", info=info)


@app.route("/contacto", methods=["GET", "POST"])
def contacto():
    info = get_site_info("contacto", DEFAULT_CONTACTO)

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        email = request.form.get("email", "").strip()
        mensaje = request.form.get("mensaje", "").strip()

        # 1) Guardar mensaje en Mongo (no bloquea si falla)
        try:
            db["contacto_mensajes"].insert_one(
                {
                    "nombre": nombre,
                    "email": email,
                    "mensaje": mensaje,
                    "created_at": datetime.utcnow(),
                }
            )
        except errors.PyMongoError as e:
            print(f"[ERROR] No se pudo guardar mensaje de contacto: {e}")

        # 2) Enviar correo con Brevo
        enviado_ok = send_contact_email(nombre, email, mensaje)

        if enviado_ok:
            flash("Gracias por contactarnos, en breve te responderemos.", "success")
        else:
            flash(
                "Tu mensaje se guardó correctamente, pero hubo un problema al enviar el correo interno. "
                "Revisaremos los registros.",
                "warning",
            )

        return redirect(url_for("contacto"))

    return render_template("info_contacto.html", info=info)


# ---------- Rutas de edición (solo admin) ----------

@app.route("/admin/info/<slug>/", methods=["GET", "POST"])
def admin_edit_info(slug):
    if session.get("rol") != "admin":
        flash("No tienes permisos para editar esta sección.", "danger")
        return redirect(url_for("home"))

    col = db["site_info"]

    if slug == "sobre_nosotros":
        defaults = DEFAULT_SOBRE_NOSOTROS
        template = "admin_edit_sobre_nosotros.html"
    elif slug == "equipo":
        defaults = DEFAULT_EQUIPO
        template = "admin_edit_equipo.html"
    elif slug == "contacto":
        defaults = DEFAULT_CONTACTO
        template = "admin_edit_contacto.html"
    else:
        flash("Sección desconocida.", "danger")
        return redirect(url_for("home"))

    current = get_site_info(slug, defaults)

    if request.method == "POST":
        update = {}
        for key in defaults.keys():
            update[key] = request.form.get(key, "").strip()
        try:
            col.update_one(
                {"slug": slug},
                {"$set": {"slug": slug, **update}},
                upsert=True,
            )
            flash("Contenido actualizado correctamente.", "success")
        except errors.PyMongoError as e:
            print(f"[ERROR] No se pudo actualizar site_info: {e}")
            flash("Ocurrió un error al guardar los cambios.", "danger")

        route_map = {
            "sobre_nosotros": "sobre_nosotros",
            "equipo": "equipo",
            "contacto": "contacto",
        }
        return redirect(url_for(route_map[slug]))

    return render_template(template, info=current)


# ---------- Panel mensajes contacto (solo admin) ----------

@app.route("/admin/contactos")
def admin_contactos():
    if session.get("rol") != "admin":
        flash("No tienes permisos para ver los mensajes de contacto.", "danger")
        return redirect(url_for("home"))

    mensajes = list(
        db["contacto_mensajes"]
        .find({})
        .sort("created_at", DESCENDING)
    )
    return render_template("admin_contactos.html", mensajes=mensajes)


# ---------- Panel mensajes renta (solo admin) ----------

@app.route("/admin/rentas-mensajes")
def admin_rentas_mensajes():
    if session.get("rol") != "admin":
        flash("No tienes permisos para ver los mensajes de renta.", "danger")
        return redirect(url_for("home"))

    # Paginación
    page = request.args.get("page", 1, type=int)
    per_page = 4

    # Vista (activas / archivadas)
    estado_view = request.args.get("estado", "activos")

    # Filtro base: solo rentas reales del flujo de agendar coche
    filtro_base = {
        "usuario": {"$exists": True, "$ne": ""},
        "email": {"$exists": True, "$ne": ""},
        "placa": {"$exists": True, "$ne": ""},
        "fecha_inicio": {"$exists": True},
        "fecha_fin": {"$exists": True},
    }

    query = filtro_base.copy()
    if estado_view == "archivados":
        query["estado"] = "archivado"
    else:
        query["estado"] = {"$ne": "archivado"}

    total_count = db["rentas"].count_documents(query)
    total_pages = (total_count + per_page - 1) // per_page if total_count > 0 else 1

    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages

    mensajes = list(
        db["rentas"]
        .find(query)
        .sort("createdAt", DESCENDING)
        .skip((page - 1) * per_page)
        .limit(per_page)
    )

    return render_template(
        "admin_rentas.html",
        mensajes=mensajes,
        page=page,
        total_pages=total_pages,
        total_count=total_count,
        estado_view=estado_view,
    )


@app.route("/admin/rentas-archivar/<id>", methods=["POST"])
def admin_rentas_archivar(id):
    if session.get("rol") != "admin":
        flash("No tienes permisos para archivar rentas.", "danger")
        return redirect(url_for("home"))

    page_str = request.form.get("page", "1")
    estado_view = request.form.get("estado", "activos")
    try:
        page = int(page_str)
    except ValueError:
        page = 1

    try:
        db["rentas"].update_one(
            {"_id": ObjectId(id)},
            {"$set": {"estado": "archivado"}}
        )
        flash("Renta archivada correctamente.", "success")
    except Exception as e:
        print(f"[ERROR] No se pudo archivar la renta: {e}")
        flash("Ocurrió un error al archivar la renta.", "danger")

    return redirect(url_for("admin_rentas_mensajes", page=page, estado=estado_view))


@app.route("/admin/rentas-desarchivar/<id>", methods=["POST"])
def admin_rentas_desarchivar(id):
    if session.get("rol") != "admin":
        flash("No tienes permisos para restaurar rentas.", "danger")
        return redirect(url_for("home"))

    page_str = request.form.get("page", "1")
    estado_view = request.form.get("estado", "archivados")
    try:
        page = int(page_str)
    except ValueError:
        page = 1

    try:
        # Al restaurar, la dejamos como pendiente de pago (puedes cambiar el estado que quieras)
        db["rentas"].update_one(
            {"_id": ObjectId(id)},
            {"$set": {"estado": "pendiente_pago"}}
        )
        flash("Renta restaurada correctamente.", "success")
    except Exception as e:
        print(f"[ERROR] No se pudo restaurar la renta: {e}")
        flash("Ocurrió un error al restaurar la renta.", "danger")

    return redirect(url_for("admin_rentas_mensajes", page=page, estado=estado_view))


# ---------- Error handlers ----------
@app.errorhandler(404)
def _404(_e):
    try:
        return render_template("errors/404.html"), 404
    except Exception:
        return ("404 Not Found", 404, {"Content-Type": "text/plain; charset=utf-8"})


@app.errorhandler(500)
def _500(_e):
    try:
        return render_template("errors/500.html"), 500
    except Exception:
        return ("500 Internal Server Error", 500, {"Content-Type": "text/plain; charset=utf-8"})


# ---------- Main ----------
if __name__ == "__main__":
    app.run(debug=True)
