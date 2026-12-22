# Python ReFramework v2 — report

> **Names:** on 22 Dec 2026 the folders and repos were renamed to `python_<name>` in lowercase: the repo
> `framework_core` is now `python_framework_core` (the package is still `framework_core`), the template folder
> `python_rpa_framework`, and the Sender `python_whatsapp_sender`. This report keeps the names used at the time.

**Started:** 21 December 2026
**Goal:** fix the problems found in the v1 review, and turn the framework into a library: a robot project
contains only its own logic, and the engine is written, tested and versioned once.

**Starting point:** `v1.0.0`, tagged on `main` in `python_rpa_framework` and `python_rpa_core`
(the state after the December 2026 review: 14 items fixed, English, 88 tests).
All v2 work happens on the `v2` branch of those repositories and in this new repository.
`main` stays untouched until v2 is tested and approved.

---

## 1. Initial impressions

v1 works and is well covered by tests, but two things limit it:

- **Robustness gaps found in a second review** (section 3): mostly around database outages, unusual data
  (Excel dates, emoji) and how a run ends.
- **Every robot is a full copy of the framework.** With 10 robots, the engine (state machine, logging,
  settings, close/kill, screenshots…) would exist 10 times, and every fix would be repeated 10 times.
  Only `rpa_core` (queue and logs) is shared today.

The review was done twice, independently: once by me and once by a separate reviewer with no access to
my notes. Every finding below was checked against the code, the real database schema or a reproduction.

---

## 2. Decisions

| # | Decision | Chosen |
|---|---|---|
| D1 | Where the engine lives | A **new repository, `framework_core`**. `python_rpa_core` stays a library on its own (queue + logs). |
| D2 | When the end-of-run module runs | **Before** the applications are closed, so it can still use the browser. In its own `try`: an error there is logged and never blocks cleanup. |
| — | Where the work happens | `v2` branches + this repository; `v1.0.0` tags as the safe baseline. |

### Target structure

| Repository | Role | Version |
|---|---|---|
| `python_rpa_core` | Library: queue (`Queue`) and database logs (`SqlLogHandler`), with its own tests | 1.1.0 (fixes only; API unchanged, so `Python_WhatsApp_Sender` keeps working) |
| `framework_core` | Library: the engine — `run_performer`, `run_dispatcher`, logging setup, settings, AppContext, screenshots, close/kill, `RunSummary` for the end module, and `framework_core.testing` (fakes for robot tests). Its own tests. | 2.0.0 |
| `python_rpa_framework` | Robot template: `main.py` and `dispatcher.py` of a few lines, plus the robot's `init_all_applications`, `process`, `end_process`, its own `tests/` and `.env` | 2.0.0 |

Dependency chain: robot → `framework_core` → `python_rpa_core`. Robots pin exact version tags;
editable installs (`-e`) are only for the computer where the framework is developed.

**Avoiding rigidity:** `run_performer` is a convenience built from small building blocks. A robot that doesn't
fit the state machine can write its own `main.py` from the same blocks. Hooks are added only when a robot
needs them; nothing system-specific (WhatsApp, a given website) goes into the libraries.

---

## 3. Findings to fix (second review)

| # | Severity | Problem | Evidence |
|---|---|---|---|
| 1 | High | One log row the database refuses (e.g. text with an emoji cut in half) blocks all database logging for the rest of the run | Reproduced |
| 2 | Medium | With the database down, the end of a run waits ~1 minute (final flush and Python's exit-time logging each retry the connection) | Reproduced |
| 3 | Medium | Connection timeout setting has no effect (~21 s per failed connection on Windows); database commands have no time limit, so shutdown can hang | 21 s measured; hang plausible |
| 4 | Medium | Dispatcher rejects normal Excel rows: dates/decimals are "not JSON serializable"; an empty priority cell crashes | Reproduced |
| 5 | Low–Medium | Dispatcher keeps going during a database outage, ~21 s per row | From code + timing |
| 6 | Low–Medium | Emoji break the console log when the output goes to a file (Task Scheduler) | Reproduced |
| 7 | Low | Empty or unclear `ErrorMessage` for some exceptions (`TimeoutError()`, `KeyError`) | Reproduced |
| 8 | Low | An item can be taken from the queue and lost without its ID in the logs (invalid payload) | From code |
| 9 | Low | A database password containing `;` or `}` breaks the connection string | From code |
| 10 | Low | With `--run-db`, the real `.env` leaks into later tests | From code |

Ruled out: long Playwright errors in `ErrorMessage` (column is `nvarchar(MAX)`) and References too long for
`RobotLogs` (the queue limits them to 100 characters).

---

## 4. Progress

- [x] **Phase 0 — Prepare:** `v1.0.0` tags and `v2` branches in both repositories; `framework_core` repository created; this report started.
- [x] **Phase 1 — Fix the 10 findings:** group A (logging: 1, 2, 3, 6), group B (dispatcher: 4, 5), group C (7–10). Each has a test that reproduces the problem.
- [x] **Phase 2 — Engine as a library:** engine moved into `framework_core` (`run_performer`, `run_dispatcher`); tests split (queue/log tests → `python_rpa_core`, engine tests → `framework_core`); template shrunk.
- [x] **Phase 3 — End module:** `RunSummary` / `ItemResult` and the `end_process` hook, tested for every way a run can end.
- [x] **Phase 4 — Robot test kit:** `framework_core.testing` and example robot tests in the template.
- [x] **Phase 5 — Packaging, docs, full check:** versions and tag-based installs, SQL scripts for the queue tables, READMEs and `CLAUDE.md`, full `--run-browser --run-db` run and benchmark.
- [x] **Extra — WhatsApp Sender migrated** as a new project on v2 (folder `Python_WhatsApp_Sender_v2`, renamed `python_whatsapp_sender` on 2026-12-22).
- [ ] **Left for you** (Git/GitHub steps and decisions): section 9.

---

## 5. Approach and files changed, per item

| # | Approach | Files |
|---|---|---|
| 1 | Every text value is cleaned before it is queued: broken characters (half an emoji) are replaced and each value is cut to its column size. If the database still refuses a batch because of the data (not an outage), the rows are written one by one and only the refused ones are skipped, with a warning. Logging never stops because of one bad row. | `python_rpa_core`: `rpa_core/sql_log_handler.py` (`_clean_text`, `_TEXT_LIMITS`, `_insert_one_by_one`); tests in `tests/test_sql_log_handler.py`, real database in `tests/test_queue_db.py` |
| 2 | Once a write fails, the handler is "failing": `flush()` and `close()` no longer try the database again; `close()` waits at most 2 s for the background thread (30 s when healthy) and reports how many rows were not written. Python's exit-time flush makes no new connection attempt. | `rpa_core/sql_log_handler.py` (`flush`, `close`, `shutdown_wait_seconds`); test reproducing the real shutdown path |
| 3 | Every database command now has a time limit (`Queue`: 60 s, log handler: 30 s), so a blocked table or half-open connection raises an error instead of hanging. The ~21 s wait to connect to an unreachable server is Windows TCP behaviour, not a setting: the log handler never makes the robot wait for it (background thread + item 2); for the queue it is documented. Retest after installing ODBC Driver 18. | `rpa_core/queue.py` (`query_timeout_seconds`), `rpa_core/sql_log_handler.py` (`query_timeout_seconds`), `rpa_core/db.py` (docstring) |
| 4 | The queue stores dates, times, `Decimal`, `UUID` and sets as JSON values. The default `build_queue_item` turns Excel's `12345.0` into the reference `"12345"`, treats an empty priority as 1 and refuses a fractional priority. | `rpa_core/queue.py` (`_json_default`); `framework_core/dispatcher.py` (`default_build_queue_item`) |
| 5 | Circuit breaker: the dispatcher stops after `DISPATCHER_MAX_CONSECUTIVE_FAILURES` (default 3) rows in a row fail to be **added**. Rows with bad data don't count. Running it again later is safe (references already added are skipped). | `framework_core/dispatcher.py`, `framework_core/settings.py`, `.env.example` |
| 6 | The console log stream is reconfigured: UTF-8 when the output goes to a file or pipe, `errors="replace"` in an interactive console. | `framework_core/logger.py` (`_console_stream`); test runs a real redirected process |
| 7 | `describe_error`: business exceptions keep their message; other errors become `Type: message`, or just the type when the message is empty. Used for `ErrorMessage`, logs and the run summary. | `framework_core/exceptions.py`, `transaction_status.py`, `performer.py` |
| 8 | `Queue.get_transaction_data` loads the item before committing. If the payload can't be read (not JSON, not an object), the item is marked Failed in the same transaction and `InvalidQueueItemError(item_id, reference, reason)` is raised. The engine logs it, adds it to the summary as `InvalidItem` and moves on to the next item. | `rpa_core/queue.py`; `framework_core/performer.py` |
| 9 | Database name, user and password are wrapped in `{}` (with `}` doubled) in the connection string. Checked against the real database with the legacy driver. | `rpa_core/db.py` (`_braced`) |
| 10 | Database settings are read with `dotenv_values` (without changing `os.environ`) and applied per test with `monkeypatch`; every test starts with the framework variables removed. `RPA_TEST_ENV_FILE` points the database tests to a `.env` elsewhere. | `tests/conftest.py` in `python_rpa_core`, `framework_core` and the template |

---

## 6. What v2 looks like

### framework_core 2.0.0 (new repository)

| Module | Content |
|---|---|
| `performer.py` | `run_performer(init_all_applications, process, end_process=None, ...)` → exit code; `perform(...)` → `RunSummary`. Same state machine and rules as v1, plus invalid items, a summary and the end hook. |
| `dispatcher.py` | `run_dispatcher(get_source_data, build_queue_item=default_build_queue_item, ...)` with the circuit breaker. |
| `summary.py` | `RunSummary` (items, errors, end reason, exit code, counts, `needs_review`, `text()`), `ItemResult`, `ItemOutcome`, `RunError`, `EndReason`. |
| `testing.py` | `make_item`, `FakeQueue` (same rules as the real queue), `run_robot` (whole run, in memory). |
| `settings.py`, `logger.py`, `app_context.py`, `applications.py`, `screenshots.py`, `transaction_status.py`, `exceptions.py` | The v1 building blocks, generic, using the **robot's** folder for `.env`, logs and screenshots. |

`end_process(summary, config, apps)` runs once at END, **before** the applications are closed (D2): after a
normal end, an INIT error, a queue error, the System Exception limit or a status that could not be recorded.
It is skipped after Ctrl+C. An error inside it is logged, gives exit code 1 and never skips the cleanup.

### Template (`python_rpa_framework`, branch `v2`)

A robot now has: `main.py` (calls `run_performer`, nothing to change), `init_all_applications.py`,
`process.py`, `end_process.py`, `dispatcher.py` (`get_source_data`, optional `build_queue_item`), `tests/`
(with `framework_core.testing`), `.env.example`, `requirements.txt` pinning both libraries by tag, and
`requirements-local.txt` for development against the sibling folders. The `framework/` folder, the engine
tests and `sql/` (now in `python_rpa_core/sql/`) were removed from the template.

### python_rpa_core 1.1.0 (branch `v2`)

Fixes 1, 2, 3, 4 (JSON), 8 and 9. **The v1 API is unchanged** (a test checks it), so the v1 robots keep
working. New: its own test suite and `sql/create_queue_tables.sql` (written from the real schema) next to
`sql/create_robot_logs.sql`.

### WhatsApp Sender v2 (new project, now the folder `python_whatsapp_sender`)

Built from the template. Main points:

- The profile folder comes from `.env` (v1 depended on the current folder). It can point to the v1
  `Resources` folder, so the existing login is reused without copying it. First done with a copy of
  `abrir_whatsapp` inside the robot; on 2026-12-22 the library got an optional `user_data_dir` parameter
  (`python_whatsapp_utils` 0.2.0, branch `v2`) and the copy was removed: the robot only calls the library.
- **WhatsApp session (2026-12-22):** sessions were lost because each project had its own `Resources`
  profile (and copies of it). Now one shared profile in `Python_Projects/RPA_Profiles/WhatsApp` (outside every
  repo), a one-time `login_whatsapp.py` (library `login_whatsapp`: waits for the QR scan, closes normally),
  and the robot stops with a clear message if the profile folder is missing instead of creating an empty one.
- **Sending fixes (2026-12-22, `python_whatsapp_utils` v2):** the send button matched only `Enviar` (the new
  profile shows WhatsApp in English: `Send`); `abrir_conversa` did not really wait for the search result (could
  report a false "no access") nor for the chat to open (it could type the chat name into the message box).
  Tested with 3 real messages from the `WhatsApp_Sender` queue (user's permission): 3 sent and confirmed.
- **Portuguese and English UI, attachments (2026-12-22):** selectors accept both languages and use language-independent
  attributes where WhatsApp has them. Photos could not be sent at all (no `preview-txt` in the photo preview) and a
  document's text was left behind unsent (`preview-txt` is the file area, not the caption): Enter now goes to the caption
  box (`media-caption-input-container`). Real test in the user's test chat: text, document + caption, photo + caption,
  document, photo, two documents + multi-line caption: all 6 delivered. Portuguese logged-in screens could not be checked
  live (WhatsApp Web keeps the language of the login; the profile logged in in English); the QR screen was checked in both.
- `whatsapp_utils` does all the browser work. Its modules each define their own `BusinessRuleException`, which v1
  treated as System Exceptions (retried); `whatsapp.py` now maps them to the framework's.
- **Behaviour change (confirmed by the user on 2026-12-22):** when a message was submitted but WhatsApp did not confirm it in
  time, v1 raised a System Exception, and the queue retried it, which could send the message twice. v2
  raises `SendNotConfirmed`, a Business Exception: no retry; the item fails with "check the chat before
  resending".
- Accepts the v1 Portuguese payload keys, so items already in the `WhatsApp_Sender` queue still work.
- `end_process` logs the summary and, if `REPORT_CHAT` is set, sends a short report (counts, references to
  check, business errors) over WhatsApp before it closes.
- Dispatcher: a port of the ACME demo with the login read from `.env`. **The old Sender's
  `tests/dispatcher_acme.py` contains a hard-coded ACME password and e-mail; nothing was copied from it.**
- Tests: 34, fakes only. They never open WhatsApp, send a message or touch a queue. The robot itself
  was **not** run for real.

---

### Sender as a service: `whatsapp_sender_client` (2026-12-22)

The Sender has no real Dispatcher: future robots gather information and queue messages for it. Following
the user's UiPath design (a "WhatsApp Helper" library = the contract, separate from the UI automation):

- New repo `python_whatsapp_sender_client` (tag `v1.0.0`, depends only on `python-rpa-core`):
  `WhatsAppMessage` (validated on creation; payload contract version 1; reads older items and the v1
  Portuguese keys) and `queue_message` (unique reference, priority, attachment check, absolute paths).
- Sender: `process.py` reads items with the client; the ACME dispatcher moved to `tools/demo_dispatcher.py`
  (demo only). Requirements pin the client tag.
- Why two libraries: a selector fix in `whatsapp_utils` only touches the Sender; the robots that queue
  messages never install Playwright and never change unless the contract changes.
- No `framework_core` change: a generic "add to another robot's queue" helper waits for a second case.
- Checked: client 33 tests, Sender 42; end to end on `TEST_ReFramework`: a "producer" script queued a
  message with a document (a second queue with the same reference was refused), the Sender sent it, item
  Successful, message seen in the user's test chat; Sender installs from the tags in a clean environment.

---

## 7. Checks run

| Repository | Command | Result |
|---|---|---|
| `python_rpa_core` (v2) | `pytest --run-db` | 50 passed (36 unit + 14 on the real database) |
| `framework_core` | `pytest --run-browser --run-db` | 106 passed (unit + real Edge + real database: dispatcher → performer → `end_process` → `dbo.RobotLogs`) |
| template (v2) | `pytest` | 3 passed |
| template (v2) | `python main.py` and `python dispatcher.py` on `TEST_ReFramework` | exit code 0 both; `.env` read from the robot folder; logs in the database |
| template (v2) | `python tests/benchmarks/time_items.py 5` | 5/5 SUCCESS, ~1.2 s per item (log timestamps have 1 s resolution: rough figure) |
| Sender v2 | `pytest` | 34 passed (fakes only) |

Database writes only on the `TEST_ReFramework` queue; test items deleted at the end.

### Behaviour changes compared with v1

- `ErrorMessage` of a System Exception is now `Type: message` (e.g. `RuntimeError: selector not found`);
  business exceptions are unchanged.
- An item with an unreadable payload is marked Failed and reported (v1: left In Progress, unidentified).
- The end of every run logs a one-line summary.
- The legacy ODBC driver warning appears only when database logging is on.
- Sender: business errors from `whatsapp_utils` are no longer retried; see `SendNotConfirmed` above.

All three changes were approved by the user on 2026-12-22 (`SendNotConfirmed` and the `whatsapp_utils`
errors stay Business Exceptions; the new `ErrorMessage` format is kept).

---

## 8. State of the repositories

| Repository | Branch / commit | On GitHub |
|---|---|---|
| `python_rpa_core` | `main` = 1.1.0 (tag `v1.1.0`; `v1.0.0` kept) | pushed |
| `python_rpa_framework` | `main` = template v2 (tag `v2.0.0`; `v1.0.0` kept) | pushed |
| `python_framework_core` (was `framework_core`) | `main` | pushed to `mcostaconrado/python_framework_core` (renamed on GitHub 2026-12-22) |
| `python_whatsapp_sender` (was `Python_WhatsApp_Sender_v2`) | `main` | pushed to `mcostaconrado/python_whatsapp_sender` (2026-12-22) |
| `python_whatsapp_sender_client` | `main` = 1.0.0 (tag `v1.0.0`) | pushed to `mcostaconrado/python_whatsapp_sender_client` (2026-12-22) |
| `python_whatsapp_utils` | `main` = 0.2.0 (tag `v0.2.0`) | pushed to `mcostaconrado/python_whatsapp_utils` (2026-12-22) |
| v1 Sender | retired 2026-12-22, moved by the user to `Python_Projects/old/Python_WhatsApp_Sender_V1` | — |

---

## 9. Left for you

1. ~~Create two private, empty GitHub repositories~~: done 2026-12-22 (`framework_core` and
   `python_whatsapp_sender`, both pushed).
2. ~~Review and merge the `v2` branches~~: done 2026-12-22 (fast-forward; `python_rpa_core` and the template).
3. ~~Release tags~~: done 2026-12-22: `python_rpa_core` `v1.1.0`, `framework_core` `v2.0.0`, template `v2.0.0`,
   `python_whatsapp_utils` `v0.2.0`. Checked: the template and Sender v2 install from `requirements-dev.txt` in clean
   environments (libraries from the tags) and their tests pass.
4. ~~Sender v2 `.env` and first real run~~: done 2026-12-22. Shared WhatsApp profile in
   `Python_Projects/RPA_Profiles/WhatsApp` (login with `login_whatsapp.py`); real messages sent to the user's test chat.
   The v1 Sender is retired (2026-12-22); the v2 folder is now `python_whatsapp_sender`.
5. ~~Remove the hard-coded ACME password and e-mail~~: done 2026-12-22, `dispatcher_acme.py` reads `ACME_EMAIL` /
   `ACME_PASSWORD` from `.env` (that folder is not a git repository, so it was never committed). **Change that
   password if it is used anywhere else.**
6. **ODBC Driver 18 for SQL Server**: install it, update `SQL_DRIVER`, and rerun the database tests (it should also
   remove the 21 s wait behind "Login timeout").
7. ~~Recommended index~~: done 2026-12-22, `IX_QueueItems_Reference (QueueId, Reference) INCLUDE (Status)` created in
   the shared database and enabled in `python_rpa_core/sql/create_queue_tables.sql`.
8. ~~`python_whatsapp_utils`~~: merged and tagged `v0.2.0`; the duplicated `AbreConversa.py` copy removed on `main`
   (no behavior change, goes out with the next tag). **Left: the Portuguese WhatsApp Web screens are not verified
   live.** WhatsApp Web has no language setting and keeps the language of its login (a Portuguese browser was
   tried: it stays English). To verify: log out, log in again with `login_whatsapp.py` from an Edge set to
   Portuguese, then send the attachment test cases to the test chat.
