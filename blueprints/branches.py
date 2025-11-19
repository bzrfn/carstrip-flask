# blueprints/branches.py
# -*- coding: utf-8 -*-
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    current_app,
    flash,
    abort,
    send_file,
)
from utils.decorators import role_required, login_required
from datetime import datetime

import io
import csv
import json
import pandas as pd  # asegúrate de tener instalado pandas

# 🔹 Para exportar PDF
from reportlab.lib.pagesizes import letter, landscape
from reportlab.pdfgen import canvas

branches_bp = Blueprint("branches", __name__, url_prefix="/branches")


def _db():
    return current_app.config["MONGO_DB"]


# ===== Vista pública: mapa =====
@branches_bp.route("/", methods=["GET"])
def map_view():
    """
    Mapa de sucursales:
      - Muestra todas las sucursales registradas.
      - Cuenta cuántos vehículos del catálogo fijo, activos y disponibles hay en cada sucursal.
      - Envía al template la URL para ver los vehículos de esa sucursal (mini-catálogo de usuario).
    """
    db = _db()
    v_coll = db["Vehiculos"]
    s_coll = db["sucursales"]

    # 1) Conteo de vehículos por sucursal (solo catálogo fijo + activos + disponibles)
    pipeline = [
        {"$match": {"fixed_catalog": True, "catalog_activo": True, "disponible": True}},
        {"$group": {"_id": "$sucursal_slug", "total": {"$sum": 1}}},
    ]
    counts_map = {}
    try:
        for row in v_coll.aggregate(pipeline):
            slug = row.get("_id")
            if slug:
                counts_map[slug] = row.get("total", 0)
    except Exception:
        counts_map = {}

    # 2) Sucursales con info y contador
    sucs = []
    cur = s_coll.find(
        {},
        {
            "_id": 0,
            "nombre": 1,
            "slug": 1,
            "lat": 1,
            "lng": 1,
            "direccion": 1,
            "telefono": 1,
        },
    ).sort([("nombre", 1)])

    for s in cur:
        slug = s.get("slug")
        sucs.append(
            {
                "nombre": s.get("nombre", ""),
                "slug": slug,
                "lat": s.get("lat"),
                "lng": s.get("lng"),
                "direccion": s.get("direccion", ""),
                "telefono": s.get("telefono", ""),
                "count_veh": counts_map.get(slug, 0),
                # Vista de usuario: mini-catálogo de esta sucursal
                "url_veh": url_for("branches.branch_vehicles", slug=slug) if slug else "#",
            }
        )

    return render_template("branches_map.html", sucs=sucs)


# ===== Mini-catálogo por sucursal (vista de USUARIO) =====
@branches_bp.route("/<slug>/vehicles", methods=["GET"])
@login_required
def branch_vehicles(slug):
    """
    Mini-catálogo de vehículos disponibles en una sucursal (para usuario):
      - Sin filtros.
      - Solo vehículos del catálogo fijo, activos y disponibles en esa sucursal.
      - Muestra tarjetas simples y bonitas.
    """
    db = _db()
    v_coll = db["Vehiculos"]
    s_coll = db["sucursales"]

    suc = s_coll.find_one(
        {"slug": slug}, {"_id": 0, "nombre": 1, "direccion": 1, "telefono": 1}
    )
    if not suc:
        abort(404)

    filtro = {
        "fixed_catalog": True,
        "catalog_activo": True,
        "disponible": True,
        "sucursal_slug": slug,
    }

    rows = list(
        v_coll.find(
            filtro,
            {
                "_id": 1,
                "placa": 1,
                "marca": 1,
                "tipo": 1,
                "modelo": 1,
                "color": 1,
                "combustible": 1,
                "segmento": 1,
                "precio_dia": 1,
                "_img": 1,
            },
        ).sort([("fixed_order", 1), ("placa", 1)])
    )

    total = len(rows)

    return render_template(
        "branch_catalog.html",
        suc=suc,
        slug=slug,
        rows=rows,
        total=total,
    )


# ============================================================
# Helpers ADMIN: filtro por texto
# ============================================================
def _branches_filter_from_request():
    """
    Filtro simple por texto para sucursales:
      - Busca en slug, nombre, dirección y teléfono.
    """
    q = (request.args.get("q") or "").strip()
    filtro = {}
    if q:
        filtro = {
            "$or": [
                {"slug": {"$regex": q, "$options": "i"}},
                {"nombre": {"$regex": q, "$options": "i"}},
                {"direccion": {"$regex": q, "$options": "i"}},
                {"telefono": {"$regex": q, "$options": "i"}},
            ]
        }
    return filtro, q


# ===== ADMIN: listado =====
@branches_bp.route("/admin", methods=["GET"])
@role_required("admin")
def admin_list():
    db = _db()
    coll = db["sucursales"]

    filtro, q = _branches_filter_from_request()
    sucs = list(coll.find(filtro, {"_id": 0}).sort([("nombre", 1)]))
    total = coll.count_documents(filtro)

    return render_template(
        "branches_admin_list.html",
        rows=sucs,
        q=q,
        total=total,
    )


@branches_bp.route("/new", methods=["GET", "POST"])
@role_required("admin")
def create_branch():
    db = _db()
    if request.method == "POST":
        data = {
            "slug": (request.form.get("slug") or "").strip().lower(),
            "nombre": (request.form.get("nombre") or "").strip(),
            "direccion": request.form.get("direccion") or "",
            "lat": float(request.form.get("lat") or 0),
            "lng": float(request.form.get("lng") or 0),
            "telefono": request.form.get("telefono") or "",
            "createdAt": datetime.utcnow(),
            "updatedAt": datetime.utcnow(),
        }
        if not data["slug"] or not data["nombre"]:
            flash("Slug y nombre son obligatorios.", "warning")
            return render_template("branch_form.html", data=data, mode="new")

        try:
            db["sucursales"].insert_one(data)
            flash("Sucursal creada.", "success")
            return redirect(url_for("branches.admin_list"))
        except Exception as e:
            flash(f"Error insertando: {e}", "danger")
            return render_template("branch_form.html", data=data, mode="new")

    return render_template("branch_form.html", data={}, mode="new")


@branches_bp.route("/edit/<slug>", methods=["GET", "POST"])
@role_required("admin")
def edit_branch(slug):
    db = _db()
    s = db["sucursales"].find_one({"slug": slug.lower()}, {"_id": 0})
    if not s:
        flash("Sucursal no encontrada.", "warning")
        return redirect(url_for("branches.admin_list"))

    if request.method == "POST":
        upd = {
            "nombre": (request.form.get("nombre") or "").strip(),
            "direccion": request.form.get("direccion") or "",
            "lat": float(request.form.get("lat") or 0),
            "lng": float(request.form.get("lng") or 0),
            "telefono": request.form.get("telefono") or "",
            "updatedAt": datetime.utcnow(),
        }
        try:
            db["sucursales"].update_one({"slug": slug.lower()}, {"$set": upd})
            flash("Sucursal actualizada.", "success")
            return redirect(url_for("branches.admin_list"))
        except Exception as e:
            flash(f"Error actualizando: {e}", "danger")

    return render_template("branch_form.html", data=s, mode="edit")


@branches_bp.route("/delete/<slug>", methods=["POST"])
@role_required("admin")
def delete_branch(slug):
    db = _db()
    try:
        db["sucursales"].delete_one({"slug": slug.lower()})
        flash("Sucursal eliminada.", "info")
    except Exception as e:
        flash(f"Error eliminando: {e}", "danger")
    return redirect(url_for("branches.admin_list"))


# ============================================================
# IMPORTAR SUCURSALES
# ============================================================
@branches_bp.route("/import", methods=["POST"])
@role_required("admin")
def import_branches():
    """
    Importa sucursales desde Excel o CSV (y opcionalmente JSON).
    Columnas esperadas (min): slug, nombre, direccion, telefono, lat, lng
    """
    db = _db()
    coll = db["sucursales"]

    fmt = (request.form.get("fmt") or "").lower().strip()
    file = request.files.get("file")

    if not file or not fmt:
        flash("Archivo o formato no proporcionado.", "danger")
        return redirect(url_for("branches.admin_list"))

    # Leer archivo según formato
    try:
        if fmt == "excel":
            df = pd.read_excel(file)
        elif fmt == "csv":
            df = pd.read_csv(file)
        elif fmt == "json":
            data = json.load(file)
            df = pd.DataFrame(data)
        else:
            flash("Formato de importación no soportado.", "danger")
            return redirect(url_for("branches.admin_list"))
    except Exception as e:
        flash(f"Error al leer el archivo: {e}", "danger")
        return redirect(url_for("branches.admin_list"))

    # Normalizar nombres de columnas
    df.columns = [str(c).strip().lower() for c in df.columns]

    count_new = 0
    count_upd = 0
    now = datetime.utcnow()

    for row in df.to_dict(orient="records"):
        slug_raw = (str(row.get("slug") or "")).strip()
        if not slug_raw:
            continue

        slug = slug_raw.lower()

        def _float(val, default=0.0):
            try:
                if val is None or val == "":
                    return default
                return float(val)
            except Exception:
                return default

        doc_base = {
            "slug": slug,
            "nombre": (str(row.get("nombre") or "")).strip(),
            "direccion": (str(row.get("direccion") or "")).strip(),
            "telefono": (str(row.get("telefono") or "")).strip(),
            "lat": _float(row.get("lat"), 0.0),
            "lng": _float(row.get("lng"), 0.0),
            "updatedAt": now,
        }

        existing = coll.find_one({"slug": slug})

        if existing:
            coll.update_one({"slug": slug}, {"$set": doc_base})
            count_upd += 1
        else:
            doc_base["createdAt"] = now
            coll.insert_one(doc_base)
            count_new += 1

    flash(
        f"Importación de sucursales completada. Nuevas: {count_new}, actualizadas: {count_upd}.",
        "success",
    )
    return redirect(url_for("branches.admin_list"))


# ============================================================
# EXPORTAR SUCURSALES
# ============================================================
@branches_bp.route("/export/<fmt>", methods=["GET"])
@role_required("admin")
def export_branches(fmt):
    """
    Exporta sucursales según el filtro actual (q).
    Formatos:
      - excel -> .xlsx
      - csv   -> .csv
      - json  -> .json
      - pdf   -> .pdf (tabla simple)
    """
    db = _db()
    coll = db["sucursales"]
    fmt = (fmt or "").lower().strip()

    filtro, q = _branches_filter_from_request()
    rows = list(coll.find(filtro, {"_id": 0}))

    if not rows:
        flash("No hay sucursales para exportar con esos filtros.", "warning")
        return redirect(url_for("branches.admin_list", q=q or None))

    # Normalizar fechas para exportar
    def _normalize_doc(d):
        nd = dict(d)
        for key in ["createdAt", "updatedAt"]:
            if isinstance(nd.get(key), datetime):
                nd[key] = nd[key].isoformat()
        return nd

    rows_norm = [_normalize_doc(r) for r in rows]

    if fmt == "excel":
        df = pd.DataFrame(rows_norm)
        output = io.BytesIO()
        # Sin engine="xlsxwriter" para evitar error si no está instalado
        with pd.ExcelWriter(output) as writer:
            df.to_excel(writer, index=False, sheet_name="Sucursales")
        output.seek(0)
        return send_file(
            output,
            as_attachment=True,
            download_name="sucursales.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    elif fmt == "csv":
        output_str = io.StringIO()
        fieldnames = list(rows_norm[0].keys())
        writer = csv.DictWriter(output_str, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows_norm)
        mem = io.BytesIO(output_str.getvalue().encode("utf-8-sig"))
        return send_file(
            mem,
            as_attachment=True,
            download_name="sucursales.csv",
            mimetype="text/csv",
        )

    elif fmt == "json":
        mem = io.BytesIO(
            json.dumps(rows_norm, ensure_ascii=False, indent=2).encode("utf-8")
        )
        return send_file(
            mem,
            as_attachment=True,
            download_name="sucursales.json",
            mimetype="application/json",
        )

    elif fmt == "pdf":
        # 🔹 Generar un PDF sencillo con tabla de sucursales
        buffer = io.BytesIO()
        c = canvas.Canvas(buffer, pagesize=landscape(letter))
        width, height = landscape(letter)

        # Título
        c.setFont("Helvetica-Bold", 14)
        c.drawString(40, height - 40, "Sucursales Carstrip")

        # Encabezados de columnas principales
        columns = ["slug", "nombre", "direccion", "telefono", "lat", "lng"]
        headers = ["Slug", "Nombre", "Dirección", "Teléfono", "Lat", "Lng"]

        c.setFont("Helvetica-Bold", 9)
        y = height - 70
        x_positions = [40, 130, 300, 520, 630, 700]  # posiciones aproximadas

        for x, h in zip(x_positions, headers):
            c.drawString(x, y, h)

        # Filas
        c.setFont("Helvetica", 8)
        y -= 15
        for r in rows_norm:
            if y < 40:  # salto de página
                c.showPage()
                c.setFont("Helvetica-Bold", 9)
                y = height - 40
                for x, h in zip(x_positions, headers):
                    c.drawString(x, y, h)
                c.setFont("Helvetica", 8)
                y -= 15

            c.drawString(x_positions[0], y, str(r.get("slug", "")))
            c.drawString(x_positions[1], y, str(r.get("nombre", ""))[:30])
            c.drawString(x_positions[2], y, str(r.get("direccion", ""))[:60])
            c.drawString(x_positions[3], y, str(r.get("telefono", ""))[:20])
            c.drawString(x_positions[4], y, str(r.get("lat", "")))
            c.drawString(x_positions[5], y, str(r.get("lng", "")))
            y -= 13

        c.showPage()
        c.save()
        buffer.seek(0)

        return send_file(
            buffer,
            as_attachment=True,
            download_name="sucursales.pdf",
            mimetype="application/pdf",
        )

    else:
        flash("Formato de exportación no soportado.", "danger")
        return redirect(url_for("branches.admin_list", q=q or None))
