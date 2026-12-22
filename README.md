# python_framework_core (`framework_core`)

ReFramework-style engine for Python + Playwright RPA robots, used as a library.

| Repository | Role |
|---|---|
| `python_rpa_core` | Library: work queue and database logs on Azure SQL (`rpa_core`) |
| `python_framework_core` (this one) | Library: the engine. State machine, dispatcher loop, logging setup, settings, screenshots, close/kill, run summary and end-of-run hook |
| `python_rpa_framework` | Robot template: each new robot starts from a copy and writes only its own functions |

Version **2.0.0**. The plan, decisions and per-item notes are in [docs/v2-report.md](docs/v2-report.md).

## What a robot writes

```python
# main.py (Performer)
import sys
from pathlib import Path
from framework_core import run_performer
from init_all_applications import init_all_applications
from process import process
from end_process import end_process

if __name__ == "__main__":
    sys.exit(run_performer(init_all_applications, process, end_process,
                           project_root=Path(__file__).resolve().parent))
```

| Function | ReFramework | Called |
|---|---|---|
| `init_all_applications(config, apps)` | InitAllApplications.xaml | at every INIT (after a System Exception too) |
| `process(transaction_item, config, apps)` | Process.xaml | once per queue item |
| `end_process(summary, config, apps)` | (new) | once, at END, **before** the applications are closed. Not after Ctrl+C |
| `get_source_data(config)` / `build_queue_item(row)` | Dispatcher project | by `run_dispatcher` |

- Raise `BusinessRuleException` for a business rule failure (no retry). Any other exception is a System
  Exception (screenshot, applications restarted, retried by the queue up to its `MaxRetryNumber`).
- `summary` is a `RunSummary`: `items` (one `ItemResult` per processed item, with outcome, queue status,
  error and screenshots), `errors` (INIT / GET_TRANSACTION / ... errors), `end_reason`, `exit_code`,
  `counts`, `needs_review` and `text()` for a short report.

## The engine (State Machine)

```
INIT --ok--> GET_TRANSACTION --item--> PROCESS --+--> GET_TRANSACTION (success / business)
  |              |    |                          +--> close apps -> INIT (system exception)
  |              |    +--invalid item (marked Failed, reported)--> GET_TRANSACTION
  +--error-------+--empty/error--> END: end_process -> close -> kill if needed -> close queue -> flush logs
```

Rules kept from v1: the item status is recorded once, outside the `try` around `process()`; an error
while recording it ends the run and leaves the item `IN_PROGRESS` (reported as "needs review", never retried);
cleanup always runs.

## Settings (.env of the robot)

Read with `framework_core.load_framework_settings()` and the `env_*` helpers (placeholder values starting
with `INSERT_HERE` count as "not set"). Relative paths are relative to the robot's folder.

| Variable | Default | Purpose |
|---|---|---|
| `QUEUE_NAME` | required | queue in `dbo.QueueDefinitions` |
| `SQL_SERVER`, `SQL_DATABASE`, `SQL_USERNAME`, `SQL_PASSWORD`, `SQL_DRIVER` | required (driver: `SQL Server`) | database (read by `rpa_core`) |
| `WORKER_ID` | host-pid | who locked the item |
| `MAX_CONSECUTIVE_SYSTEM_EXCEPTIONS` | 3 | stop after N System Exceptions in a row |
| `STATUS_UPDATE_ATTEMPTS` / `STATUS_UPDATE_WAIT_SECONDS` | 3 / 2 | retries when recording an item status |
| `DISPATCHER_MAX_CONSECUTIVE_FAILURES` | 3 | dispatcher stops after N rows in a row fail to be added |
| `LOG_LEVEL`, `LOG_DIR`, `LOG_TO_DATABASE`, `PROCESS_NAME`, `RETENTION_DAYS` | INFO, logs, true, folder name, 30 | logging |
| `SCREENSHOT_DIR` | screenshots | screenshots on errors |

## Install

Robots pin both libraries to release tags in their `requirements.txt` (private repositories:
Git must be signed in to GitHub). Always install through that file: it tells pip where
`python-rpa-core` comes from, so pip never looks for it on PyPI.

```
python-rpa-core @ git+https://github.com/mcostaconrado/python_rpa_core.git@v1.1.0
framework-core @ git+https://github.com/mcostaconrado/python_framework_core.git@v2.0.0
```

Development (sibling folders):

```
python -m venv .venv
.venv\Scripts\pip install -e ..\python_rpa_core -e .[test]
```

## Tests

| Command | Runs |
|---|---|
| `pytest` | unit tests: no database, browser or `.env` (~1 s) |
| `pytest --run-browser` | + real Edge (headless) |
| `pytest --run-db` | + real database. Needs `TEST_QUEUE_NAME` starting with `TEST_`, from `.env` or the file in `RPA_TEST_ENV_FILE` |

## Testing a robot

`framework_core.testing` runs a robot's own functions against an in-memory queue:

```python
from framework_core.testing import make_item, run_robot

def test_flow():
    result = run_robot(fake_init, process, end_process, items=[{"phone": "1"}, {"phone": ""}])
    assert result.exit_code == 0
    assert result.summary.counts["business_exception"] == 1
```

`FakeQueue` follows the real queue's rules (idempotent status, retries as RETRIED + new copy,
unique references, JSON payloads).
