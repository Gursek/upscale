"""Daily integrity checks inside the web process.

Started from wsgi.py, so every gunicorn worker runs a scheduler. That is fine:
services.integrity locks each organization and skips one that was checked in
the last 20 hours, so the checks still run once a day.

If the server is asleep at the scheduled time the run is simply missed; the
dashboard's status request catches up when the last run is over 26 hours old.

Set INTEGRITY_SCHEDULER=off to disable (e.g. on a one-off worker).
"""

import logging
import os
import sys

log = logging.getLogger(__name__)

TIMEZONE = "Asia/Manila"
DEFAULT_HOUR = 3  # 3 AM Manila: after the business day closes, before opening

_scheduler = None


def _run(app):
    from services.integrity import run_scheduled_checks

    with app.app_context():
        counts = run_scheduled_checks()
    log.info("Scheduled integrity checks: %s", counts)
    if counts["failed"]:
        log.warning("Integrity checks found problems in %d organization(s)", counts["failed"])


def _is_cli_command():
    """`flask db upgrade` and friends load wsgi.py too; only `flask run` serves."""
    program = os.path.basename(sys.argv[0]) if sys.argv else ""
    return program in {"flask", "flask.exe"} and "run" not in sys.argv[1:]


def init_integrity_scheduler(app):
    """Start the daily job once per process. Returns the scheduler or None."""
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    if os.getenv("INTEGRITY_SCHEDULER", "on").lower() in {"off", "0", "false", "no"}:
        return None
    if app.config.get("TESTING"):
        return None
    if _is_cli_command():
        return None

    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    hour = int(os.getenv("INTEGRITY_CHECK_HOUR", DEFAULT_HOUR))
    scheduler = BackgroundScheduler(timezone=TIMEZONE, daemon=True)
    scheduler.add_job(
        _run,
        CronTrigger(hour=hour, minute=0, timezone=TIMEZONE),
        args=[app],
        id="integrity_checks",
        coalesce=True,
        max_instances=1,
        misfire_grace_time=3600,
        replace_existing=True,
    )
    scheduler.start()
    _scheduler = scheduler
    log.info("Integrity checks scheduled daily at %02d:00 %s", hour, TIMEZONE)
    return scheduler
