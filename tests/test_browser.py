"""
AppContext with real Edge (headless): two systems, close, kill, INIT failing halfway,
real screenshots and end_process using an open page. Run with: pytest --run-browser
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from framework_core import AppContext, SystemSession, close_all_applications, kill_all_processes

pytestmark = pytest.mark.browser


@pytest.fixture
def profile_dir(tmp_path):
    return tmp_path / "edge_profile"


def edge_processes_using(profile: Path) -> int:
    """How many Edge processes use the temporary profile (Windows only)."""
    if sys.platform != "win32":
        return 0
    time.sleep(1.5)
    command = (f"(Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
               f"Where-Object {{ $_.CommandLine -like '*{profile}*' }}).Count")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                         capture_output=True, text=True).stdout.strip()
    return int(out or 0)


def open_two_systems(apps: AppContext, profile: Path, fail_second=False) -> None:
    """Like a robot's init: system 1 with a persistent profile, system 2 in a regular browser."""
    apps.playwright = sync_playwright().start()
    persistent = apps.playwright.chromium.launch_persistent_context(str(profile), channel="msedge", headless=True)
    apps.systems["system_1"] = SystemSession(persistent, persistent.pages[0] if persistent.pages else persistent.new_page())
    if fail_second:
        raise RuntimeError("login failed on system_2")
    apps.browser = apps.playwright.chromium.launch(channel="msedge", headless=True)
    context = apps.browser.new_context()
    apps.systems["system_2"] = SystemSession(context, context.new_page())


@pytest.fixture
def apps(profile_dir):
    apps = AppContext()
    yield apps
    kill_all_processes({}, apps)  # make sure no browser is left open


def test_two_systems_open_and_close_cleanly(apps, profile_dir):
    open_two_systems(apps, profile_dir)
    apps.page("system_1").set_content("<h1>System 1</h1>")
    apps.page("system_2").set_content("<h1>System 2</h1>")
    assert apps.page("system_1").inner_text("h1") == "System 1"
    assert apps.page("system_2").inner_text("h1") == "System 2"
    assert edge_processes_using(profile_dir) > 0 or sys.platform != "win32"

    close_all_applications({}, apps)

    assert apps.is_empty()
    assert edge_processes_using(profile_dir) == 0


def test_reopen_after_close(apps, profile_dir):
    open_two_systems(apps, profile_dir)
    close_all_applications({}, apps)
    open_two_systems(apps, profile_dir)  # like a new INIT after a System Exception
    assert set(apps.systems) == {"system_1", "system_2"}


def test_close_failure_then_kill_ends_everything(apps, profile_dir):
    open_two_systems(apps, profile_dir)

    class BrokenContext:
        def close(self):
            raise RuntimeError("browser not responding")

    # The real context of system_1 stays open; close "can't" close it
    apps.systems["system_1"] = SystemSession(BrokenContext(), apps.systems["system_1"].page)
    with pytest.raises(RuntimeError, match="system 'system_1'"):
        close_all_applications({}, apps)
    assert "system_2" not in apps.systems      # the other one closed normally
    assert apps.playwright is not None         # kept for kill

    kill_all_processes({}, apps)

    assert apps.is_empty()
    assert edge_processes_using(profile_dir) == 0


def test_wrong_system_name_gives_clear_error():
    with pytest.raises(KeyError, match="System 'whatsap' was not opened"):
        AppContext().page("whatsap")


def test_init_failing_halfway_still_closes_first_system(run, profile_dir):
    summary, _, log, _ = run(init_fn=lambda config, apps: open_two_systems(apps, profile_dir, fail_second=True))
    assert summary.exit_code == 1
    assert "login failed on system_2" in log
    assert "Closing system 'system_1'" in log
    assert edge_processes_using(profile_dir) == 0


def test_real_screenshot_on_system_exception(run, profile_dir):
    def init(config, apps):
        open_two_systems(apps, profile_dir)
        apps.page("system_2").set_content("<h1>Screen at the moment of the error</h1>")

    def fail(item):
        raise RuntimeError("selector not found")

    run(items=[{"n": 1}], process_fn=fail, init_fn=init, max_consecutive=1)

    shots = Path(os.environ["SCREENSHOT_DIR"])
    for system in ("system_1", "system_2"):
        files = list(shots.glob(f"*_ID1_{system}.png"))
        assert len(files) == 1 and files[0].stat().st_size > 1000  # a real image, not empty
    assert edge_processes_using(profile_dir) == 0


def test_end_process_uses_an_open_page_before_close(run, profile_dir):
    """D2: end_process runs before the applications are closed, so it can still use them."""
    seen = []

    def end(summary, config, apps):
        apps.page("system_2").set_content(f"<p>{summary.counts['success']} ok</p>")
        seen.append(apps.page("system_2").inner_text("p"))

    run(init_fn=lambda config, apps: open_two_systems(apps, profile_dir), end_fn=end)
    assert seen == ["2 ok"]
    assert edge_processes_using(profile_dir) == 0
