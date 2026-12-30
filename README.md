# Pulseboard

Pulseboard is a small self-hosted uptime monitor. You register HTTP(S) URLs, a
background scheduler probes each one on its own interval, and a web dashboard
plus a JSON API show which monitors are up or down and any incidents. Data is
stored in a single SQLite file.

## Requirements

- Python 3.12 or newer

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
```

## Run

```bash
python -m pulseboard --host 127.0.0.1 --port 8000 --db pulseboard.db
```

| Option   | Default          | Meaning                  |
| -------- | ---------------- | ------------------------ |
| `--host` | `127.0.0.1`      | Address to listen on     |
| `--port` | `8000`           | Port to listen on        |
| `--db`   | `pulseboard.db`  | SQLite database file     |

The default host is loopback-only, so only the local machine can reach the
server. Pass `--host 0.0.0.0` to expose it on a trusted network.

Then open <http://127.0.0.1:8000/>.

> **No authentication.** Pulseboard has no login or access control. Anyone who
> can reach the port can add, pause and delete monitors, and make the server
> send requests to arbitrary URLs. Only expose it on a network you trust.

## API reference

All request and response bodies are JSON. Timestamps are UTC ISO-8601 strings.
Unknown monitors return `404` with `{"detail": "Monitor not found"}`.

| Method | Path                              | Description                                   | Success response              |
| ------ | --------------------------------- | --------------------------------------------- | ----------------------------- |
| GET    | `/`                               | Web dashboard                                 | HTML                          |
| GET    | `/health`                         | Liveness probe                                | `200` `{"status": "ok"}`      |
| POST   | `/api/monitors`                   | Create a monitor                              | `201` Monitor                 |
| GET    | `/api/monitors`                   | List monitors                                 | `200` array of Monitor        |
| GET    | `/api/monitors/{id}`              | Get one monitor                               | `200` Monitor                 |
| DELETE | `/api/monitors/{id}`              | Delete a monitor and its history              | `204` no body                 |
| POST   | `/api/monitors/{id}/pause`        | Stop checking the monitor                     | `200` Monitor                 |
| POST   | `/api/monitors/{id}/resume`       | Resume checking                               | `200` Monitor                 |
| GET    | `/api/monitors/{id}/checks`       | Recent checks, newest first; `?limit=` 1-100 (default 50) | `200` array of Check |
| GET    | `/api/incidents`                  | Incidents, newest first; `?open=true` for ongoing only | `200` array of Incident |
| GET    | `/api/summary`                    | Counts of monitors by state                   | `200` Summary                 |

### Data shapes

**Create body** (`POST /api/monitors`)

| Field             | Type    | Rules                                             |
| ----------------- | ------- | ------------------------------------------------- |
| `name`            | string  | Required, non-empty after trimming; unique (duplicate returns `409`) |
| `url`             | string  | Required, absolute `http` or `https` URL          |
| `interval_seconds`| integer | Optional, 1-3600, default 60                      |
| `timeout_seconds` | integer | Optional, 1-30, default 5                         |

Invalid input returns `422`.

**Monitor**

```json
{"id": 1, "name": "Example", "url": "https://example.com", "interval_seconds": 60,
 "timeout_seconds": 5, "paused": false, "state": "up",
 "last_checked_at": "2026-01-01T12:00:00Z"}
```

`state` is `unknown`, `up` or `down`; `last_checked_at` is `null` until the
first check.

**Check**

```json
{"id": 10, "monitor_id": 1, "at": "2026-01-01T12:00:00Z", "ok": true,
 "status_code": 200, "duration_ms": 123, "error": null}
```

`status_code` is `null` when no response arrived; `error` is `null` on success.

**Incident**

```json
{"id": 1, "monitor_id": 1, "started_at": "2026-01-01T12:00:00Z", "ended_at": null}
```

`ended_at` is `null` while the incident is open.

**Summary**

```json
{"total": 4, "up": 2, "down": 1, "unknown": 0, "paused": 1}
```

Paused monitors are counted only under `paused`.

## Check, state and incident rules

- **Check:** one `GET` per run, redirects are not followed. It is `ok` only if
  a response with status 200-399 arrives within the monitor's timeout. Anything
  else (HTTP 4xx/5xx, timeout, connection error) is a failure, with a message
  in `error`.
- **State:** a monitor starts as `unknown`. A successful check sets it to `up`.
  It becomes `down` only after two consecutive failed checks, so a single
  failure does not change the state.
- **Incident:** opened when a monitor becomes `down`, with `started_at` set to
  the time of the first failed check in the streak. At most one incident is
  open per monitor. The next successful check sets the monitor to `up` and
  closes the incident by setting `ended_at`.
- **Pause/resume:** paused monitors are not checked. Resuming schedules a check
  promptly.

## Development

```bash
pytest
ruff check .
```
