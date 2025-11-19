# blueprints/vehicles.py
# -*- coding: utf-8 -*-

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    current_app,
    flash,
    send_file,
)
from datetime import datetime
from math import ceil
from utils.decorators import role_required

import io
import csv
import json
import pandas as pd  # Necesitas tener instalado pandas

vehicles_bp = Blueprint("vehicles", __name__, url_prefix="/vehicles")

# Catálogos para selects en el formulario
TIPOS = ["sedan", "suv", "hatchback", "pickup", "coupe", "van"]
COMB = ["magna", "diesel", "premium", "electrico"]
SEGS = ["gama baja", "gama media", "gama lujo"]

# Proyección base para el listado (ADMIN)
PROJ = {
    "_id": 0,
    "placa": 1,
    "marca": 1,
    "tipo": 1,
    "color": 1,
    "combustible": 1,
    "segmento": 1,
    "modelo": 1,
    "precio_dia": 1,
    "disponible": 1,
    "updatedAt": 1,
    # Campos de catálogo fijo
    "fixed_catalog": 1,
    "fixed_order": 1,
    "catalog_activo": 1,
    # Sucursal asignada
    "sucursal_slug": 1,
}


def _filtro_busqueda():
    """
    Filtro de búsqueda por texto simple (placa / marca / tipo / segmento / combustible / color).
    """
    q = (request.args.get("q") or "").strip()
    if not q:
        return {}
    return {
        "$or": [
            {"placa": {"$regex": q, "$options": "i"}},
            {"marca": {"$regex": q, "$options": "i"}},
            {"tipo": {"$regex": q, "$options": "i"}},
            {"segmento": {"$regex": q, "$options": "i"}},
            {"combustible": {"$regex": q, "$options": "i"}},
            {"color": {"$regex": q, "$options": "i"}},
        ]
    }


def _get_sucursales_opts(db):
    """
    Regresa la lista de sucursales para el select del formulario de vehículos.
    Cada elemento: {"slug": ..., "nombre": ...}
    """
    coll = db["sucursales"]
    try:
        cur = coll.find({}, {"_id": 0, "slug": 1, "nombre": 1}).sort("nombre", 1)
        return list(cur)
    except Exception:
        return []


# ============================================================
# LISTADO CATÁLOGO FIJO
# ============================================================
@vehicles_bp.route("/", methods=["GET"])
@role_required("admin")
def list_vehicles():
    """
    Listado paginado de los vehículos del CATÁLOGO FIJO (solo ADMIN).
    """
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]

    # Paginación
    try:
        page = max(1, int(request.args.get("page", 1)))
    except Exception:
        page = 1

    try:
        per_page = int(request.args.get("per_page", 25))
    except Exception:
        per_page = 25
    per_page = min(1000, max(10, per_page))

    # Filtro por sucursal (slug)
    suc = (request.args.get("suc") or "").strip()

    # Filtro base: solo catálogo fijo
    base_filter = {"fixed_catalog": True}
    if suc:
        base_filter["sucursal_slug"] = suc

    # Filtro de búsqueda
    filtro_busq = _filtro_busqueda()
    if filtro_busq:
        filtro = {"$and": [base_filter, filtro_busq]}
    else:
        filtro = base_filter

    total = coll.count_documents(filtro)
    pages = max(1, ceil(total / per_page))
    page = min(page, pages)
    skip = (page - 1) * per_page

    cursor = (
        coll.find(filtro, projection=PROJ)
        .sort([("fixed_order", 1), ("placa", 1)])
        .skip(skip)
        .limit(per_page)
        .batch_size(200)
    )
    rows = list(cursor)

    # Armar mapa slug -> nombre de sucursal
    sucursales_map = {}
    slugs = {v.get("sucursal_slug") for v in rows if v.get("sucursal_slug")}
    if slugs:
        s_coll = db["sucursales"]
        for s in s_coll.find(
            {"slug": {"$in": list(slugs)}}, {"_id": 0, "slug": 1, "nombre": 1}
        ):
            slug = s.get("slug")
            if slug:
                sucursales_map[slug] = s.get("nombre", slug)

    # Nombre de la sucursal seleccionada (si viene suc= en la URL)
    suc_nombre = None
    if suc:
        suc_nombre = sucursales_map.get(suc)
        if not suc_nombre:
            s_coll = db["sucursales"]
            s = s_coll.find_one({"slug": suc}, {"_id": 0, "nombre": 1})
            if s:
                suc_nombre = s.get("nombre", suc)

    return render_template(
        "vehicles_list.html",
        rows=rows,
        page=page,
        pages=pages,
        total=total,
        q=(request.args.get("q") or ""),
        per_page=per_page,
        suc=suc,
        suc_nombre=suc_nombre,
        sucursales_map=sucursales_map,
    )


# ============================================================
# CREAR
# ============================================================
@vehicles_bp.route("/new", methods=["GET", "POST"])
@role_required("admin")
def create_vehicle():
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]
    sucursales = _get_sucursales_opts(db)

    # Parámetros para regresar a la misma vista
    q = (request.args.get("q") or "")
    suc = (request.args.get("suc") or "").strip()
    per_page = request.args.get("per_page")
    page = request.args.get("page")

    if request.method == "POST":
        data = {
            "placa": (request.form.get("placa") or "").upper().strip(),
            "marca": (request.form.get("marca") or "").strip(),
            "tipo": request.form.get("tipo") or "",
            "color": (request.form.get("color") or "").strip(),
            "combustible": request.form.get("combustible") or "",
            "segmento": request.form.get("segmento") or "",
            "modelo": int(request.form.get("modelo") or 0),
            "precio_dia": float(request.form.get("precio_dia") or 0),
            "disponible": True if request.form.get("disponible") == "on" else False,
            "sucursal_slug": (request.form.get("sucursal_slug") or "").strip(),
            "fixed_catalog": False,
            "fixed_order": None,
            "catalog_activo": False,
            "createdAt": datetime.utcnow(),
            "updatedAt": datetime.utcnow(),
        }

        required = ["placa", "marca", "tipo", "combustible", "segmento"]
        if any(not data[k] for k in required):
            flash(
                "Campos obligatorios: placa, marca, tipo, combustible y segmento.",
                "warning",
            )
            return render_template(
                "vehicle_form.html",
                data=data,
                TIPOS=TIPOS,
                COMB=COMB,
                SEGS=SEGS,
                SUCURSALES=sucursales,
            )

        try:
            coll.insert_one(data)
            flash("Vehículo creado.", "success")
            return redirect(
                url_for(
                    "vehicles.list_vehicles",
                    q=q or None,
                    suc=suc or None,
                    per_page=per_page or None,
                    page=page or None,
                )
            )
        except Exception as e:
            flash(f"Error al crear: {e}", "danger")

    return render_template(
        "vehicle_form.html",
        data={},
        TIPOS=TIPOS,
        COMB=COMB,
        SEGS=SEGS,
        SUCURSALES=sucursales,
    )


# ============================================================
# EDITAR
# ============================================================
@vehicles_bp.route("/edit/<placa>", methods=["GET", "POST"])
@role_required("admin")
def edit_vehicle(placa):
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]
    sucursales = _get_sucursales_opts(db)

    v = coll.find_one({"placa": placa.upper()})
    if not v:
        flash("Placa no encontrada.", "warning")
        return redirect(url_for("vehicles.list_vehicles"))

    # Parámetros para regresar a la misma vista
    q = (request.args.get("q") or "")
    suc = (request.args.get("suc") or "").strip()
    per_page = request.args.get("per_page")
    page = request.args.get("page")

    if request.method == "POST":
        upd = {
            "marca": (request.form.get("marca") or "").strip(),
            "tipo": request.form.get("tipo") or "",
            "color": (request.form.get("color") or "").strip(),
            "combustible": request.form.get("combustible") or "",
            "segmento": request.form.get("segmento") or "",
            "modelo": int(request.form.get("modelo") or 0),
            "precio_dia": float(request.form.get("precio_dia") or 0),
            "disponible": True if request.form.get("disponible") == "on" else False,
            "sucursal_slug": (request.form.get("sucursal_slug") or "").strip(),
            "updatedAt": datetime.utcnow(),
        }

        if v.get("fixed_catalog"):
            upd["catalog_activo"] = (
                True if request.form.get("catalog_activo") == "on" else False
            )

        try:
            coll.update_one({"placa": placa.upper()}, {"$set": upd})
            flash("Vehículo actualizado.", "success")
            return redirect(
                url_for(
                    "vehicles.list_vehicles",
                    q=q or None,
                    suc=suc or None,
                    per_page=per_page or None,
                    page=page or None,
                )
            )
        except Exception as e:
            flash(f"Error al actualizar: {e}", "danger")

        v.update(upd)

    return render_template(
        "vehicle_form.html",
        data=v,
        TIPOS=TIPOS,
        COMB=COMB,
        SEGS=SEGS,
        SUCURSALES=sucursales,
    )


# ============================================================
# ELIMINAR
# ============================================================
@vehicles_bp.route("/delete/<placa>", methods=["POST"])
@role_required("admin")
def delete_vehicle(placa):
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]

    q = (request.args.get("q") or "")
    suc = (request.args.get("suc") or "").strip()
    per_page = request.args.get("per_page")
    page = request.args.get("page")

    try:
        coll.delete_one({"placa": placa.upper()})
        flash("Vehículo eliminado.", "info")
    except Exception as e:
        flash(f"Error al eliminar: {e}", "danger")

    return redirect(
        url_for(
            "vehicles.list_vehicles",
            q=q or None,
            suc=suc or None,
            per_page=per_page or None,
            page=page or None,
        )
    )


# ============================================================
# IMPORTAR VEHÍCULOS
# ============================================================
@vehicles_bp.route("/import", methods=["POST"])
@role_required("admin")
def import_vehicles():
    """
    Importa vehículos desde Excel, CSV o JSON.
    Espera:
      - form["fmt"] en {"excel","csv","json"}
      - files["file"] con el archivo
    """
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]

    fmt = (request.form.get("fmt") or "").lower().strip()
    file = request.files.get("file")

    if not file or not fmt:
        flash("Archivo o formato no proporcionado.", "danger")
        return redirect(url_for("vehicles.list_vehicles"))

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
            return redirect(url_for("vehicles.list_vehicles"))
    except Exception as e:
        flash(f"Error al leer el archivo: {e}", "danger")
        return redirect(url_for("vehicles.list_vehicles"))

    df.columns = [str(c).strip().lower() for c in df.columns]

    count_new = 0
    count_upd = 0

    for row in df.to_dict(orient="records"):
        placa_raw = (str(row.get("placa") or "")).strip()
        if not placa_raw:
            continue

        placa = placa_raw.upper()
        now = datetime.utcnow()

        def _int(val, default=0):
            try:
                if val is None or val == "":
                    return default
                return int(val)
            except Exception:
                return default

        def _float(val, default=0.0):
            try:
                if val is None or val == "":
                    return default
                return float(val)
            except Exception:
                return default

        def _bool(val, default=False):
            if val is None:
                return default
            if isinstance(val, bool):
                return val
            s = str(val).strip().lower()
            return s in ("1", "true", "t", "yes", "y", "si", "sí")

        doc_base = {
            "placa": placa,
            "marca": (str(row.get("marca") or "")).strip(),
            "tipo": (str(row.get("tipo") or "")).strip().lower(),
            "color": (str(row.get("color") or "")).strip(),
            "combustible": (str(row.get("combustible") or "")).strip().lower(),
            "segmento": (str(row.get("segmento") or "")).strip().lower(),
            "modelo": _int(row.get("modelo")),
            "precio_dia": _float(row.get("precio_dia")),
            "disponible": _bool(row.get("disponible"), True),
            "sucursal_slug": (str(row.get("sucursal_slug") or "")).strip(),
            "updatedAt": now,
        }

        fixed_catalog = row.get("fixed_catalog")
        fixed_order = row.get("fixed_order")
        catalog_activo = row.get("catalog_activo")

        if fixed_catalog is not None:
            doc_base["fixed_catalog"] = _bool(fixed_catalog, False)
        if fixed_order is not None:
            doc_base["fixed_order"] = _int(fixed_order, None)
        if catalog_activo is not None:
            doc_base["catalog_activo"] = _bool(catalog_activo, False)

        existing = coll.find_one({"placa": placa})

        if existing:
            coll.update_one({"placa": placa}, {"$set": doc_base})
            count_upd += 1
        else:
            if "fixed_catalog" not in doc_base:
                doc_base["fixed_catalog"] = False
            if "fixed_order" not in doc_base:
                doc_base["fixed_order"] = None
            if "catalog_activo" not in doc_base:
                doc_base["catalog_activo"] = False

            doc_base["createdAt"] = now
            coll.insert_one(doc_base)
            count_new += 1

    flash(
        f"Importación completada. Nuevos: {count_new}, actualizados: {count_upd}.",
        "success",
    )
    return redirect(url_for("vehicles.list_vehicles"))


# ============================================================
# EXPORTAR VEHÍCULOS
# ============================================================
@vehicles_bp.route("/export/<fmt>", methods=["GET"])
@role_required("admin")
def export_vehicles(fmt):
    """
    Exporta vehículos del catálogo fijo según filtros actuales (q, suc).
    Formatos soportados:
      - excel  -> .xlsx
      - csv    -> .csv
      - json   -> .json
      - pdf    -> .pdf
    """
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]

    fmt = (fmt or "").lower().strip()

    # Filtros igual que el listado
    suc = (request.args.get("suc") or "").strip()
    base_filter = {"fixed_catalog": True}
    if suc:
        base_filter["sucursal_slug"] = suc

    filtro_busq = _filtro_busqueda()
    if filtro_busq:
        filtro = {"$and": [base_filter, filtro_busq]}
    else:
        filtro = base_filter

    rows = list(coll.find(filtro, projection=PROJ))

    if not rows:
        flash("No hay vehículos para exportar con esos filtros.", "warning")
        return redirect(url_for("vehicles.list_vehicles"))

    def _normalize_doc(d):
        nd = dict(d)
        if isinstance(nd.get("updatedAt"), datetime):
            nd["updatedAt"] = nd["updatedAt"].isoformat()
        return nd

    rows_norm = [_normalize_doc(r) for r in rows]

    # -------- Excel (.xlsx) --------
    if fmt == "excel":
        df = pd.DataFrame(rows_norm)
        output = io.BytesIO()
        # Usar openpyxl para evitar dependencia de xlsxwriter
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Vehiculos")
        output.seek(0)
        return send_file(
            output,
            as_attachment=True,
            download_name="vehiculos.xlsx",
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    # -------- CSV --------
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
            download_name="vehiculos.csv",
            mimetype="text/csv",
        )

    # -------- JSON --------
    elif fmt == "json":
        mem = io.BytesIO(
            json.dumps(rows_norm, ensure_ascii=False, indent=2).encode("utf-8")
        )
        return send_file(
            mem,
            as_attachment=True,
            download_name="vehiculos.json",
            mimetype="application/json",
        )

    # -------- PDF --------
    elif fmt == "pdf":
        try:
            from reportlab.lib.pagesizes import letter, landscape
            from reportlab.pdfgen import canvas
            from reportlab.lib.units import inch
        except ImportError:
            flash(
                "No se pudo generar PDF porque falta el paquete 'reportlab'. "
                "Instálalo con: pip install reportlab",
                "danger",
            )
            return redirect(url_for("vehicles.list_vehicles"))

        buffer = io.BytesIO()
        page_size = landscape(letter)
        c = canvas.Canvas(buffer, pagesize=page_size)
        width, height = page_size

        columns = list(rows_norm[0].keys())

        x_margin = 0.5 * inch
        y_margin = 0.5 * inch
        y = height - y_margin
        col_width = (width - 2 * x_margin) / max(1, len(columns))
        line_height = 0.22 * inch

        c.setFont("Helvetica-Bold", 10)
        for idx, col in enumerate(columns):
            x = x_margin + idx * col_width
            c.drawString(x, y, str(col))
        y -= line_height

        c.setFont("Helvetica", 8)
        for row in rows_norm:
            if y < y_margin:
                c.showPage()
                c.setFont("Helvetica-Bold", 10)
                y = height - y_margin
                for idx, col in enumerate(columns):
                    x = x_margin + idx * col_width
                    c.drawString(x, y, str(col))
                y -= line_height
                c.setFont("Helvetica", 8)

            for idx, col in enumerate(columns):
                x = x_margin + idx * col_width
                val = row.get(col, "")
                c.drawString(x, y, str(val))
            y -= line_height

        c.save()
        buffer.seek(0)
        return send_file(
            buffer,
            as_attachment=True,
            download_name="vehiculos.pdf",
            mimetype="application/pdf",
        )

    else:
        flash("Formato de exportación no soportado.", "danger")
        return redirect(url_for("vehicles.list_vehicles"))
