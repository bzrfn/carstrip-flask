#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pymongo import MongoClient, DESCENDING
from datetime import datetime
from collections import defaultdict

MONGO_URI = "mongodb://localhost:27017/"
DB_NAME = "carstripDB"
COLL = "Vehiculos"
TARGET = 60

def main():
    client = MongoClient(MONGO_URI)
    db = client[DB_NAME]
    col = db[COLL]

    # Limpia anteriores
    col.update_many(
        {"fixed_catalog": True},
        {"$set": {"fixed_catalog": False}, "$unset": {"fixed_order": "", "_img": ""}}
    )

    all_docs = list(
        col.find({}, {
            "_id": 1, "placa": 1, "marca": 1, "tipo": 1,
            "segmento": 1, "combustible": 1, "modelo": 1, "updatedAt": 1
        }).sort([("updatedAt", DESCENDING), ("_id", DESCENDING)])
    )
    if not all_docs:
        print("No hay vehículos en la base.")
        return

    # Buckets por variedad
    buckets = defaultdict(list)
    for d in all_docs:
        key = (d.get("segmento") or "-", d.get("tipo") or "-", d.get("combustible") or "-")
        buckets[key].append(d)

    # Round-robin por buckets
    ordered = sorted(buckets.items(), key=lambda kv: len(kv[1]), reverse=True)
    iters = [iter(v) for _, v in ordered]
    picked = []
    while len(picked) < TARGET:
        avanc = False
        for it in iters:
            try:
                d = next(it)
                if d["_id"] not in {x["_id"] for x in picked}:
                    picked.append(d)
                    avanc = True
                    if len(picked) >= TARGET:
                        break
            except StopIteration:
                pass
        if not avanc:
            break

    # Relleno si faltan
    chosen = {x["_id"] for x in picked}
    for d in all_docs:
        if len(picked) >= TARGET:
            break
        if d["_id"] not in chosen:
            picked.append(d)

    picked = picked[:TARGET]

    print("=== Catálogo fijo (60) ===")
    for i, d in enumerate(picked, start=1):
        img = f"{i}.jpg"
        col.update_one(
            {"_id": d["_id"]},
            {"$set": {
                "fixed_catalog": True,
                "fixed_order": i,
                "_img": img,
                "updatedAt": d.get("updatedAt")
            }}
        )
        print(f"{i:02d} -> {img} | {d.get('placa','?')} | {d.get('marca','?')} {d.get('tipo','?')} | seg={d.get('segmento','-')} | comb={d.get('combustible','-')} | modelo={d.get('modelo','?')}")

    print("\nSube imágenes como:")
    print("static/img/vehicles/1.jpg ... static/img/vehicles/60.jpg")

if __name__ == "__main__":
    main()
