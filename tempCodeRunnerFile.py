# app.py
from flask import Flask, render_template, redirect, url_for, session
from pymongo import MongoClient
from blueprints.auth import auth_bp
from blueprints.vehicles import vehicles_bp
from blueprints.reports import reports_bp  # si ya tienes reports

def create_app():
    app = Flask(__name__)
    app.secret_key = "dev-secret"  # cambia en prod
    client = MongoClient("mongodb://localhost:27017/")
    app.config["MONGO_CLIENT"] = client
    app.config["MONGO_DB"] = client["carstripDB"]

    app.register_blueprint(auth_bp)
    app.register_blueprint(vehicles_bp)
    app.register_blueprint(reports_bp)

    @app.route("/")
    def index():
        return redirect(url_for("auth.login")) if "usuario" not in session else redirect(url_for("home.index"))

    # Home sencillo
    from blueprints.home import home_bp
    app.register_blueprint(home_bp)

    return app

if __name__ == "__main__":
    app = create_app()
    app.run(debug=True)
