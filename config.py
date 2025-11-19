from pymongo import MongoClient

MONGO_URI = "mongodb://localhost:27017/"
DB_NAME = "carstripDB"

def get_mongo():
    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
    db = client[DB_NAME]
    return client, db
