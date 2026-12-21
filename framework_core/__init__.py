"""
framework_core: the ReFramework-style engine shared by every robot.

A robot project only provides its own logic (init_all_applications, process,
end_process and the dispatcher's data functions) and calls run_performer /
run_dispatcher. The engine is filled in during phase 2 of the v2 plan
(see docs/v2-report.md).
"""

__version__ = "2.0.0.dev0"
