"""Central logging setup shared by all project entry points."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_PROJECT_HANDLER_FLAG = "_sales_warehouse_handler"


def configure_logging(level: str = "INFO", log_file: Path | None = None) -> None:
    """Configure root logging for a command-line run.

    Safe to call more than once: only handlers previously added by this
    function are replaced, so handlers installed by other tools (for example
    pytest's log capture) are left untouched.

    Args:
        level: Log level name, e.g. ``"INFO"``.
        log_file: Optional path of a rotating log file. Its parent folder is
            created if needed.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _PROJECT_HANDLER_FLAG, False):
            root.removeHandler(handler)
            handler.close()

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        )

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
        setattr(handler, _PROJECT_HANDLER_FLAG, True)
        root.addHandler(handler)
    root.setLevel(level.upper())
