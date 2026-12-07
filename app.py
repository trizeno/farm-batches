"""Trizeno — see README.md. Python 3.9+ standard library only."""
# ---------------------------------------------------------------------------
# Minimal HTTP/JSON plumbing (Python standard library only, no randomness).
# ---------------------------------------------------------------------------
import argparse
import json
import re
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer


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


def make_handler(routes, store):
    compiled = [(m, re.compile("^" + p + "$"), fn) for m, p, fn in routes]

    class Handler(BaseHTTPRequestHandler):
        server_version = "Trizeno/1.0"

        def log_message(self, fmt, *args):  # keep output quiet and deterministic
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

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return Handler


def make_server(routes, store_factory, seed_fn, port, seed):
    store = store_factory()
    if seed:
        seed_fn(store)
    return HTTPServer(("127.0.0.1", port), make_handler(routes, store))


def main(name, routes, store_factory, seed_fn, default_port):
    ap = argparse.ArgumentParser(description=name)
    ap.add_argument("--port", type=int, default=default_port)
    ap.add_argument("--seed", action="store_true", help="load the deterministic sample data")
    args = ap.parse_args()
    srv = make_server(routes, store_factory, seed_fn, args.port, args.seed)
    print(f"{name} listening on http://127.0.0.1:{args.port} (seed={'on' if args.seed else 'off'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


# ---------------------------------------------------------------------------
# Domain: ONE-TO-MANY  —  Farm  ->  Milk Batches
# A farm produces many batches; every batch belongs to exactly one farm.
# A farm can deliver at most one batch per (date, shift).
# ---------------------------------------------------------------------------

SHIFTS = ("AM", "PM")


class Store:
    def __init__(self):
        self.farms = {}     # farm_id -> farm
        self.batches = {}   # batch_id -> batch
        self.next_farm = 1
        self.next_batch = 1


def create_farm(store, body):
    farm = {
        "farm_id": f"FARM-{store.next_farm:03d}",
        "name": field(body, "name", "str"),
        "village": field(body, "village", "str"),
        "herd_size": field(body, "herd_size", "non_negative_int"),
    }
    store.next_farm += 1
    store.farms[farm["farm_id"]] = farm
    return 201, farm


def list_farms(store, body):
    return 200, {"farms": list(store.farms.values())}


def get_farm(store, farm_id, body):
    if farm_id not in store.farms:
        raise not_found("farm", farm_id)
    return 200, store.farms[farm_id]


def batches_of(store, farm_id):
    return [b for b in store.batches.values() if b["farm_id"] == farm_id]


def create_batch(store, farm_id, body):
    get_farm(store, farm_id, body)
    collected_on = field(body, "collected_on", "date")
    shift = field(body, "shift", "str").upper()
    if shift not in SHIFTS:
        raise ApiError(400, "validation_error", "'shift' must be 'AM' or 'PM'")
    volume = field(body, "volume_liters", "positive")
    for b in batches_of(store, farm_id):
        if b["collected_on"] == collected_on and b["shift"] == shift:
            raise ApiError(409, "duplicate_batch",
                           f"{farm_id} already delivered batch {b['batch_id']} for {collected_on} {shift}")
    batch = {
        "batch_id": f"BATCH-{store.next_batch:04d}",
        "farm_id": farm_id,
        "collected_on": collected_on,
        "shift": shift,
        "volume_liters": volume,
    }
    store.next_batch += 1
    store.batches[batch["batch_id"]] = batch
    return 201, batch


def list_farm_batches(store, farm_id, body):
    get_farm(store, farm_id, body)
    return 200, {"farm_id": farm_id, "batches": batches_of(store, farm_id)}


def list_batches(store, body):
    return 200, {"batches": list(store.batches.values())}


def get_batch(store, batch_id, body):
    if batch_id not in store.batches:
        raise not_found("batch", batch_id)
    return 200, store.batches[batch_id]


def lineage_from_farm(store, farm_id, body):
    farm = get_farm(store, farm_id, body)[1]
    batches = batches_of(store, farm_id)
    return 200, {
        "relationship": "one-to-many",
        "farm": farm,
        "batches": batches,
        "batch_count": len(batches),
        "total_volume_liters": r2(sum(b["volume_liters"] for b in batches)),
    }


def lineage_from_batch(store, batch_id, body):
    batch = get_batch(store, batch_id, body)[1]
    return 200, {"relationship": "one-to-many", "batch": batch, "farm": store.farms[batch["farm_id"]]}


def health(store, body):
    return 200, {"status": "ok", "app": "trizeno-farm-batches", "relationship": "one-to-many"}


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


def create_server(port=8002, seed_data=False):
    return make_server(ROUTES, Store, seed, port, seed_data)


if __name__ == "__main__":
    main("Trizeno Farm Batches (one-to-many)", ROUTES, Store, seed, 8002)
