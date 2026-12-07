# Trizeno Farm Batches — one-to-many lineage

A small, deterministic HTTP service for **Trizeno**, a milk production and distribution system.
It demonstrates a **one-to-many (1:N)** data-lineage relationship: one **farm** produces many **milk batches**,
and every batch comes from exactly one farm.

- Language: Python 3.9+ (standard library only, no packages to install)
- Storage: in memory (restarting the service clears it)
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

## 4. Deterministic rules

- Ids are sequential in creation order; there are no random values, clocks or UUIDs.
- Lists are returned in creation order.
- `total_volume_liters` is the sum of the farm's batch volumes, rounded to 2 decimals.

## 5. Running

```bash
python app.py              # empty store on http://127.0.0.1:8002
python app.py --seed       # with the sample data below
python app.py --port 9002  # another port
```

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
{ "status": "ok", "app": "trizeno-farm-batches", "relationship": "one-to-many" }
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
python -m unittest -v
```

## 10. Files

| File | Purpose |
|---|---|
| `app.py` | The whole service: HTTP plumbing, domain rules, routes, seed data |
| `test_app.py` | Standard-library `unittest` suite |
| `README.md` | This document |
