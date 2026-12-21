"""
framework_core: the ReFramework-style engine shared by every robot.

A robot project only provides its own logic and calls the engine:

    # main.py (Performer)
    from framework_core import run_performer
    sys.exit(run_performer(init_all_applications, process, end_process))

    # dispatcher.py
    from framework_core import run_dispatcher
    sys.exit(run_dispatcher(get_source_data, build_queue_item))

The building blocks (settings helpers, AppContext, close/kill, screenshots, status update,
logging) are public too, so a robot with special needs can write its own main loop.
"""

__version__ = "2.0.0"

from framework_core.app_context import AppContext, SystemSession
from framework_core.applications import close_all_applications, close_apps_safely, kill_all_processes
from framework_core.dispatcher import default_build_queue_item, run_dispatcher
from framework_core.exceptions import BusinessRuleException, describe_error
from framework_core.logger import run_info, setup_logging, shutdown_logging
from framework_core.performer import perform, run_performer
from framework_core.screenshots import take_screenshots
from framework_core.settings import (
    env_bool, env_float, env_get, env_int, env_optional, env_required, load_env_file,
    load_framework_settings, project_root, resolve_path, set_project_root,
)
from framework_core.summary import EndReason, ItemOutcome, ItemResult, RunError, RunSummary
from framework_core.transaction_status import set_transaction_status
from rpa_core import QueueItem, QueueStatus

__all__ = [
    "AppContext", "SystemSession",
    "BusinessRuleException", "describe_error",
    "run_performer", "perform", "run_dispatcher", "default_build_queue_item",
    "RunSummary", "ItemResult", "ItemOutcome", "RunError", "EndReason",
    "QueueItem", "QueueStatus",
    "close_all_applications", "kill_all_processes", "close_apps_safely",
    "take_screenshots", "set_transaction_status",
    "setup_logging", "shutdown_logging", "run_info",
    "env_get", "env_required", "env_optional", "env_int", "env_float", "env_bool",
    "resolve_path", "project_root", "set_project_root", "load_env_file", "load_framework_settings",
]
