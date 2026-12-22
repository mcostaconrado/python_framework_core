# python_framework_core (`framework_core`)

The ReFramework-style engine (library) used by every robot. Depends on `rpa_core` (sibling repo
`python_rpa_core`). Robots start from the template repo `python_rpa_framework` and write only
`init_all_applications`, `process`, `end_process` and the dispatcher data functions.

## Rules

- **Generic only.** Nothing robot-specific here. A robot with special needs builds its own loop from the public
  blocks (`close_apps_safely`, `set_transaction_status`, `take_screenshots`, settings helpers, logger).
- **Public API = `framework_core/__init__.py`.** Changing a signature there is a major version (3.0.0).
  New optional parameters/features are minor; fixes are patch. Robots pin a tag.
- **The item status is recorded only once**, outside the `try` around `process()`. An error while recording
  it ends the run and leaves the item IN_PROGRESS (summary: needs review). Never turn it into a System Exception.
- **Items left IN_PROGRESS after a crash are kept on purpose** (as in Orchestrator).
- **Cleanup always runs** (`finally` in `perform`): end_process (not after Ctrl+C) -> close -> kill -> queue.close -> logs.
- **end_process runs before the applications are closed** (decision D2); its errors give exit code 1 but never
  skip the cleanup.
- **Settings** through `framework_core.settings` helpers; paths relative to the robot's project root, never to this
  library. New settings also go into the template's `.env.example` (placeholders start with `INSERT_HERE`).
- **Logging:** `log = logging.getLogger(__name__)`, never `print`. Inside an `except`, `log.exception(...)`.
- **No credentials in code.** Database access only through `rpa_core`.
- **Everything in English:** code, comments, logs, docs and commit messages.

## Tests

- `pytest` unit (no database, browser or .env); `--run-browser` real Edge; `--run-db` real database
  (`TEST_QUEUE_NAME` must start with `TEST_`; `RPA_TEST_ENV_FILE` can point to a `.env` elsewhere).
- Changed behaviour? Run `pytest --run-browser --run-db` before finishing.
- Tests never depend on the machine's environment: `conftest.isolated_env` clears every framework variable.

## History

v2 (Dec 2026): engine extracted from the v1 template. See `docs/v2-report.md`.
