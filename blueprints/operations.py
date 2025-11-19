# blueprints/operations.py
from flask import Blueprint, render_template, current_app, request
from utils.decorators import role_required
from bson.son import SON

operations_bp = Blueprint("operations", __name__, url_prefix="/operations")


@operations_bp.route("/", methods=["GET"])
@role_required("admin")
def index():
    """
    KPIs y reportes rápidos basados en la colección Vehiculos (solo ADMIN),
    usando únicamente el catálogo fijo (los ~60 vehículos definidos).
    """
    db = current_app.config["MONGO_DB"]
    coll = db["Vehiculos"]

    # ===== Filtros opcionales desde la UI =====
    q = (request.args.get("q") or "").strip()
    tipo = (request.args.get("tipo") or "").strip().lower()
    comb = (request.args.get("comb") or "").strip().lower()
    seg = (request.args.get("seg") or "").strip().lower()

    # ===== Siempre trabajar solo con el catálogo fijo =====
    # Base: solo vehículos del catálogo fijo y activos en catálogo
    conds = [
        {"fixed_catalog": True},
        {"catalog_activo": True},
    ]

    # Texto libre
    if q:
        conds.append(
            {
                "$or": [
                    {"placa": {"$regex": q, "$options": "i"}},
                    {"marca": {"$regex": q, "$options": "i"}},
                    {"tipo": {"$regex": q, "$options": "i"}},
                    {"color": {"$regex": q, "$options": "i"}},
                ]
            }
        )

    # Tipo
    if tipo:
        conds.append({"tipo": tipo})

    # Combustible
    if comb:
        conds.append({"combustible": comb})

    # Segmento
    if seg:
        conds.append({"segmento": seg})

    # Filtro final (siempre incluye catálogo fijo)
    filtro = {"$and": conds} if conds else {}

    # ===== Pipeline de agregación para KPIs =====
    kpi_pipeline = [
        {"$match": filtro or {}},
        {
            "$facet": {
                "basic": [
                    {
                        "$group": {
                            "_id": None,
                            "total": {"$sum": 1},
                            "disponibles": {
                                "$sum": {"$cond": ["$disponible", 1, 0]}
                            },
                            "precio_prom": {"$avg": "$precio_dia"},
                            "precio_min": {"$min": "$precio_dia"},
                            "precio_max": {"$max": "$precio_dia"},
                        }
                    },
                ],
                "por_tipo": [
                    {"$group": {"_id": "$tipo", "n": {"$sum": 1}}},
                    {"$sort": SON([("n", -1), ("_id", 1)])},
                ],
                "por_comb": [
                    {"$group": {"_id": "$combustible", "n": {"$sum": 1}}},
                    {"$sort": SON([("n", -1), ("_id", 1)])},
                ],
                "por_seg": [
                    {"$group": {"_id": "$segmento", "n": {"$sum": 1}}},
                    {"$sort": SON([("n", -1), ("_id", 1)])},
                ],
                "top_marcas": [
                    {
                        "$group": {
                            "_id": "$marca",
                            "n": {"$sum": 1},
                            "avg_precio": {"$avg": "$precio_dia"},
                        }
                    },
                    {"$sort": SON([("n", -1), ("_id", 1)])},
                    {"$limit": 20},
                ],
                "rangos_precio": [
                    {
                        "$bucket": {
                            "groupBy": "$precio_dia",
                            "boundaries": [0, 500, 1000, 1500, 2000, 3000, 5000, 10000],
                            "default": "≥10000",
                            "output": {"count": {"$sum": 1}},
                        }
                    },
                    {"$sort": SON([("_id", 1)])},
                ],
            }
        },
        {
            "$project": {
                "basic": {"$arrayElemAt": ["$basic", 0]},
                "por_tipo": 1,
                "por_comb": 1,
                "por_seg": 1,
                "top_marcas": 1,
                "rangos_precio": 1,
            }
        },
    ]

    # Con solo ~60 registros esto vuela, pero dejamos aggregate igual
    kpis = list(coll.aggregate(kpi_pipeline))
    k = kpis[0] if kpis else {}

    basic = k.get("basic") or {
        "total": 0,
        "disponibles": 0,
        "precio_prom": None,
        "precio_min": None,
        "precio_max": None,
    }
    total = int(basic.get("total") or 0)
    disponibles = int(basic.get("disponibles") or 0)
    ocupacion = (1 - (disponibles / total)) * 100 if total else 0.0

    return render_template(
        "operations_index.html",
        total=total,
        disponibles=disponibles,
        ocupacion=ocupacion,
        precio_prom=basic.get("precio_prom"),
        precio_min=basic.get("precio_min"),
        precio_max=basic.get("precio_max"),
        por_tipo=k.get("por_tipo") or [],
        por_comb=k.get("por_comb") or [],
        por_seg=k.get("por_seg") or [],
        top_marcas=k.get("top_marcas") or [],
        rangos_precio=k.get("rangos_precio") or [],
        q=q,
        tipo=tipo,
        comb=comb,
        seg=seg,
    )
