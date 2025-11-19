# seeds.py (opcional para poblar)
from pymongo import MongoClient
from datetime import datetime

client = MongoClient("mongodb://localhost:27017/")
db = client["carstripDB"]

db["sucursales"].create_index("slug", unique=True, name="uq_slug")
db["sucursales"].create_index([("nombre", 1)], name="ix_nombre")

docs = [
    {"slug":"cdmx-centro","nombre":"CDMX Centro","direccion":"Av. Reforma 1",
     "lat":19.4326,"lng":-99.1332,"telefono":"55-0000-0001",
     "createdAt":datetime.utcnow(),"updatedAt":datetime.utcnow()},
    {"slug":"gdl-centro","nombre":"GDL Centro","direccion":"Av. Juárez 10",
     "lat":20.6597,"lng":-103.3496,"telefono":"33-0000-0002",
     "createdAt":datetime.utcnow(),"updatedAt":datetime.utcnow()},
]
for d in docs:
    db["sucursales"].update_one({"slug": d["slug"]}, {"$setOnInsert": d}, upsert=True)

print("✔ Sucursales seeds listas")
