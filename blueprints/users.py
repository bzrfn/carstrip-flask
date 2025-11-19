# blueprints/users.py
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    current_app,
    flash,
    session,
    send_file,
)
from utils.decorators import role_required
from datetime import datetime, timedelta
import io
import csv
import json
import pandas as pd  # Asegúrate de tener pandas instalado

users_bp = Blueprint("users", __name__, url_prefix="/users")


def _user_filter_from_request():
    """
    Construye el filtro para la colección de usuarios
    según los parámetros de la query string:
      - q: búsqueda por texto (usuario)
      - rol: filtro exacto de rol
      - date_from: fecha desde (YYYY-MM-DD)
      - date_to: fecha hasta (YYYY-MM-DD)
    """
    q = (request.args.get("q") or "").strip()
    rol = (request.args.get("rol") or "").strip()
    date_from_str = (request.args.get("date_from") or "").strip()
    date_to_str = (request.args.get("date_to") or "").strip()

    filtro = {}

    # Texto (usuario)
    if q:
        filtro["usuario"] = {"$regex": q, "$options": "i"}

    # Rol
    if rol:
        filtro["rol"] = rol

    # Rango de fechas sobre createdAt
    created_filter = {}
    if date_from_str:
        try:
            dt_from = datetime.strptime(date_from_str, "%Y-%m-%d")
            created_filter["$gte"] = dt_from
        except Exception:
            pass
    if date_to_str:
        try:
            # sumamos 1 día para que sea inclusivo
            dt_to = datetime.strptime(date_to_str, "%Y-%m-%d") + timedelta(days=1)
            created_filter["$lt"] = dt_to
        except Exception:
            pass

    if created_filter:
        filtro["createdAt"] = created_filter

    return filtro, q, rol, date_from_str, date_to_str


@users_bp.route("/", methods=["GET"])
@role_required("admin")
def admin_list():
    db = current_app.config["MONGO_DB"]
    coll = db["usuarios"]

    # Filtros
    filtro, q, rol, date_from, date_to = _user_filter_from_request()

    rows = list(
        coll.find(
            filtro,
            {"_id": 0, "usuario": 1, "rol": 1, "createdAt": 1},
        ).sort([("usuario", 1)])
    )

    total = len(rows)

    # Opciones de rol (a partir de los existentes en BD)
    roles_cursor = coll.find({}, {"_id": 0, "rol": 1})
    roles_opts = sorted({r.get("rol") for r in roles_cursor if r.get("rol")})

    return render_template(
        "users_admin_list.html",
        rows=rows,
        total=total,
        q=q,
        rol=rol,
        date_from=date_from,
        date_to=date_to,
        roles_opts=roles_opts,
    )


@users_bp.route("/new", methods=["GET", "POST"])
@role_required("admin")
def create_user():
    if request.method == "POST":
        usuario = (request.form.get("usuario") or "").strip()
        password = (request.form.get("password") or "").strip()
        rol = (request.form.get("rol") or "user").strip()
        if not usuario or not password:
            flash("Usuario y contraseña son obligatorios.", "warning")
            return render_template(
                "user_form.html", data={"usuario": usuario, "rol": rol}
            )
        try:
            db = current_app.config["MONGO_DB"]
            db["usuarios"].insert_one(
                {
                    "usuario": usuario,
                    "password": password,  # Nota: para producción, hashea.
                    "rol": rol,
                    "createdAt": datetime.utcnow(),
                }
            )
            flash("Usuario creado.", "success")
            return redirect(url_for("users.admin_list"))
        except Exception as e:
            flash(f"Error: {e}", "danger")
    return render_template("user_form.html", data={})


@users_bp.route("/edit/<usuario>", methods=["GET", "POST"])
@role_required("admin")
def edit_user(usuario):
    db = current_app.config["MONGO_DB"]
    u = db["usuarios"].find_one(
        {"usuario": usuario}, {"_id": 0, "usuario": 1, "rol": 1}
    )
    if not u:
        flash("Usuario no encontrado.", "warning")
        return redirect(url_for("users.admin_list"))

    if request.method == "POST":
        nuevo_password = (request.form.get("password") or "").strip()
        rol = (request.form.get("rol") or "user").strip()
        upd = {"rol": rol}
        if nuevo_password:
            upd["password"] = nuevo_password  # En prod, hashea.
        db["usuarios"].update_one({"usuario": usuario}, {"$set": upd})
        flash("Usuario actualizado.", "success")
        return redirect(url_for("users.admin_list"))

    return render_template("user_form.html", data=u)


@users_bp.route("/delete/<usuario>", methods=["POST"])
@role_required("admin")
def delete_user(usuario):
    db = current_app.config["MONGO_DB"]
    if session.get("usuario") == usuario:
        flash("No puedes eliminar tu propia cuenta activa.", "warning")
        return redirect(url_for("users.admin_list"))
    db["usuarios"].delete_one({"usuario": usuario})
    flash("Usuario eliminado.", "info")
    return redirect(url_for("users.admin_list"))


# ============================================================
# IMPORTAR USUARIOS
# ============================================================
@users_bp.route("/import", methods=["POST"])
@role_required("admin")
def import_users():
    """
    Importa usuarios desde Excel o CSV.
    Espera:
      - form["fmt"] en {"excel","csv"}
      - files["file"] con el archivo
    Columnas esperadas (en minúsculas):
      - usuario (obligatorio)
      - password
      - rol
      - createdat (opcional; si no viene, se usa ahora)
    """
    db = current_app.config["MONGO_DB"]
    coll = db["usuarios"]

    fmt = (request.form.get("fmt") or "").lower().strip()
    file = request.files.get("file")

    if not file or not fmt:
        flash("Archivo o formato no proporcionado.", "danger")
        return redirect(url_for("users.admin_list"))

    try:
        if fmt == "excel":
            df = pd.read_excel(file)
        elif fmt == "csv":
            df = pd.read_csv(file)
        else:
            flash("Formato de importación no soportado para usuarios.", "danger")
            return redirect(url_for("users.admin_list"))
    except Exception as e:
        flash(f"Error al leer el archivo de usuarios: {e}", "danger")
        return redirect(url_for("users.admin_list"))

    # Normalizar columnas
    df.columns = [str(c).strip().lower() for c in df.columns]

    count_new = 0
    count_upd = 0

    for row in df.to_dict(orient="records"):
        usuario_raw = (str(row.get("usuario") or "")).strip()
        if not usuario_raw:
            continue

        usuario = usuario_raw
        password = (str(row.get("password") or "")).strip()
        rol = (str(row.get("rol") or "user")).strip() or "user"
        created_at_val = row.get("createdat") or row.get("created_at")

        now = datetime.utcnow()

        created_at = now
        # Intentamos parsear fecha si viene como texto
        if isinstance(created_at_val, str):
            try:
                created_at = datetime.fromisoformat(created_at_val)
            except Exception:
                created_at = now
        elif isinstance(created_at_val, datetime):
            created_at = created_at_val

        existing = coll.find_one({"usuario": usuario})

        # Construir documento base para upsert
        doc_base = {
            "usuario": usuario,
            "rol": rol,
        }
        if password:
            doc_base["password"] = password

        if existing:
            # Actualizar (no tocamos createdAt salvo que venga explícito)
            update_fields = dict(doc_base)
            # Si quieres permitir actualizar createdAt desde archivo, descomenta:
            # update_fields["createdAt"] = created_at
            coll.update_one({"usuario": usuario}, {"$set": update_fields})
            count_upd += 1
        else:
            doc_base["password"] = password or "changeme"
            doc_base["createdAt"] = created_at
            coll.insert_one(doc_base)
            count_new += 1

    flash(
        f"Importación de usuarios completada. Nuevos: {count_new}, actualizados: {count_upd}.",
        "success",
    )
    return redirect(url_for("users.admin_list"))


# ============================================================
# EXPORTAR USUARIOS
# ============================================================
@users_bp.route("/export/<fmt>", methods=["GET"])
@role_required("admin")
def export_users(fmt):
    """
    Exporta usuarios según filtros actuales (q, rol, date_from, date_to).
    Formatos soportados:
      - excel  -> .xlsx
      - csv    -> .csv
      - json   -> .json
      - pdf    -> .pdf
    OJO: aquí también se exporta el campo 'password' tal como está en BD.
    En un entorno real con contraseñas hasheadas, NO se debería exportar.
    """
    db = current_app.config["MONGO_DB"]
    coll = db["usuarios"]

    fmt = (fmt or "").lower().strip()

    # Filtros igual que el listado
    filtro, q, rol, date_from, date_to = _user_filter_from_request()

    rows = list(
        coll.find(
            filtro,
            {"_id": 0, "usuario": 1, "rol": 1, "password": 1, "createdAt": 1},
        ).sort([("usuario", 1)])
    )

    if not rows:
        flash("No hay usuarios para exportar con esos filtros.", "warning")
        return redirect(url_for("users.admin_list"))

    def _normalize_doc(d):
        nd = dict(d)
        if isinstance(nd.get("createdAt"), datetime):
            nd["createdAt"] = nd["createdAt"].isoformat()
        return nd

    rows_norm = [_normalize_doc(r) for r in rows]

    # -------- Excel (.xlsx) --------
    if fmt == "excel":
        df = pd.DataFrame(rows_norm)
        output = io.BytesIO()
        # usamos openpyxl como en vehículos
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Usuarios")
        output.seek(0)
        return send_file(
            output,
            as_attachment=True,
            download_name="usuarios.xlsx",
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
            download_name="usuarios.csv",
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
            download_name="usuarios.json",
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
            return redirect(url_for("users.admin_list"))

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
            download_name="usuarios.pdf",
            mimetype="application/pdf",
        )

    else:
        flash("Formato de exportación no soportado para usuarios.", "danger")
        return redirect(url_for("users.admin_list"))
