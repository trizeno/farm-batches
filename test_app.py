"""Tests for this app. Run with:  python -m unittest -v

By default the tests use `mongomock` (an in-memory MongoDB stand-in), so no
server is needed. Set TRIZENO_TEST_MONGODB_URI to run them against a real
MongoDB instead; they then use (and drop) the database named in TEST_DB.
"""
import json
import os
import threading
import unittest
import urllib.error
import urllib.request

from app import DEFAULT_DB, ROUTES, Store, build_server, seed

TEST_DB = DEFAULT_DB + "_test"


def open_test_db():
    uri = os.environ.get("TRIZENO_TEST_MONGODB_URI")
    if uri:
        from pymongo import MongoClient
        return MongoClient(uri, serverSelectionTimeoutMS=10000)[TEST_DB]
    import mongomock
    return mongomock.MongoClient()[TEST_DB]


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = open_test_db()

    @classmethod
    def tearDownClass(cls):
        cls.db.client.drop_database(TEST_DB)

    def setUp(self):
        self.store = Store(self.db)
        self.store.reset()
        seed(self.store)
        self.server = build_server(ROUTES, self.store, port=0)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


class OneToManyTest(ApiTest):
    def test_health(self):
        self.assertEqual(self.call("GET", "/health")[1]["relationship"], "one-to-many")

    def test_farm_lineage_lists_children(self):
        s, b = self.call("GET", "/lineage/farm/FARM-001")
        self.assertEqual(s, 200)
        self.assertEqual([x["batch_id"] for x in b["batches"]], ["BATCH-0001", "BATCH-0002", "BATCH-0003"])
        self.assertEqual((b["batch_count"], b["total_volume_liters"]), (3, 630.0))

    def test_batch_lineage_points_to_single_parent(self):
        b = self.call("GET", "/lineage/batch/BATCH-0004")[1]
        self.assertEqual(b["farm"]["farm_id"], "FARM-002")

    def test_duplicate_shift_rejected(self):
        s, b = self.call("POST", "/farms/FARM-001/batches",
                         {"collected_on": "2026-12-01", "shift": "AM", "volume_liters": 10})
        self.assertEqual((s, b["error"]["code"]), (409, "duplicate_batch"))

    def test_create_batch_and_errors(self):
        s, b = self.call("POST", "/farms/FARM-002/batches",
                         {"collected_on": "2026-12-02", "shift": "am", "volume_liters": 150})
        self.assertEqual((s, b["batch_id"], b["shift"]), (201, "BATCH-0006", "AM"))
        self.assertEqual(self.call("POST", "/farms/FARM-404/batches",
                                   {"collected_on": "2026-12-02", "shift": "AM", "volume_liters": 1})[0], 404)
        self.assertEqual(self.call("POST", "/farms/FARM-001/batches",
                                   {"collected_on": "2026-12-09", "shift": "NOON", "volume_liters": 1})[0], 400)


if __name__ == "__main__":
    unittest.main()
