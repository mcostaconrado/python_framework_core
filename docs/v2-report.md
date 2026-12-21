# Python ReFramework v2 — report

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
- [ ] **Phase 1 — Fix the 10 findings:** group A (logging: 1, 2, 3, 6), group B (dispatcher: 4, 5), group C (7–10). Each starts with a test that reproduces the problem.
- [ ] **Phase 2 — Engine as a library:** move the engine into `framework_core` (`run_performer`, `run_dispatcher`); split the tests (queue/log tests → `python_rpa_core`, engine tests → `framework_core`); shrink the template.
- [ ] **Phase 3 — End module:** `RunSummary` / `ItemResult` and the `end_process` hook, tested for every way a run can end.
- [ ] **Phase 4 — Robot test kit:** `framework_core.testing` and example robot tests in the template.
- [ ] **Phase 5 — Packaging, docs, full check:** versions and tag-based installs, SQL scripts for the queue tables, READMEs and `CLAUDE.md`, full `--run-browser --run-db` run and benchmark, final section of this report.

---

## 5. Approach and files changed, per item

*(Filled in as each phase is completed.)*
