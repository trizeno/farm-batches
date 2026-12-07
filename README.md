# Trizeno Farm Batches — one-to-many lineage

A small, deterministic HTTP service backed by MongoDB for **Trizeno**, a milk production and distribution system.
It demonstrates a **one-to-many (1:N)** data-lineage relationship: one **farm** produces many **milk batches**,
and every batch comes from exactly one farm.

- Language: Python 3.9+, one runtime dependency: `pymongo`
- Storage: **MongoDB** (local server or MongoDB Atlas), database `trizeno_farm_batches` by default
- Default port: `8002`

---

## 1. Domain

Trizeno buys milk from registered dairy **farms**. Farms milk their herds twice a day, so a farm delivers up to two
**batches** per day: the morning (`AM`) shift and the evening (`PM`) shift.

Each batch is recorded against the farm that produced it. That link is what lets Trizeno:

- pay each farm for the volume it delivered,
- trace any batch back to its farm if a quality problem is found later,
- see every batch a farm has ever delivered.

A farm cannot deliver two batches for the same date and shift; a second one is treated as a duplicate entry.

## 2. Lineage relationship: one-to-many

```
                          ┌──────────────┐
                     ┌───►│ BATCH-0001   │  2026-12-01 AM  220 L
   ┌────────────┐    │    └──────────────┘
   │  FARM-001  │────┼───►│ BATCH-0002   │  2026-12-01 PM  180 L
   │ (1 parent) │    │    └──────────────┘
   └────────────┘    └───►│ BATCH-0003   │  2026-12-02 AM  230 L
                          └──────────────┘
                            (N children)
```

| Direction | Question answered | Endpoint |
|---|---|---|
| Forward (farm → batches) | "Which batches did this farm deliver, and how much milk in total?" | `GET /lineage/farm/{farm_id}` |
| Backward (batch → farm) | "Which farm did this batch come from?" | `GET /lineage/batch/{batch_id}` |

How the 1:N rule is enforced:

1. A batch can only be created **under** a farm: `POST /farms/{farm_id}/batches`. There is no way to create an orphan batch.
2. Each batch stores exactly one `farm_id`, which never changes.
3. A farm holds no list of batches; its children are found by `farm_id`, so a batch cannot be listed under two farms.

## 3. Data model

### Farm (the "one")

| Field | Type | Notes |
|---|---|---|
| `farm_id` | string | Assigned by the server: `FARM-001`, `FARM-002`, … |
| `name` | string | |
| `village` | string | |
| `herd_size` | integer ≥ 0 | Number of milking animals |

### Batch (the "many")

| Field | Type | Notes |
|---|---|---|
| `batch_id` | string | Assigned by the server: `BATCH-0001`, … (global sequence) |
| `farm_id` | string | The single parent farm |
| `collected_on` | date `YYYY-MM-DD` | |
| `shift` | `AM` \| `PM` | Lower case is accepted and stored upper case |
| `volume_liters` | number > 0 | Rounded to 2 decimals |

Unique key: (`farm_id`, `collected_on`, `shift`).

### Storage in MongoDB

| Collection | Key | Indexes |
|---|---|---|
| `farms` | `_id` = `farm_id` | — |
| `batches` | `_id` = `batch_id` | unique on (`farm_id`, `collected_on`, `shift`) |
| `counters` | `_id` = counter name (`farm`, `batch`) | — |

- Each document's `_id` is its business id, so a lookup by id is a primary-key read.
- Each document also stores a hidden `_seq` number used to return lists in creation order.
  `_id` and `_seq` are never returned by the API.
- New ids come from the `counters` collection using an atomic `$inc`, so they stay sequential across
  restarts and across processes. An id is only taken after the request passes validation, so a rejected
  request never leaves a gap.
- Derived values (totals, blends, remaining volume) are calculated from the stored documents on every read;
  they are never stored, so they cannot go stale.

## 4. Deterministic rules

- Ids are sequential in creation order; there are no random values, clocks or UUIDs.
- Lists are returned in creation order.
- `total_volume_liters` is the sum of the farm's batch volumes, rounded to 2 decimals.

## 5. Running

### 5.1 Install

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # pymongo
```

For a `mongodb+srv://` (Atlas) connection string, `pymongo` also needs `dnspython`, which `pip install "pymongo[srv]"` adds.

### 5.2 Configure

Settings come from environment variables; each one can also be passed as a command-line flag.

| Variable | Flag | Default | Meaning |
|---|---|---|---|
| `MONGODB_URI` | `--mongodb-uri` | `mongodb://localhost:27017` | MongoDB connection string |
| `MONGODB_DB` | `--db` | `trizeno_farm_batches` | Database name |
| `PORT` | `--port` | `8002` | HTTP port |
| `HOST` | `--host` | `127.0.0.1` | Interface to listen on (`0.0.0.0` in a container) |

Keep credentials out of the code and out of git. Put them in your shell or in a local `.env` file (already in
`.gitignore`), for example:

```bash
export MONGODB_URI='mongodb+srv://<user>:<password>@<cluster-host>/'
```

A local MongoDB for development:

```bash
docker run -d --name trizeno-mongo -p 27017:27017 mongo:7
```

### 5.3 Start

```bash
python app.py              # use whatever is already in the database
python app.py --seed       # DROP this app's collections, then load the sample data below
```

The service pings MongoDB at start-up and exits with an error if it cannot connect. Data now survives restarts.
`--seed` only touches this app's own collections (and its `counters`) in the configured database.

### Sample data (`--seed`)

| Farm | Name | Batches |
|---|---|---|
| FARM-001 | Green Meadow Dairy, Anand, 40 head | BATCH-0001 (12-01 AM, 220 L), BATCH-0002 (12-01 PM, 180 L), BATCH-0003 (12-02 AM, 230 L) |
| FARM-002 | Sunrise Cattle Farm, Kheda, 25 head | BATCH-0004 (12-01 AM, 140 L), BATCH-0005 (12-01 PM, 120 L) |

## 6. API

All requests and responses are JSON. Send `Content-Type: application/json` on `POST`.

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | `/health` | Liveness check | 200 |
| POST | `/farms` | Register a farm | 201 |
| GET | `/farms` | List farms | 200 |
| GET | `/farms/{farm_id}` | Get one farm | 200 |
| POST | `/farms/{farm_id}/batches` | Record a batch delivered by this farm | 201 |
| GET | `/farms/{farm_id}/batches` | List this farm's batches | 200 |
| GET | `/batches` | List all batches | 200 |
| GET | `/batches/{batch_id}` | Get one batch | 200 |
| GET | `/lineage/farm/{farm_id}` | Farm → all its batches, with totals | 200 |
| GET | `/lineage/batch/{batch_id}` | Batch → its one farm | 200 |

### GET /health

```json
{ "status": "ok", "app": "trizeno-farm-batches", "relationship": "one-to-many", "database": "mongodb" }
```

### POST /farms

Request:

```json
{ "name": "Riverbend Farm", "village": "Nadiad", "herd_size": 18 }
```

Response `201` (with seed data loaded):

```json
{ "farm_id": "FARM-003", "name": "Riverbend Farm", "village": "Nadiad", "herd_size": 18 }
```

### GET /farms · GET /farms/{farm_id}

`{ "farms": [ <Farm>, ... ] }` and a single Farm. Unknown id: `404`.

### POST /farms/{farm_id}/batches

`POST /farms/FARM-002/batches`, request:

```json
{ "collected_on": "2026-12-02", "shift": "AM", "volume_liters": 150 }
```

Response `201`:

```json
{
  "batch_id": "BATCH-0006",
  "farm_id": "FARM-002",
  "collected_on": "2026-12-02",
  "shift": "AM",
  "volume_liters": 150.0
}
```

Same farm, date and shift again (`POST /farms/FARM-001/batches` with `2026-12-01`, `AM`), response `409`:

```json
{
  "error": {
    "code": "duplicate_batch",
    "message": "FARM-001 already delivered batch BATCH-0001 for 2026-12-01 AM"
  }
}
```

### GET /farms/{farm_id}/batches

```json
{ "farm_id": "FARM-002", "batches": [ <Batch>, ... ] }
```

### GET /batches · GET /batches/{batch_id}

`{ "batches": [ <Batch>, ... ] }` and a single Batch. Unknown id: `404`.

### GET /lineage/farm/{farm_id}

`GET /lineage/farm/FARM-002` (after the batch above was added), response `200`:

```json
{
  "relationship": "one-to-many",
  "farm": { "farm_id": "FARM-002", "name": "Sunrise Cattle Farm", "village": "Kheda", "herd_size": 25 },
  "batches": [
    { "batch_id": "BATCH-0004", "farm_id": "FARM-002", "collected_on": "2026-12-01", "shift": "AM", "volume_liters": 140.0 },
    { "batch_id": "BATCH-0005", "farm_id": "FARM-002", "collected_on": "2026-12-01", "shift": "PM", "volume_liters": 120.0 },
    { "batch_id": "BATCH-0006", "farm_id": "FARM-002", "collected_on": "2026-12-02", "shift": "AM", "volume_liters": 150.0 }
  ],
  "batch_count": 3,
  "total_volume_liters": 410.0
}
```

### GET /lineage/batch/{batch_id}

`GET /lineage/batch/BATCH-0002`, response `200`:

```json
{
  "relationship": "one-to-many",
  "batch": { "batch_id": "BATCH-0002", "farm_id": "FARM-001", "collected_on": "2026-12-01", "shift": "PM", "volume_liters": 180.0 },
  "farm": { "farm_id": "FARM-001", "name": "Green Meadow Dairy", "village": "Anand", "herd_size": 40 }
}
```

## 7. Errors

Every error has the same shape:

```json
{ "error": { "code": "<code>", "message": "<human readable explanation>" } }
```

| Status | Code | When |
|---|---|---|
| 400 | `invalid_json` | Body is not a JSON object |
| 400 | `validation_error` | A field is missing or invalid (for example `shift` not `AM`/`PM`) |
| 404 | `not_found` | Unknown farm, batch or route |
| 405 | `method_not_allowed` | Known path, wrong HTTP method |
| 503 | `database_unavailable` | MongoDB could not be reached or returned an error |
| 409 | `duplicate_batch` | The farm already has a batch for that date and shift |

## 8. Example session with curl

```bash
python app.py --seed &
curl -s localhost:8002/lineage/farm/FARM-001
curl -s -X POST localhost:8002/farms/FARM-001/batches \
     -H 'Content-Type: application/json' \
     -d '{"collected_on":"2026-12-02","shift":"PM","volume_liters":175}'
curl -s localhost:8002/lineage/batch/BATCH-0006
```

## 9. Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m unittest -v
```

By default the tests run against `mongomock`, an in-memory stand-in for MongoDB, so no server is needed.
To run the same tests against a real MongoDB, set `TRIZENO_TEST_MONGODB_URI`. The tests then use the database
`trizeno_farm_batches_test`, reset it before each test and drop it at the end; they never touch `trizeno_farm_batches`.

```bash
TRIZENO_TEST_MONGODB_URI='mongodb://localhost:27017' python -m unittest -v
```

## 10. Files

| File | Purpose |
|---|---|
| `app.py` | The whole service: HTTP plumbing, MongoDB store, domain rules, routes, seed data |
| `test_app.py` | `unittest` suite (mongomock by default, real MongoDB optional) |
| `requirements.txt` | Runtime dependency (`pymongo`) |
| `requirements-dev.txt` | Test dependency (`mongomock`) |
| `README.md` | This document |
