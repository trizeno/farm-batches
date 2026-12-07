"""Trizeno — see README.md. Python 3.9+, data persisted in MongoDB (pymongo)."""
# ---------------------------------------------------------------------------
# HTTP/JSON plumbing and MongoDB helpers. No randomness, no clock reads.
# ---------------------------------------------------------------------------
import argparse
import json
import os
import re
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

DEFAULT_MONGODB_URI = "mongodb://localhost:27017"
HIDDEN = {"_id": 0, "_seq": 0}   # internal fields never returned by the API


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def not_found(kind, ident):
    return ApiError(404, "not_found", f"{kind} '{ident}' does not exist")


def field(body, name, kind):
    """Read and validate one required field from a JSON body."""
    if name not in body:
        raise ApiError(400, "validation_error", f"'{name}' is required")
    value = body[name]
    if kind == "str":
        if not isinstance(value, str) or not value.strip():
            raise ApiError(400, "validation_error", f"'{name}' must be a non-empty string")
        return value.strip()
    if kind == "date":
        try:
            return date.fromisoformat(value).isoformat()
        except (TypeError, ValueError):
            raise ApiError(400, "validation_error", f"'{name}' must be a date in YYYY-MM-DD format")
    if kind in ("positive", "percent", "non_negative_int"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ApiError(400, "validation_error", f"'{name}' must be a number")
        if kind == "positive" and value <= 0:
            raise ApiError(400, "validation_error", f"'{name}' must be greater than 0")
        if kind == "percent" and not 0 <= value <= 100:
            raise ApiError(400, "validation_error", f"'{name}' must be between 0 and 100")
        if kind == "non_negative_int" and (not isinstance(value, int) or value < 0):
            raise ApiError(400, "validation_error", f"'{name}' must be a whole number >= 0")
        return round(float(value), 2) if kind != "non_negative_int" else value
    raise ValueError(kind)


def r2(x):
    return round(x + 0.0, 2)


class MongoStore:
    """Thin layer over one MongoDB database.

    * Every document's `_id` is its business id (e.g. BATCH-0001).
    * `_seq` keeps creation order; lists are sorted by it.
    * Ids come from the `counters` collection ($inc), so they are sequential
      and survive restarts.
    """
    COLLECTIONS = ()

    def __init__(self, db):
        self.db = db
        self.ensure_indexes()

    def ensure_indexes(self):
        pass

    def reset(self):
        for name in self.COLLECTIONS + ("counters",):
            self.db[name].drop()
        self.ensure_indexes()

    def next_seq(self, counter):
        doc = self.db.counters.find_one_and_update(
            {"_id": counter}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER)
        return doc["seq"]

    def insert(self, collection, doc_id, seq, doc):
        self.db[collection].insert_one(dict(doc, _id=doc_id, _seq=seq))
        return doc

    def get(self, collection, doc_id):
        return self.db[collection].find_one({"_id": doc_id}, HIDDEN)

    def find(self, collection, query=None):
        return list(self.db[collection].find(query or {}, HIDDEN).sort("_seq", 1))


def make_handler(routes, store):
    compiled = [(m, re.compile("^" + p + "$"), fn) for m, p, fn in routes]

    class Handler(BaseHTTPRequestHandler):
        server_version = "Trizeno/1.1"

        def log_message(self, fmt, *args):  # keep output quiet
            pass

        def _send(self, status, payload):
            data = json.dumps(payload, indent=2).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _dispatch(self, method):
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            try:
                allowed = False
                for m, rx, fn in compiled:
                    match = rx.match(path)
                    if not match:
                        continue
                    allowed = True
                    if m != method:
                        continue
                    body = {}
                    if method == "POST":
                        length = int(self.headers.get("Content-Length") or 0)
                        raw = self.rfile.read(length) if length else b"{}"
                        try:
                            body = json.loads(raw or b"{}")
                        except json.JSONDecodeError:
                            raise ApiError(400, "invalid_json", "request body must be valid JSON")
                        if not isinstance(body, dict):
                            raise ApiError(400, "invalid_json", "request body must be a JSON object")
                    status, payload = fn(store, *match.groups(), body=body)
                    return self._send(status, payload)
                if allowed:
                    raise ApiError(405, "method_not_allowed", f"{method} is not allowed on {path}")
                raise ApiError(404, "not_found", f"no route for {path}")
            except ApiError as e:
                self._send(e.status, {"error": {"code": e.code, "message": e.message}})
            except PyMongoError as e:
                self._send(503, {"error": {"code": "database_unavailable",
                                           "message": f"MongoDB error: {e.__class__.__name__}"}})

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return Handler


def build_server(routes, store, port, host="127.0.0.1"):
    return HTTPServer((host, port), make_handler(routes, store))


def main(name, routes, store_cls, seed_fn, default_port, default_db):
    ap = argparse.ArgumentParser(description=name)
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", default_port)))
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    ap.add_argument("--mongodb-uri", default=os.environ.get("MONGODB_URI", DEFAULT_MONGODB_URI))
    ap.add_argument("--db", default=os.environ.get("MONGODB_DB", default_db))
    ap.add_argument("--seed", action="store_true",
                    help="DROP this app's collections, then load the deterministic sample data")
    args = ap.parse_args()
    client = MongoClient(args.mongodb_uri, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")  # fail fast if MongoDB is unreachable
    store = store_cls(client[args.db])
    if args.seed:
        store.reset()
        seed_fn(store)
    srv = build_server(routes, store, args.port, args.host)
    print(f"{name} listening on http://{args.host}:{args.port} "
          f"(db={args.db}, seed={'on' if args.seed else 'off'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ---------------------------------------------------------------------------
# Domain: ONE-TO-MANY  —  Farm  ->  Milk Batches
# A farm produces many batches; every batch stores exactly one farm_id.
# A farm can deliver at most one batch per (date, shift): unique index.
# ---------------------------------------------------------------------------

DEFAULT_DB = "trizeno_farm_batches"
SHIFTS = ("AM", "PM")


class Store(MongoStore):
    COLLECTIONS = ("farms", "batches")

    def ensure_indexes(self):
        self.db.batches.create_index([("farm_id", 1), ("collected_on", 1), ("shift", 1)], unique=True)


def create_farm(store, body):
    farm = {
        "name": field(body, "name", "str"),
        "village": field(body, "village", "str"),
        "herd_size": field(body, "herd_size", "non_negative_int"),
    }
    seq = store.next_seq("farm")
    farm = {"farm_id": f"FARM-{seq:03d}", **farm}
    return 201, store.insert("farms", farm["farm_id"], seq, farm)


def list_farms(store, body):
    return 200, {"farms": store.find("farms")}


def get_farm(store, farm_id, body):
    farm = store.get("farms", farm_id)
    if farm is None:
        raise not_found("farm", farm_id)
    return 200, farm


def create_batch(store, farm_id, body):
    get_farm(store, farm_id, body)
    collected_on = field(body, "collected_on", "date")
    shift = field(body, "shift", "str").upper()
    if shift not in SHIFTS:
        raise ApiError(400, "validation_error", "'shift' must be 'AM' or 'PM'")
    volume = field(body, "volume_liters", "positive")
    key = {"farm_id": farm_id, "collected_on": collected_on, "shift": shift}
    existing = store.db.batches.find_one(key, HIDDEN)
    if existing:
        raise ApiError(409, "duplicate_batch",
                       f"{farm_id} already delivered batch {existing['batch_id']} for {collected_on} {shift}")
    seq = store.next_seq("batch")
    batch = {"batch_id": f"BATCH-{seq:04d}", **key, "volume_liters": volume}
    try:
        store.insert("batches", batch["batch_id"], seq, batch)
    except DuplicateKeyError:
        raise ApiError(409, "duplicate_batch", f"{farm_id} already delivered a batch for {collected_on} {shift}")
    return 201, batch


def list_farm_batches(store, farm_id, body):
    get_farm(store, farm_id, body)
    return 200, {"farm_id": farm_id, "batches": store.find("batches", {"farm_id": farm_id})}


def list_batches(store, body):
    return 200, {"batches": store.find("batches")}


def get_batch(store, batch_id, body):
    batch = store.get("batches", batch_id)
    if batch is None:
        raise not_found("batch", batch_id)
    return 200, batch


def lineage_from_farm(store, farm_id, body):
    farm = get_farm(store, farm_id, body)[1]
    batches = store.find("batches", {"farm_id": farm_id})
    return 200, {
        "relationship": "one-to-many",
        "farm": farm,
        "batches": batches,
        "batch_count": len(batches),
        "total_volume_liters": r2(sum(b["volume_liters"] for b in batches)),
    }


def lineage_from_batch(store, batch_id, body):
    batch = get_batch(store, batch_id, body)[1]
    return 200, {"relationship": "one-to-many", "batch": batch, "farm": store.get("farms", batch["farm_id"])}


def health(store, body):
    store.db.command("ping")
    return 200, {"status": "ok", "app": "trizeno-farm-batches", "relationship": "one-to-many",
                 "database": "mongodb"}


ROUTES = [
    ("GET", r"/health", health),
    ("POST", r"/farms", create_farm),
    ("GET", r"/farms", list_farms),
    ("GET", r"/farms/([^/]+)", get_farm),
    ("POST", r"/farms/([^/]+)/batches", create_batch),
    ("GET", r"/farms/([^/]+)/batches", list_farm_batches),
    ("GET", r"/batches", list_batches),
    ("GET", r"/batches/([^/]+)", get_batch),
    ("GET", r"/lineage/farm/([^/]+)", lineage_from_farm),
    ("GET", r"/lineage/batch/([^/]+)", lineage_from_batch),
]


def seed(store):
    """Deterministic sample data: two farms, five batches."""
    create_farm(store, {"name": "Green Meadow Dairy", "village": "Anand", "herd_size": 40})
    create_farm(store, {"name": "Sunrise Cattle Farm", "village": "Kheda", "herd_size": 25})
    for farm_id, day, shift, vol in [
        ("FARM-001", "2026-12-01", "AM", 220), ("FARM-001", "2026-12-01", "PM", 180),
        ("FARM-001", "2026-12-02", "AM", 230), ("FARM-002", "2026-12-01", "AM", 140),
        ("FARM-002", "2026-12-01", "PM", 120),
    ]:
        create_batch(store, farm_id, body={"collected_on": day, "shift": shift, "volume_liters": vol})


if __name__ == "__main__":
    main("Trizeno Farm Batches (one-to-many)", ROUTES, Store, seed, 8002, DEFAULT_DB)
