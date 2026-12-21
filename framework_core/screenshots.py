import logging
import re
from datetime import datetime
from pathlib import Path

from framework_core.app_context import AppContext

log = logging.getLogger(__name__)

_SCREENSHOT_TIMEOUT_MS = 5000


def take_screenshots(apps: AppContext, screenshot_dir: Path, label: str) -> list[Path]:
    """
    Equivalent to TakeScreenshot.xaml.
    Takes a screenshot of the tab of each system open in the AppContext and logs
    the path. Must be called BEFORE close_all_applications.

    Never raises: each screenshot has its own try and a short timeout,
    so a frozen page cannot freeze the robot.
    `label` goes into the file name (e.g. "ID123" or "INIT").
    """
    if not apps.systems:
        log.info("[TakeScreenshot] No system open: no screenshot taken.")
        return []

    saved: list[Path] = []
    timestamp = f"{datetime.now():%Y-%m-%d_%H%M%S}"
    safe_label = re.sub(r"[^\w\-]", "_", label)

    try:
        screenshot_dir.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        log.warning("[TakeScreenshot] Could not create the folder '%s': %s", screenshot_dir, e)
        return saved

    for name, session in list(apps.systems.items()):
        safe_name = re.sub(r"[^\w\-]", "_", name)
        path = screenshot_dir / f"{timestamp}_{safe_label}_{safe_name}.png"
        try:
            session.page.screenshot(path=str(path), timeout=_SCREENSHOT_TIMEOUT_MS)
            saved.append(path)
            log.info("[TakeScreenshot] System '%s': %s", name, path)
        except Exception as e:
            log.warning("[TakeScreenshot] Screenshot failed for system '%s': %s", name, e)

    return saved
