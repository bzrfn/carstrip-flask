# blueprints/catalog.py
# -*- coding: utf-8 -*-
import smtplib
from datetime import datetime

from flask import (
    Blueprint,
    render_template,
    request,
    current_app,
    abort,
    flash,
    redirect,
    url_for,
    session,
)
from bson import ObjectId
from pymongo import ASCENDING, DESCENDING
from utils.decorators import login_required, role_required

# ======= NUEVOS IMPORTS PARA LABORATORIO DE PRECIOS =======
import numpy as np
import pandas as pd

import plotly.express as px
import plotly.graph_objects as go
import plotly.io as pio

from sklearn.model_selection import train_test_split
from sklearn.preprocessing import PolynomialFeatures
from sklearn.pipeline import make_pipeline
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score
from sklearn.inspection import permutation_importance
# ==========================================================

# 🔹 NUEVO: para usar Brevo aquí también
import requests

catalog_bp = Blueprint("catalog", __name__, url_prefix="/catalog")


def _db():
    return current_app.config["MONGO_DB"]


# ========= FILTROS CATÁLOGO =========

def _filters_from_args():
    q = (request.args.get("q") or "").strip()
    seg = (request.args.get("seg") or "").strip()
    tipo = (request.args.get("tipo") or "").strip()
    comb = (request.args.get("comb") or "").strip()
    return q, seg, tipo, comb


def _mongo_filter(q, seg, tipo, comb):
    """
    Filtro del catálogo:
      - Siempre filtra por fixed_catalog=True (nuestros 60 fijos).
      - Solo vehículos activos en catálogo (catalog_activo=True).
      - Aplica filtros opcionales.
    """
    must = [
        {"fixed_catalog": True},
        {"catalog_activo": True},
    ]

    if q:
        must.append(
            {
                "$or": [
                    {"placa": {"$regex": q, "$options": "i"}},
                    {"marca": {"$regex": q, "$options": "i"}},
                    {"tipo": {"$regex": q, "$options": "i"}},
                    {"color": {"$regex": q, "$options": "i"}},
                ]
            }
        )
    if seg:
        must.append({"segmento": seg})
    if tipo:
        must.append({"tipo": tipo})
    if comb:
        must.append({"combustible": comb})

    return {"$and": must} if must else {}


def _ensure_fixed_catalog(col, target=60):
    """
    Si aún no hay vehículos marcados como fixed_catalog=True,
    selecciona hasta 'target' vehículos de la colección y los congela
    como catálogo fijo, asignando fixed_order e _img (1.jpg..60.jpg).
    """
    total_fixed = col.count_documents({"fixed_catalog": True})
    if total_fixed >= target:
        return

    docs = list(
        col.find(
            {},
            {
                "_id": 1,
                "placa": 1,
                "marca": 1,
                "tipo": 1,
                "segmento": 1,
                "combustible": 1,
                "modelo": 1,
                "updatedAt": 1,
            },
        )
        .sort([("updatedAt", DESCENDING), ("_id", DESCENDING)])
        .limit(target)
    )

    if not docs:
        return

    for i, d in enumerate(docs, start=1):
        img_name = f"{i}.jpg"  # static/img/vehicles/1.jpg ... 60.jpg
        col.update_one(
            {"_id": d["_id"]},
            {
                "$set": {
                    "fixed_catalog": True,
                    "fixed_order": i,
                    "_img": img_name,
                    "catalog_activo": True,
                }
            },
        )
        print(
            f"[CATALOG] #{i:02d} -> {img_name} | "
            f"{d.get('marca','?')} {d.get('tipo','?')} ({d.get('placa','?')})"
        )


# ========= VALIDACIONES TARJETA =========

def _luhn_valid(card_number: str) -> bool:
    """
    Valida número de tarjeta con algoritmo de Luhn.
    """
    digits = "".join(ch for ch in card_number if ch.isdigit())
    if not digits or len(digits) < 13 or len(digits) > 19:
        return False

    total = 0
    reverse_digits = digits[::-1]
    for i, ch in enumerate(reverse_digits):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _validate_card_data(num, name, exp, cvv):
    """
    Valida datos básicos de tarjeta.
    """
    num = (num or "").replace(" ", "")
    name = (name or "").strip()
    exp = (exp or "").strip()
    cvv = (cvv or "").strip()

    if not num or not _luhn_valid(num):
        return False, "Número de tarjeta inválido."

    if not name:
        return False, "El nombre del titular es obligatorio."

    # Expiración MM/YY
    try:
        mm, yy = exp.split("/")
        mm = int(mm)
        yy = int("20" + yy) if len(yy) == 2 else int(yy)
        if not (1 <= mm <= 12):
            raise ValueError()
    except Exception:
        return False, "Fecha de expiración inválida. Usa formato MM/YY."

    now = datetime.utcnow()
    if yy < now.year or (yy == now.year and mm < now.month):
        return False, "La tarjeta está vencida."

    if not cvv.isdigit() or len(cvv) not in (3, 4):
        return False, "CVV inválido."

    return True, None


# ========= EMAIL =========

def _send_rent_email(to_email: str, renta: dict, vehiculo: dict):
    """
    Envía un correo simple de confirmación de renta via SMTP clásico (si está configurado).
    """
    to_email = (to_email or "").strip()
    if not to_email:
        return

    cfg = current_app.config
    server = cfg.get("MAIL_SERVER")
    sender = cfg.get("MAIL_SENDER") or cfg.get("MAIL_USERNAME")
    port = cfg.get("MAIL_PORT", 587)

    if not server or not sender:
        current_app.logger.warning(
            "MAIL_SERVER o MAIL_SENDER no configurados; no se envía correo vía SMTP."
        )
        return

    subject = "Confirmación de renta · Carstrip"
    fi = renta.get("fecha_inicio")
    ff = renta.get("fecha_fin")

    fi_str = fi.strftime("%Y-%m-%d") if isinstance(fi, datetime) else str(fi)
    ff_str = ff.strftime("%Y-%m-%d") if isinstance(ff, datetime) else str(ff)

    body = (
        f"Hola,\n\n"
        f"Tu renta ha sido registrada en Carstrip.\n\n"
        f"Vehículo: {vehiculo.get('marca','')} {vehiculo.get('tipo','')}\n"
        f"Placa: {vehiculo.get('placa','')}\n"
        f"Sucursal: {vehiculo.get('sucursal_slug','')}\n\n"
        f"Fechas: {fi_str} al {ff_str}\n"
        f"Días: {renta.get('dias')}\n"
        f"Total: ${renta.get('total', 0):.2f} MXN\n"
        f"Método de pago: {renta.get('metodo_pago')}\n"
        f"Estado: {renta.get('estado')}\n\n"
        f"Gracias por usar Carstrip."
    )

    msg = (
        f"From: {sender}\r\n"
        f"To: {to_email}\r\n"
        f"Subject: {subject}\r\n"
        f"Content-Type: text/plain; charset=utf-8\r\n"
        f"\r\n"
        f"{body}"
    )

    try:
        with smtplib.SMTP(server, port) as smtp:
            if cfg.get("MAIL_USE_TLS", True):
                smtp.starttls()
            user = cfg.get("MAIL_USERNAME")
            password = cfg.get("MAIL_PASSWORD")
            if user and password:
                smtp.login(user, password)
            smtp.sendmail(sender, [to_email], msg.encode("utf-8"))
        current_app.logger.info(f"Correo de renta enviado (SMTP) a {to_email}")
    except Exception as e:
        current_app.logger.error(f"Error enviando correo de renta (SMTP): {e}")
        try:
            flash("La renta se registró, pero hubo un problema enviando el correo.", "warning")
        except Exception:
            pass


# 🔹 NUEVO: correo de confirmación usando Brevo (misma API que contacto)

def _send_rent_email_brevo(to_email: str, renta: dict, vehiculo: dict):
    """
    Envía un correo HTML de confirmación de renta usando la API de Brevo.
    No rompe nada de la configuración anterior: si no hay API Key, solo loggea.
    """
    to_email = (to_email or "").strip()
    if not to_email:
        return

    cfg = current_app.config
    api_key = cfg.get("BREVO_API_KEY") or ""
    if not api_key:
        current_app.logger.warning("BREVO_API_KEY vacío; no se envía correo de renta (Brevo).")
        return

    sender_email = cfg.get("CONTACT_EMAIL") or "contacto@carstrip.mx"

    url = "https://api.brevo.com/v3/smtp/email"
    headers = {
        "accept": "application/json",
        "api-key": api_key,
        "content-type": "application/json",
    }

    fi = renta.get("fecha_inicio")
    ff = renta.get("fecha_fin")
    fi_str = fi.strftime("%Y-%m-%d") if isinstance(fi, datetime) else str(fi)
    ff_str = ff.strftime("%Y-%m-%d") if isinstance(ff, datetime) else str(ff)

    subject = "Confirmación de tu renta · Carstrip"

    html_content = f"""
    <h2>Confirmación de renta</h2>
    <p>Hola,</p>
    <p>Hemos registrado tu renta en <strong>Carstrip</strong>.</p>
    <h3>Detalles de la renta</h3>
    <ul>
      <li><strong>Vehículo:</strong> {vehiculo.get('marca','')} {vehiculo.get('tipo','')}</li>
      <li><strong>Placa:</strong> {vehiculo.get('placa','')}</li>
      <li><strong>Sucursal:</strong> {vehiculo.get('sucursal_slug','')}</li>
      <li><strong>Fecha de inicio:</strong> {fi_str}</li>
      <li><strong>Fecha de fin:</strong> {ff_str}</li>
      <li><strong>Días:</strong> {renta.get('dias')}</li>
      <li><strong>Total:</strong> ${renta.get('total', 0):.2f} MXN</li>
      <li><strong>Método de pago:</strong> {renta.get('metodo_pago')}</li>
      <li><strong>Estado:</strong> {renta.get('estado')}</li>
    </ul>
    <p>Si tienes alguna duda o necesitas modificar tu reserva, responde a este correo.</p>
    <p>Gracias por confiar en Carstrip.</p>
    """

    payload = {
        "sender": {
            "name": "Carstrip",
            "email": sender_email,
        },
        "to": [
            {"email": to_email},
        ],
        "subject": subject,
        "htmlContent": html_content,
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=10)
        current_app.logger.info(
            f"[Brevo] Correo de renta a {to_email} status={resp.status_code} body={resp.text}"
        )
    except Exception as e:
        current_app.logger.error(f"Error enviando correo de renta (Brevo): {e}")
        try:
            flash(
                "Tu renta se registró correctamente, pero hubo un problema al enviar el correo de confirmación.",
                "warning",
            )
        except Exception:
            pass


# ========= CATÁLOGO PÚBLICO =========

@catalog_bp.route("/", methods=["GET"])
def index():
    """
    Catálogo con memoria de:
      - página
      - filtros (q, seg, tipo, comb)

    Comportamiento:
      - /catalog?reset=1  -> limpia todo (sesión + filtros).
      - Si la URL trae parámetros (q, seg, tipo, comb, page), SE USAN tal cual
        (aunque vengan vacíos) para permitir limpiar filtros.
      - Si la URL NO trae parámetros, se usa el último estado guardado en sesión.
    """
    db = _db()
    col = db["Vehiculos"]

    _ensure_fixed_catalog(col, target=60)

    # Distincts para filtros (solo catálogo fijo y activo)
    try:
        base_filter_fixed = {"fixed_catalog": True, "catalog_activo": True}
        segmentos = sorted(
            [s for s in col.distinct("segmento", base_filter_fixed) if s], key=str
        )
        tipos = sorted(
            [t for t in col.distinct("tipo", base_filter_fixed) if t], key=str
        )
        combustibles = sorted(
            [c for c in col.distinct("combustible", base_filter_fixed) if c], key=str
        )
    except Exception:
        segmentos, tipos, combustibles = [], [], []

    # Estado previo guardado en sesión
    last_state = session.get("catalog_last_state") or {}

    reset = (request.args.get("reset") or "").strip()

    if reset == "1":
        # Limpiar todo
        q = seg = tipo = comb = ""
        page = 1
        session.pop("catalog_last_state", None)
    else:
        # ¿La URL trae parámetros de filtros/paginación?
        has_params = any(
            key in request.args
            for key in ("q", "seg", "tipo", "comb", "page")
        )

        if has_params:
            # Usar SIEMPRE lo que venga en la URL (aunque esté vacío),
            # para permitir limpiar filtros.
            q = (request.args.get("q") or "").strip()
            seg = (request.args.get("seg") or "").strip()
            tipo = (request.args.get("tipo") or "").strip()
            comb = (request.args.get("comb") or "").strip()
            try:
                page = int(request.args.get("page", 1) or 1)
            except Exception:
                page = 1
        else:
            # Sin parámetros -> usar lo último de la sesión
            q = last_state.get("q", "")
            seg = last_state.get("seg", "")
            tipo = last_state.get("tipo", "")
            comb = last_state.get("comb", "")
            try:
                page = int(last_state.get("page", 1) or 1)
            except Exception:
                page = 1

    per_page = 12

    filtro = _mongo_filter(q, seg, tipo, comb)
    total = col.count_documents(filtro)
    rows = (
        col.find(filtro)
        .sort([("fixed_order", ASCENDING)])
        .skip((page - 1) * per_page)
        .limit(per_page)
    )
    rows = list(rows)
    pages = (total + per_page - 1) // per_page if total else 1

    # Ajustar si por filtros la página actual se queda fuera de rango
    if page > pages and pages > 0:
        page = pages
        rows = (
            col.find(filtro)
            .sort([("fixed_order", ASCENDING)])
            .skip((page - 1) * per_page)
            .limit(per_page)
        )
        rows = list(rows)

    # Guardar estado actual en sesión
    session["catalog_last_state"] = {
        "q": q,
        "seg": seg,
        "tipo": tipo,
        "comb": comb,
        "page": page,
    }

    return render_template(
        "catalog_index.html",
        rows=rows,
        total=total,
        page=page,
        pages=pages or 1,
        q=q,
        seg=seg,
        tipo=tipo,
        comb=comb,
        segmentos=segmentos,
        tipos=tipos,
        combustibles=combustibles,
    )


@catalog_bp.route("/detail/<vid>", methods=["GET"])
def detail(vid):
    """
    Vista detalle:
      - Puede venir desde el catálogo (page, filtros)
      - O desde el chatbot (from_chatbot=1 o src=chatbot)
      - O desde el mapa de sucursales (from_map=1 o src=map/mapa)
      - O desde la lista de vehículos de una sucursal (back_to=URL)
      - Usa esos parámetros para armar el botón "Volver".
    """
    db = _db()
    col = db["Vehiculos"]
    try:
        v = col.find_one({"_id": ObjectId(vid), "fixed_catalog": True})
    except Exception:
        v = None
    if not v:
        abort(404)

    sucursal = None
    slug = v.get("sucursal_slug")
    if slug:
        sucursal = db["sucursales"].find_one({"slug": slug}, {"_id": 0, "nombre": 1})

    es_admin = session.get("rol") == "admin"

    # Parámetros de regreso catálogo
    page = (request.args.get("page") or "").strip()
    q, seg, tipo, comb = _filters_from_args()

    # Soportar tanto from_chatbot como src=chatbot por compatibilidad
    raw_from_chat = (request.args.get("from_chatbot") or "").strip().lower()
    raw_src = (request.args.get("src") or "").strip().lower()
    from_chatbot = (
        raw_from_chat in ("1", "true", "t", "yes", "y", "chatbot")
        or raw_src == "chatbot"
    )

    # Detectar si viene desde el mapa de sucursales
    raw_from_map = (request.args.get("from_map") or "").strip().lower()
    from_map = (
        raw_from_map in ("1", "true", "t", "yes", "y", "map", "mapa")
        or raw_src in ("map", "mapa", "branches", "sucursales")
    )

    # NUEVO: si viene un back_to, respetarlo SIEMPRE (vehículos de la sucursal)
    back_to_param = (request.args.get("back_to") or "").strip()

    if back_to_param:
        # Caso: ver mapa → ver vehículos de esta sucursal → detalle
        # Queremos regresar a ESA lista concreta
        back_url = back_to_param
        back_label = "Volver a los vehículos de esta sucursal"
    elif es_admin and from_map:
        back_url = url_for("branches.map_view")
        back_label = "Volver al mapa"
    elif from_chatbot:
        back_url = url_for("catalog.chatbot")
        back_label = "Volver al asesor"
    else:
        back_url = url_for(
            "catalog.index",
            page=page or None,
            q=q or None,
            seg=seg or None,
            tipo=tipo or None,
            comb=comb or None,
        )
        back_label = "Volver al catálogo"

    return render_template(
        "catalog_detail.html",
        v=v,
        sucursal=sucursal,
        es_admin=es_admin,
        page=page,
        q=q,
        seg=seg,
        tipo=tipo,
        comb=comb,
        from_chatbot=from_chatbot,
        from_map=from_map,
        back_url=back_url,
        back_label=back_label,
    )


# ========= FLUJO DE RENTA (USUARIO) =========

@catalog_bp.route("/rent/<vid>", methods=["GET", "POST"])
@login_required
def rent_vehicle(vid):
    if session.get("rol") == "admin":
        flash("Los administradores no pueden generar rentas.", "warning")
        return redirect(url_for("catalog.detail", vid=vid))

    db = _db()
    col = db["Vehiculos"]
    try:
        v = col.find_one({"_id": ObjectId(vid), "fixed_catalog": True})
    except Exception:
        v = None

    if not v:
        abort(404)

    if not v.get("disponible", True):
        flash("Este vehículo no está disponible actualmente.", "warning")
        return redirect(url_for("catalog.detail", vid=vid))

    precio_dia = float(v.get("precio_dia") or 0)

    if request.method == "POST":
        fi_str = (request.form.get("fecha_inicio") or "").strip()
        ff_str = (request.form.get("fecha_fin") or "").strip()
        metodo = (request.form.get("metodo_pago") or "").strip()
        email = (request.form.get("email") or "").strip()

        dias = None
        total = None

        if not fi_str or not ff_str or not metodo:
            flash("Todos los campos de fechas y método de pago son obligatorios.", "warning")
            return render_template(
                "catalog_rent.html",
                v=v,
                precio_dia=precio_dia,
                fi_str=fi_str,
                ff_str=ff_str,
                metodo=metodo,
                email=email,
                dias=dias,
                total=total,
            )

        if not email:
            flash("El correo electrónico es obligatorio para enviar la confirmación.", "warning")
            return render_template(
                "catalog_rent.html",
                v=v,
                precio_dia=precio_dia,
                fi_str=fi_str,
                ff_str=ff_str,
                metodo=metodo,
                email=email,
                dias=dias,
                total=total,
            )

        try:
            fi_date = datetime.strptime(fi_str, "%Y-%m-%d").date()
            ff_date = datetime.strptime(ff_str, "%Y-%m-%d").date()
        except ValueError:
            flash("Fechas inválidas. Usa el formato correcto (YYYY-MM-DD).", "warning")
            return render_template(
                "catalog_rent.html",
                v=v,
                precio_dia=precio_dia,
                fi_str=fi_str,
                ff_str=ff_str,
                metodo=metodo,
                email=email,
                dias=dias,
                total=total,
            )

        dias = (ff_date - fi_date).days
        if dias < 1:
            dias = 1

        fi_dt = datetime(fi_date.year, fi_date.month, fi_date.day)
        ff_dt = datetime(ff_date.year, ff_date.month, ff_date.day)

        estado = "pendiente_pago"
        if metodo == "tarjeta":
            card_number = request.form.get("card_number")
            card_name = request.form.get("card_name")
            card_exp = request.form.get("card_exp")
            card_cvv = request.form.get("card_cvv")

            ok, err = _validate_card_data(card_number, card_name, card_exp, card_cvv)
            if not ok:
                flash(err, "warning")
                total = dias * precio_dia
                return render_template(
                    "catalog_rent.html",
                    v=v,
                    precio_dia=precio_dia,
                    fi_str=fi_str,
                    ff_str=ff_str,
                    metodo=metodo,
                    email=email,
                    dias=dias,
                    total=total,
                )
            estado = "pagado"

        elif metodo == "transferencia":
            estado = "pendiente_transferencia"

        elif metodo == "paypal":
            estado = "pendiente_paypal"

        else:
            flash("Método de pago inválido.", "warning")
            total = dias * precio_dia
            return render_template(
                "catalog_rent.html",
                v=v,
                precio_dia=precio_dia,
                fi_str=fi_str,
                ff_str=ff_str,
                metodo=metodo,
                email=email,
                dias=dias,
                total=total,
            )

        total = dias * precio_dia

        renta = {
            "vehiculo_id": v["_id"],
            "placa": v.get("placa"),
            "marca": v.get("marca"),
            "tipo": v.get("tipo"),
            "color": v.get("color"),
            "combustible": v.get("combustible"),
            "segmento": v.get("segmento"),
            "modelo": v.get("modelo"),
            "sucursal_slug": v.get("sucursal_slug"),
            "usuario": session.get("usuario"),
            "email": email,
            "fecha_inicio": fi_dt,
            "fecha_fin": ff_dt,
            "dias": dias,
            "precio_dia": precio_dia,
            "total": total,
            "metodo_pago": metodo,
            "estado": estado,
            "createdAt": datetime.utcnow(),
        }

        res = db["rentas"].insert_one(renta)
        renta["_id"] = res.inserted_id

        # Correo clásico por SMTP (si está configurado)
        _send_rent_email(email, renta, v)
        # 🔹 NUEVO: correo HTML de confirmación via Brevo (misma API que contacto)
        _send_rent_email_brevo(email, renta, v)

        if metodo == "tarjeta":
            msg = (
                f"Tu renta ha sido registrada y el pago con tarjeta se marcó como "
                f"aprobado por {dias} día(s)."
            )
        elif metodo == "transferencia":
            msg = (
                f"Tu renta ha sido registrada por {dias} día(s). "
                f"Realiza la transferencia usando la CLABE que se mostrará en pantalla."
            )
        else:
            msg = (
                f"Tu renta ha sido registrada por {dias} día(s). "
                f"En la siguiente fase se integrará la redirección a PayPal."
            )

        flash(msg, "success")
        return redirect(url_for("catalog.detail", vid=vid))

    # GET
    return render_template(
        "catalog_rent.html",
        v=v,
        precio_dia=precio_dia,
    )


# ========= ADMIN: GESTIÓN DE RENTAS =========

@catalog_bp.route("/admin/rentas", methods=["GET"])
@role_required("admin")
def admin_rentas():
    db = _db()
    col = db["rentas"]

    estado = (request.args.get("estado") or "").strip()

    filtro_base = {
        "estado": {
            "$exists": True,
            "$nin": ["", "archivado"],
        }
    }

    if not estado or estado == "todos":
        filtro = dict(filtro_base)
    elif estado == "archivado":
        filtro = {"estado": "archivado"}
    else:
        filtro = {"estado": estado}

    cur = col.find(filtro).sort([("createdAt", DESCENDING)])
    rows = list(cur)

    slugs = {r.get("sucursal_slug") for r in rows if r.get("sucursal_slug")}
    suc_map = {}
    if slugs:
        for s in db["sucursales"].find(
            {"slug": {"$in": list(slugs)}},
            {"_id": 0, "slug": 1, "nombre": 1},
        ):
            suc_map[s["slug"]] = s.get("nombre", s["slug"])

    estados_count = {}
    for r in rows:
        e = r.get("estado")
        if not e:
            continue
        estados_count[e] = estados_count.get(e, 0) + 1

    estados_posibles = [
        "pagado",
        "pendiente_pago",
        "pendiente_transferencia",
        "pendiente_paypal",
        "cancelado",
        "archivado",
    ]

    return render_template(
        "rentas_admin_list.html",
        rows=rows,
        estado=estado,
        estados_count=estados_count,
        sucursales_map=suc_map,
        estados_posibles=estados_posibles,
    )


@catalog_bp.route("/admin/rentas/<rid>/estado", methods=["POST"])
@role_required("admin")
def admin_cambiar_estado_renta(rid):
    db = _db()
    col = db["rentas"]

    nuevo_estado = (request.form.get("estado") or "").strip()
    if not nuevo_estado:
        flash("Estado no válido.", "warning")
        return redirect(url_for("catalog.admin_rentas"))

    try:
        oid = ObjectId(rid)
    except Exception:
        flash("ID de renta inválido.", "danger")
        return redirect(url_for("catalog.admin_rentas"))

    col.update_one({"_id": oid}, {"$set": {"estado": nuevo_estado}})
    flash(f"Estado de la renta actualizado a: {nuevo_estado}.", "success")
    return redirect(url_for("catalog.admin_rentas"))


# ========= CHATBOT ASESOR DE VEHÍCULOS =========

def _score_vehicle_for_answers(v, answers):
    """
    Sistema de puntuación sencillo pero más 'inteligente' según las respuestas.
    Si algún campo no existe en Mongo, simplemente no suma/resta.
    """
    score = 0

    precio_dia = float(v.get("precio_dia") or 0)
    segmento = (v.get("segmento") or "").lower()
    tipo = (v.get("tipo") or "").lower()
    combustible = (v.get("combustible") or "").lower()
    transmision = (v.get("transmision") or "").lower()
    capacidad = v.get("capacidad_pasajeros") or v.get("pasajeros") or 0
    try:
        capacidad = int(capacidad)
    except Exception:
        capacidad = 0

    # --- Presupuesto ---
    presupuesto = answers.get("presupuesto")
    if precio_dia > 0:
        if presupuesto == "bajo":
            if precio_dia <= 800:
                score += 4
            elif precio_dia <= 1200:
                score += 2
            else:
                score -= 2
        elif presupuesto == "medio":
            if 700 <= precio_dia <= 1500:
                score += 4
            else:
                score += 1
        elif presupuesto == "alto":
            if precio_dia >= 1000:
                score += 3

    # --- Pasajeros ---
    pasajeros = answers.get("pasajeros")
    if pasajeros:
        try:
            deseados = int(pasajeros)
        except Exception:
            deseados = 1
        if capacidad:
            if capacidad >= deseados:
                score += 4
            else:
                score -= 3

    # --- Uso principal ---
    uso = answers.get("uso")
    if uso == "ciudad":
        if "compact" in segmento or "subcompact" in segmento or "sedan" in segmento or "sedán" in segmento:
            score += 4
        if "suv" in segmento or "pickup" in tipo:
            score -= 1
    elif uso == "carretera":
        if "suv" in segmento or "pickup" in tipo:
            score += 5
        if "compact" in segmento:
            score += 1
    elif uso == "familiar":
        if "suv" in segmento or "minivan" in tipo:
            score += 5
        if capacidad >= 5:
            score += 2
    elif uso == "trabajo":
        if "pickup" in tipo or "carga" in segmento:
            score += 6

    # --- Equipaje / maletero ---
    equipaje = answers.get("equipaje")
    if equipaje == "poco":
        if "compact" in segmento or "subcompact" in segmento:
            score += 2
    elif equipaje == "medio":
        if "sedan" in tipo or "sedán" in tipo or "suv" in segmento:
            score += 2
    elif equipaje == "mucho":
        if "suv" in segmento or "pickup" in tipo or "minivan" in tipo:
            score += 4

    # --- Preferencia de transmisión ---
    pref_trans = answers.get("transmision_pref")
    if pref_trans and transmision:
        if pref_trans == "auto":
            if "auto" in transmision:
                score += 3
            elif "manual" in transmision:
                score -= 1
        elif pref_trans == "manual":
            if "manual" in transmision:
                score += 3
            elif "auto" in transmision:
                score -= 1

    # --- Preferencia de combustible ---
    pref_comb = answers.get("combustible_pref")
    if pref_comb and combustible:
        pref_comb_l = pref_comb.lower()
        if pref_comb_l != "indiferente":
            if pref_comb_l in combustible:
                score += 3
            else:
                score -= 1

    # Pequeño bono por tener precio_dia definido
    if precio_dia > 0:
        score += 1

    return score


@catalog_bp.route("/chatbot", methods=["GET", "POST"])
@login_required
def chatbot():
    """
    Chatbot asesor:
      - Hace preguntas estratégicas (presupuesto, pasajeros, uso, etc.)
      - Recomienda el mejor vehículo dentro de los 60 fijos.
      - Solo recomienda vehículos disponibles.
      - Las respuestas del formulario, la recomendación y los candidatos
        se guardan en sesión para no perderse.
    """
    # Solo tiene sentido para usuario normal (pero si es admin, solo aviso)
    if session.get("rol") == "admin":
        flash("El asesor de vehículos está disponible solo para usuarios finales.", "info")

    db = _db()
    col = db["Vehiculos"]

    recomendacion = None
    candidatos = []

    # Recuperar respuestas anteriores desde sesión (si existen)
    respuestas = session.get("chatbot_respuestas") or {}

    # Permitir reset opcional vía ?reset=1
    if request.method == "GET" and (request.args.get("reset") or "") == "1":
        respuestas = {}
        session.pop("chatbot_respuestas", None)
        session.pop("chatbot_rec_id", None)
        session.pop("chatbot_cand_ids", None)

    if request.method == "POST":
        respuestas = {
            "presupuesto": (request.form.get("presupuesto") or "").strip(),
            "pasajeros": (request.form.get("pasajeros") or "").strip(),
            "uso": (request.form.get("uso") or "").strip(),
            "equipaje": (request.form.get("equipaje") or "").strip(),
            "transmision_pref": (request.form.get("transmision_pref") or "").strip(),
            "combustible_pref": (request.form.get("combustible_pref") or "").strip(),
        }

        # Guardar en sesión para que al recargar no se borren
        session["chatbot_respuestas"] = respuestas

        # Traer solo los 60 fijos, activos y DISPONIBLES
        filtro = {
            "fixed_catalog": True,
            "catalog_activo": True,
            "disponible": True,   # Solo recomendar disponibles
        }
        vehiculos = list(col.find(filtro))

        if vehiculos:
            # Calculamos score para cada vehículo
            scored = []
            for v in vehiculos:
                s = _score_vehicle_for_answers(v, respuestas)
                scored.append((s, float(v.get("precio_dia") or 0), v))

            # Orden: mejor score primero, y en empate el más barato
            scored.sort(key=lambda x: (-x[0], x[1]))

            # Tomamos mejor y top-3 como "otras opciones"
            if scored:
                recomendacion = scored[0][2]
                candidatos = [item[2] for item in scored[:3]]

                # Guardar en sesión solo los IDs
                session["chatbot_rec_id"] = str(recomendacion["_id"])
                session["chatbot_cand_ids"] = [str(c["_id"]) for c in candidatos]
            else:
                session.pop("chatbot_rec_id", None)
                session.pop("chatbot_cand_ids", None)

            if not recomendacion:
                flash("No se encontró una recomendación clara, prueba ajustando tus respuestas.", "info")
        else:
            flash("No hay vehículos disponibles en el catálogo fijo para las condiciones actuales.", "warning")
            session.pop("chatbot_rec_id", None)
            session.pop("chatbot_cand_ids", None)

    else:
        # GET normal: intentar reconstruir recomendación + candidatos desde sesión
        rec_id = session.get("chatbot_rec_id")
        cand_ids = session.get("chatbot_cand_ids") or []

        ids = []
        if rec_id:
            try:
                ids.append(ObjectId(rec_id))
            except Exception:
                pass
        for cid in cand_ids:
            try:
                ids.append(ObjectId(cid))
            except Exception:
                continue

        if ids:
            docs = list(col.find({"_id": {"$in": ids}, "fixed_catalog": True}))
            by_id = {str(d["_id"]): d for d in docs}

            if rec_id and rec_id in by_id:
                recomendacion = by_id[rec_id]
            candidatos = []
            for cid in cand_ids:
                d = by_id.get(cid)
                if d and (not recomendacion or d["_id"] != recomendacion["_id"]):
                    candidatos.append(d)

    return render_template(
        "chatbot.html",
        recomendacion=recomendacion,
        candidatos=candidatos,
        respuestas=respuestas,
    )


# ========= LABORATORIO DE PRECIOS (ADMIN) =========

# Datos base simulados (igual que en tu script de Streamlit)
_rng = np.random.default_rng(42)

_marcas_modelos = [
    ("Nissan", "Versa", "Sedán"), ("Nissan", "March", "Hatchback"),
    ("Volkswagen", "Vento", "Sedán"), ("Volkswagen", "T-Cross", "SUV"),
    ("Chevrolet", "Aveo", "Sedán"), ("Chevrolet", "Tracker", "SUV"),
    ("Toyota", "Yaris", "Sedán"), ("Toyota", "Corolla", "Sedán"),
    ("Kia", "Rio", "Sedán"), ("Kia", "Sportage", "SUV"),
    ("Hyundai", "Grand i10", "Hatchback"), ("Hyundai", "Creta", "SUV"),
    ("Renault", "Kwid", "Hatchback"), ("Renault", "Duster", "SUV"),
    ("Mazda", "2", "Hatchback"), ("Mazda", "3", "Sedán"),
    ("Ford", "Fiesta", "Hatchback"), ("Ford", "Territory", "SUV"),
    ("Honda", "City", "Sedán"), ("Honda", "HR-V", "SUV"),
    ("Seat", "Ibiza", "Hatchback"), ("Seat", "Arona", "SUV"),
    ("Suzuki", "Swift", "Hatchback"), ("Suzuki", "Vitara", "SUV"),
    ("Mitsubishi", "L200", "Pickup"), ("Nissan", "NP300", "Pickup"),
]

_ciudades = ["CDMX", "Toluca", "Guadalajara", "Monterrey", "Puebla"]
_transmisiones = ["Manual", "Automática"]


def _generar_dataset_carstrip(n=420):
    filas = []
    for _ in range(n):
        marca, modelo, segmento = _marcas_modelos[_rng.integers(0, len(_marcas_modelos))]
        ciudad = _ciudades[_rng.integers(0, len(_ciudades))]
        transmision = _transmisiones[_rng.integers(0, len(_transmisiones))]
        anio = _rng.integers(2016, 2025)
        km = int(_rng.uniform(10_000, 180_000))
        demanda = float(_rng.uniform(0.6, 1.3))
        fin_semana = int(_rng.choice([0, 1], p=[0.65, 0.35]))

        base_segmento = {"Hatchback": 450, "Sedán": 520, "SUV": 780, "Pickup": 850}[segmento]
        ajuste_ciudad = {
            "CDMX": 1.10,
            "Monterrey": 1.08,
            "Guadalajara": 1.05,
            "Toluca": 1.00,
            "Puebla": 0.98,
        }[ciudad]
        ajuste_trans = 1.06 if transmision == "Automática" else 1.00
        ajuste_anio = 1.00 + (anio - 2016) * 0.02
        ajuste_km = max(0.80, 1.00 - (km / 200_000) * 0.25)
        ajuste_fin_semana = 1.08 if fin_semana == 1 else 1.00
        ajuste_demanda = demanda

        precio = (
            base_segmento * ajuste_ciudad * ajuste_trans *
            ajuste_anio * ajuste_km * ajuste_fin_semana * ajuste_demanda
        )
        precio = float(precio + _rng.normal(0, 60))

        filas.append({
            "Marca": marca,
            "Modelo": modelo,
            "Segmento": segmento,
            "Ciudad": ciudad,
            "Transmision": transmision,
            "Anio": anio,
            "Kilometros": km,
            "Demanda": round(demanda, 2),
            "FinDeSemana": fin_semana,
            "PrecioRentaNT": max(200.0, round(precio, 2)),
        })
    return pd.DataFrame(filas)


@catalog_bp.route("/admin/pricing-lab", methods=["GET"])
@role_required("admin")
def admin_pricing_lab():
    """
    Laboratorio interactivo (no técnico) para estimar precios de renta por día.
    Versión Flask del ejercicio de Streamlit.
    """

    # --- Parámetros desde querystring (simil sliders) ---
    try:
        grado = int(request.args.get("grado", 2))
    except Exception:
        grado = 2
    grado = max(1, min(grado, 5))

    try:
        test_size = float(request.args.get("test_size", 0.2))
    except Exception:
        test_size = 0.2
    test_size = max(0.1, min(test_size, 0.5))

    try:
        repeticiones = int(request.args.get("repeticiones", 8))
    except Exception:
        repeticiones = 8
    repeticiones = max(3, min(repeticiones, 20))

    # --- 1) Dataset interno simulado ---
    df = _generar_dataset_carstrip()

    # Mapeos numéricos (igual que en tu script)
    map_segmento = {"Hatchback": 0, "Sedán": 1, "SUV": 2, "Pickup": 3}
    map_ciudad = {c: i for i, c in enumerate(_ciudades)}
    map_trans = {"Manual": 0, "Automática": 1}

    df_num = df.copy()
    df_num["SegmNum"] = df_num["Segmento"].map(map_segmento)
    df_num["CiuNum"] = df_num["Ciudad"].map(map_ciudad)
    df_num["TransNum"] = df_num["Transmision"].map(map_trans)

    features = ["Anio", "Kilometros", "Demanda", "FinDeSemana", "SegmNum", "CiuNum", "TransNum"]
    target = "PrecioRentaNT"

    X = df_num[features]
    y = df_num[target]

    # --- 2) Entrenamiento del modelo ---
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, random_state=42
    )

    pipeline = make_pipeline(
        PolynomialFeatures(degree=grado, include_bias=True),
        LinearRegression(),
    )
    pipeline.fit(X_train, y_train)

    y_pred_train = pipeline.predict(X_train)
    y_pred_test = pipeline.predict(X_test)

    # --- 3) Métricas ---
    mse_test = mean_squared_error(y_test, y_pred_test)
    rmse_test = float(np.sqrt(mse_test))
    mae_test = float(mean_absolute_error(y_test, y_pred_test))
    r2_train = float(r2_score(y_train, y_pred_train))
    r2_test = float(r2_score(y_test, y_pred_test))

    metrics = {
        "rmse": rmse_test,
        "mae": mae_test,
        "r2_train": r2_train,
        "r2_test": r2_test,
    }

    # Mensaje de diagnóstico (igual idea que en Streamlit)
    if (r2_train - r2_test) > 0.15:
        status = ("warning", "Posible sobreentrenamiento: el modelo aprende demasiado los ejemplos "
                             "y generaliza peor.")
    elif r2_test < 0.5:
        status = ("info", "El modelo aún explica poco el precio. Prueba con un grado mayor "
                          "o ajusta la porción de prueba.")
    else:
        status = ("success", "El modelo explica bien el precio de prueba.")
    status_type, status_msg = status

    # --- 4) Gráficas Plotly -> HTML embebible ---

    # 4.1 Real vs Predicho
    scat_df = pd.DataFrame({
        "Real": y_test,
        "Predicho": y_pred_test,
        "Segmento": df.loc[y_test.index, "Segmento"],
        "Ciudad": df.loc[y_test.index, "Ciudad"],
    })
    fig_scatter = px.scatter(
        scat_df,
        x="Real",
        y="Predicho",
        color="Segmento",
        symbol="Ciudad",
        hover_data=["Segmento", "Ciudad"],
        title="Precio real vs precio estimado",
    )
    minv = min(scat_df["Real"].min(), scat_df["Predicho"].min())
    maxv = max(scat_df["Real"].max(), scat_df["Predicho"].max())
    fig_scatter.add_trace(
        go.Scatter(
            x=[minv, maxv],
            y=[minv, maxv],
            mode="lines",
            name="Línea ideal",
            line=dict(dash="dash"),
        )
    )
    fig_scatter.update_layout(legend_title_text="Segmento")

    # 4.2 Errores residuales & histograma
    residuales = y_test - y_pred_test
    res_df = pd.DataFrame({
        "Predicho": y_pred_test,
        "Residual": residuales,
        "Segmento": df.loc[y_test.index, "Segmento"],
    })

    fig_res = px.scatter(
        res_df,
        x="Predicho",
        y="Residual",
        color="Segmento",
        title="Errores residuales vs predicción",
        opacity=0.75,
    )
    fig_res.add_hline(y=0, line_dash="dash", line_color="red")

    fig_hist = px.histogram(
        res_df,
        x="Residual",
        nbins=30,
        color="Segmento",
        marginal="box",
        title="Distribución de errores (ideal: centrada en 0)",
    )

    # 4.3 Vista 3D
    sample_df = df.sample(min(500, len(df)), random_state=42)
    fig_3d = px.scatter_3d(
        sample_df,
        x="Anio",
        y="Kilometros",
        z="PrecioRentaNT",
        color="Segmento",
        symbol="Ciudad",
        title="Relación 3D: Año vs Kilómetros vs Precio (muestra)",
    )
    fig_3d.update_traces(marker=dict(size=4))

    # 4.4 Importancia de variables
    perm = permutation_importance(
        pipeline, X_test, y_test,
        n_repeats=repeticiones,
        random_state=42,
        scoring="r2",
    )
    imp_df = pd.DataFrame({
        "Variable": features,
        "BajaR2": np.maximum(0, perm.importances_mean),
    }).sort_values(by="BajaR2", ascending=False)

    fig_imp = px.bar(
        imp_df,
        x="Variable",
        y="BajaR2",
        title="Importancia relativa de variables\n(¿cuánto baja el R² si se baraja cada una?)",
    )

    # --- Layout común modo oscuro + fondo transparente para todas las gráficas ---
    common_layout = dict(
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",  # fondo de la figura transparente
        plot_bgcolor="rgba(0,0,0,0)",   # área de la gráfica transparente
        font=dict(color="#f8f9fa"),
        margin=dict(l=50, r=10, t=40, b=40),
    )

    axis_style = dict(
        gridcolor="rgba(255,255,255,0.08)",
        zerolinecolor="rgba(255,255,255,0.25)",
    )

    fig_scatter.update_layout(
        **common_layout,
        xaxis=axis_style,
        yaxis=axis_style,
    )

    fig_res.update_layout(
        **common_layout,
        xaxis=axis_style,
        yaxis=axis_style,
    )

    fig_hist.update_layout(
        **common_layout,
        xaxis=axis_style,
        yaxis=axis_style,
        bargap=0.05,
    )

    fig_3d.update_layout(
        **common_layout,
        scene=dict(
            xaxis=dict(**axis_style),
            yaxis=dict(**axis_style),
            zaxis=dict(**axis_style),
        ),
    )

    fig_imp.update_layout(
        **common_layout,
        xaxis=axis_style,
        yaxis=axis_style,
    )

    # Convertir a HTML embebible
    fig_scatter_html = pio.to_html(fig_scatter, full_html=False, include_plotlyjs="cdn")
    fig_res_html = pio.to_html(fig_res, full_html=False, include_plotlyjs=False)
    fig_hist_html = pio.to_html(fig_hist, full_html=False, include_plotlyjs=False)
    fig_3d_html = pio.to_html(fig_3d, full_html=False, include_plotlyjs=False)
    fig_imp_html = pio.to_html(fig_imp, full_html=False, include_plotlyjs=False)

    # --- 5) Predicción interactiva simple ---
    # Valores default: sedán, CDMX, automática, 2021, 60,000 km, demanda 1.0, entre semana
    in_segmento = request.args.get("in_segmento", "Sedán")
    if in_segmento not in map_segmento:
        in_segmento = "Sedán"

    in_ciudad = request.args.get("in_ciudad", "CDMX")
    if in_ciudad not in _ciudades:
        in_ciudad = "CDMX"

    in_trans = request.args.get("in_trans", "Automática")
    if in_trans not in map_trans:
        in_trans = "Automática"

    try:
        in_anio = int(request.args.get("in_anio", 2021))
    except Exception:
        in_anio = 2021
    in_anio = max(2016, min(in_anio, 2025))

    try:
        in_km = int(request.args.get("in_km", 60000))
    except Exception:
        in_km = 60000
    in_km = max(10_000, min(in_km, 180_000))

    in_fin = request.args.get("in_fin", "no").lower()
    in_fin_bool = 1 if in_fin in ("si", "sí", "1", "true") else 0

    try:
        in_demanda = float(request.args.get("in_demanda", 1.0))
    except Exception:
        in_demanda = 1.0
    in_demanda = max(0.6, min(in_demanda, 1.3))

    entrada = pd.DataFrame([{
        "Anio": in_anio,
        "Kilometros": in_km,
        "Demanda": float(in_demanda),
        "FinDeSemana": in_fin_bool,
        "SegmNum": map_segmento[in_segmento],
        "CiuNum": map_ciudad[in_ciudad],
        "TransNum": map_trans[in_trans],
    }])

    prediccion = float(pipeline.predict(entrada)[0])

    # --- 6) Preview de datos ---
    df_preview = df.head(12)
    df_columns = list(df_preview.columns)
    df_records = df_preview.to_dict(orient="records")

    return render_template(
        "admin_pricing_lab.html",
        grado=grado,
        test_size=test_size,
        repeticiones=repeticiones,
        metrics=metrics,
        status_type=status_type,
        status_msg=status_msg,
        fig_scatter=fig_scatter_html,
        fig_res=fig_res_html,
        fig_hist=fig_hist_html,
        fig_3d=fig_3d_html,
        fig_imp=fig_imp_html,
        df_columns=df_columns,
        df_records=df_records,
        in_segmento=in_segmento,
        in_ciudad=in_ciudad,
        in_trans=in_trans,
        in_anio=in_anio,
        in_km=in_km,
        in_fin="sí" if in_fin_bool == 1 else "no",
        in_demanda=in_demanda,
        prediccion=prediccion,
        ciudades=_ciudades,
        segmentos=list(map_segmento.keys()),
        transmisiones=list(map_trans.keys()),
    )
