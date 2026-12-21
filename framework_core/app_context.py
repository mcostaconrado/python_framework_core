"""
"Live" application objects (Playwright, browser, pages).

Kept separate from config on purpose:
- config      -> settings, loaded once from .env, that don't change during the run.
- AppContext  -> objects created at every INIT and destroyed at every CLOSE.

Equivalent to the Browser/Application variables declared in the ReFramework's
Main.xaml and passed as arguments to the workflows.
"""
from dataclasses import dataclass, field

from playwright.sync_api import Browser, BrowserContext, Page, Playwright


@dataclass
class SystemSession:
    """One system/website used by the robot: its isolated session (cookies, login) and its tab."""
    context: BrowserContext
    page: Page


@dataclass
class AppContext:
    """
    Created once by the engine and filled in by the robot's init_all_applications at every INIT.

    - playwright: the Playwright "engine" (one per robot).
    - browser:    browser shared by the NON-persistent systems (optional).
    - systems:    one SystemSession per system, by name. E.g. apps.systems["whatsapp"].page

    Register each system in `systems` right after opening it: if opening the next
    system fails, close/kill still know what needs to be closed.
    """
    playwright: Playwright | None = None
    browser: Browser | None = None
    systems: dict[str, SystemSession] = field(default_factory=dict)

    def page(self, system_name: str) -> Page:
        """Shortcut to a system's tab, with a clear error if the name does not exist."""
        try:
            return self.systems[system_name].page
        except KeyError:
            available = ", ".join(self.systems) or "none"
            raise KeyError(
                f"System '{system_name}' was not opened in InitAllApplications. "
                f"Open systems: {available}."
            ) from None

    def is_empty(self) -> bool:
        return self.playwright is None and self.browser is None and not self.systems

    def reset(self) -> None:
        """Forgets all objects (use only after closing or killing them)."""
        self.systems.clear()
        self.browser = None
        self.playwright = None
