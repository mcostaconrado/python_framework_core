"""Closing the applications: CloseAllApplications -> KillAllProcesses, generic for every robot."""
import logging

from framework_core.app_context import AppContext

log = logging.getLogger(__name__)


def close_all_applications(config: dict, apps: AppContext) -> None:
    """
    Equivalent to CloseAllApplications.xaml.
    Generically closes everything registered in the AppContext:
    systems (in reverse opening order) -> browser -> Playwright.

    Each resource is closed in its own try, so one failure does not prevent
    the others from closing. Whatever closes successfully is removed from the
    AppContext. If something fails, an exception is raised at the end and the
    engine calls kill_all_processes, which forcibly ends whatever is left.
    """
    if apps.is_empty():
        log.info("[CloseAllApplications] No applications open.")
        return

    errors: list[str] = []

    for name in reversed(list(apps.systems)):
        try:
            log.info("[CloseAllApplications] Closing system '%s'...", name)
            apps.systems[name].context.close()
            del apps.systems[name]
        except Exception as e:
            errors.append(f"system '{name}': {e}")

    if apps.browser is not None:
        try:
            log.info("[CloseAllApplications] Closing browser...")
            apps.browser.close()
            apps.browser = None
        except Exception as e:
            errors.append(f"browser: {e}")

    # Only stop Playwright if everything else closed: otherwise kill_all_processes
    # still needs it to end the processes that were left behind.
    if apps.playwright is not None and not errors:
        try:
            log.info("[CloseAllApplications] Stopping Playwright...")
            apps.playwright.stop()
            apps.playwright = None
        except Exception as e:
            errors.append(f"playwright: {e}")

    if errors:
        raise RuntimeError("Failed to close: " + " | ".join(errors))

    log.info("[CloseAllApplications] Applications closed.")


def kill_all_processes(config: dict, apps: AppContext) -> None:
    """
    Equivalent to KillAllProcesses.xaml.
    Called when close_all_applications fails.

    Stops Playwright: when it stops, it forcibly ends every browser it opened
    itself (persistent contexts included). Unlike killing processes by name
    (e.g. "msedge.exe"), this does not affect browsers the user opened
    on the same machine.

    At the end, the AppContext is always cleared, so the next INIT starts from scratch.
    """
    try:
        if apps.playwright is not None:
            log.info("[KillAllProcesses] Stopping Playwright and the browsers it opened...")
            apps.playwright.stop()
        else:
            log.info("[KillAllProcesses] No active Playwright.")
    finally:
        apps.reset()


def close_apps_safely(config: dict, apps: AppContext) -> None:
    """
    Closes the applications without ever raising an exception.
    If close_all_applications fails, forces the shutdown with kill_all_processes
    (same logic as the ReFramework: CloseAllApplications -> KillAllProcesses).
    The functions are looked up at call time, so tests can replace them.
    """
    import framework_core.applications as this
    try:
        this.close_all_applications(config, apps)
    except Exception as e:
        log.warning("[CLOSE ERROR] %s. Forcing shutdown...", e)
        try:
            this.kill_all_processes(config, apps)
        except Exception:
            log.exception("[KILL ERROR]")
            apps.reset()  # make sure the next INIT starts from scratch
