"""Per-request timing and SQL query counting.

Every /api request logs one line:

    request_timing method=GET path=/api/invoices/ status=200 ms=412.3 queries=7 db_ms=380.1

and returns a ``Server-Timing`` header so the same numbers show up in the
browser's DevTools Network tab. No request bodies, query parameters, user
data or SQL text are logged.
"""

import logging
import sys
import time

from flask import g, request
from sqlalchemy import event
from sqlalchemy.engine import Engine

logger = logging.getLogger("upscale.request_timing")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

_listeners_installed = False


def _in_timed_request() -> bool:
    try:
        return "request_timing_start" in g
    except RuntimeError:  # outside an application/request context
        return False


def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if _in_timed_request():
        conn.info.setdefault("request_timing_query_start", []).append(time.perf_counter())


def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    starts = conn.info.get("request_timing_query_start")
    if not starts:
        return
    started = starts.pop()
    if _in_timed_request():
        g.request_timing_queries += 1
        g.request_timing_db_seconds += time.perf_counter() - started


def init_request_timing(app):
    global _listeners_installed
    if not _listeners_installed:
        event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
        event.listen(Engine, "after_cursor_execute", _after_cursor_execute)
        _listeners_installed = True

    @app.before_request
    def _start_timer():
        g.request_timing_start = time.perf_counter()
        g.request_timing_queries = 0
        g.request_timing_db_seconds = 0.0

    @app.after_request
    def _record_timing(response):
        if not _in_timed_request():
            return response
        total_ms = (time.perf_counter() - g.request_timing_start) * 1000
        db_ms = g.request_timing_db_seconds * 1000
        queries = g.request_timing_queries
        if request.path.startswith("/api/"):
            logger.info(
                "request_timing method=%s path=%s status=%s ms=%.1f queries=%d db_ms=%.1f",
                request.method,
                request.url_rule.rule if request.url_rule else request.path,
                response.status_code,
                total_ms,
                queries,
                db_ms,
            )
        response.headers["Server-Timing"] = (
            f'app;dur={total_ms:.1f}, db;dur={db_ms:.1f};desc="{queries} queries"'
        )
        return response
