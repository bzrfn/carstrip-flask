# blueprints/reports.py
from flask import Blueprint, render_template, request, redirect, url_for, session, current_app, flash
from math import ceil

reports_bp = Blueprint("reports", __name__, url_prefix="/reports")

def _require_login():
    if "usuario" not in session:
        return False, redirect(url_for("auth.login"))
    return True, None

# ----- Lista de operaciones disponibles -----
OPERATIONS = [
    # (clave, etiqueta legible, tipo_resultado)
    ("total_vehiculos",         "Total de Vehículos",                      "number"),
    ("disponibles",             "Vehículos Disponibles",                   "number"),
    ("no_disponibles",          "Vehículos No Disponibles",                "number"),
    ("conteo_por_tipo",         "Conteo por Tipo",                         "table"),
    ("conteo_por_combustible",  "Conteo por Combustible",                  "table"),
    ("precio_promedio_global",  "Precio Promedio Global (por día)",        "number"),
    ("precio_promedio_por_tipo","Precio Promedio por Tipo (por día)",      "table"),
    ("top_marcas",              "Top 10 Marcas por Cantidad",              "table"),
    ("precio_min_max_por_tipo", "Precio Mín/Máx por Tipo (por día)",       "table"),
    ("porcentaje_disponibles",  "Porcentaje de Disponibles",               "percent"),
]

def _coll():
    # Usa la colección con V mayúscula como pediste
    return current_app.config["MONGO_DB"]["Vehiculos"]

# --------- Handlers de cada operación (devuelven (tipo, datos)) ---------

def op_total_vehiculos():
    total = _coll().estimated_document_count()
    return ("number", total)

def op_disponibles():
    total = _coll().count_documents({"disponible": True})
    return ("number", total)

def op_no_disponibles():
    total = _coll().count_documents({"disponible": False})
    return ("number", total)

def op_conteo_por_tipo():
    pipe = [
        {"$group": {"_id": "$tipo", "cantidad": {"$sum": 1}}},
        {"$project": {"_id": 0, "tipo": {"$ifNull": ["$_id", "N/D"]}, "cantidad": 1}},
        {"$sort": {"cantidad": -1, "tipo": 1}}
    ]
    rows = list(_coll().aggregate(pipe))
    return ("table", {"headers": ["Tipo", "Cantidad"], "rows": [[r["tipo"], r["cantidad"]] for r in rows]})

def op_conteo_por_combustible():
    pipe = [
        {"$group": {"_id": "$combustible", "cantidad": {"$sum": 1}}},
        {"$project": {"_id": 0, "combustible": {"$ifNull": ["$_id", "N/D"]}, "cantidad": 1}},
        {"$sort": {"cantidad": -1, "combustible": 1}}
    ]
    rows = list(_coll().aggregate(pipe))
    return ("table", {"headers": ["Combustible", "Cantidad"], "rows": [[r["combustible"], r["cantidad"]] for r in rows]})

def op_precio_promedio_global():
    pipe = [
        {"$match": {"precio_dia": {"$type": "number"}}},
        {"$group": {"_id": None, "avg": {"$avg": "$precio_dia"}}}
    ]
    doc = next(_coll().aggregate(pipe), None)
    avg = round(doc["avg"], 2) if doc and doc.get("avg") is not None else 0
    return ("number_money", avg)

def op_precio_promedio_por_tipo():
    pipe = [
        {"$match": {"precio_dia": {"$type": "number"}}},
        {"$group": {"_id": "$tipo", "avg": {"$avg": "$precio_dia"}, "n": {"$sum": 1}}},
        {"$project": {"_id": 0, "tipo": {"$ifNull": ["$_id", "N/D"]}, "promedio": {"$round": ["$avg", 2]}, "n": 1}},
        {"$sort": {"promedio": -1, "tipo": 1}}
    ]
    rows = list(_coll().aggregate(pipe))
    return ("table", {"headers": ["Tipo", "Promedio ($/día)", "N"], "rows": [[r["tipo"], r["promedio"], r["n"]] for r in rows]})

def op_top_marcas():
    pipe = [
        {"$group": {"_id": "$marca", "cantidad": {"$sum": 1}}},
        {"$project": {"_id": 0, "marca": {"$ifNull": ["$_id", "N/D"]}, "cantidad": 1}},
        {"$sort": {"cantidad": -1, "marca": 1}},
        {"$limit": 10}
    ]
    rows = list(_coll().aggregate(pipe))
    return ("table", {"headers": ["Marca", "Cantidad"], "rows": [[r["marca"], r["cantidad"]] for r in rows]})

def op_precio_min_max_por_tipo():
    pipe = [
        {"$match": {"precio_dia": {"$type": "number"}}},
        {"$group": {
            "_id": "$tipo",
            "min": {"$min": "$precio_dia"},
            "max": {"$max": "$precio_dia"},
            "n": {"$sum": 1}
        }},
        {"$project": {
            "_id": 0,
            "tipo": {"$ifNull": ["$_id", "N/D"]},
            "min": {"$round": ["$min", 2]},
            "max": {"$round": ["$max", 2]},
            "n": 1
        }},
        {"$sort": {"tipo": 1}}
    ]
    rows = list(_coll().aggregate(pipe))
    return ("table", {"headers": ["Tipo", "Mín ($/día)", "Máx ($/día)", "N"], "rows": [[r["tipo"], r["min"], r["max"], r["n"]] for r in rows]})

def op_porcentaje_disponibles():
    total = _coll().estimated_document_count()
    disp = _coll().count_documents({"disponible": True})
    pct = (disp / total * 100) if total else 0
    return ("percent", round(pct, 2))

# Mapa clave → función
OPS_FUN = {
    "total_vehiculos":          op_total_vehiculos,
    "disponibles":              op_disponibles,
    "no_disponibles":           op_no_disponibles,
    "conteo_por_tipo":          op_conteo_por_tipo,
    "conteo_por_combustible":   op_conteo_por_combustible,
    "precio_promedio_global":   op_precio_promedio_global,
    "precio_promedio_por_tipo": op_precio_promedio_por_tipo,
    "top_marcas":               op_top_marcas,
    "precio_min_max_por_tipo":  op_precio_min_max_por_tipo,
    "porcentaje_disponibles":   op_porcentaje_disponibles,
}

@reports_bp.route("/", methods=["GET", "POST"])
def index():
    ok, resp = _require_login()
    if not ok: return resp

    # op seleccionada por querystring o por POST del formulario
    op = request.values.get("op") or ""
    selected = None
    result_type, result_data = None, None

    if op:
        if op in OPS_FUN:
            result_type, result_data = OPS_FUN[op]()
            selected = op
        else:
            flash("Operación no válida.", "warning")

    return render_template(
        "reports.html",
        operations=OPERATIONS,
        selected=selected,
        result_type=result_type,
        result_data=result_data
    )
