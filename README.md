# framework_core

ReFramework-style engine for Python RPA robots, used as a library.

| Repository | Role |
|---|---|
| `python_rpa_core` | Library: work queue and database logs on Azure SQL (`rpa_core`) |
| `framework_core` (this one) | Library: the engine — state machine, dispatcher loop, logging setup, settings, screenshots, close/kill, end-of-run hook |
| `python_rpa_framework` | Robot template: each robot copies it and writes only its own `init_all_applications`, `process`, `end_process` and dispatcher data functions |

Status: **v2 in progress** (branch work started December 2026). See `docs/v2-report.md` for the plan,
the decisions and the progress checklist.
