"""Shared logging configuration for inbox-zero pipeline."""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path

_LOG_FILE: Path | None = None


def _ensure_log_file() -> Path:
    global _LOG_FILE
    if _LOG_FILE is None:
        logs_dir = Path("logs")
        logs_dir.mkdir(exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        _LOG_FILE = logs_dir / f"{timestamp}.log"
    return _LOG_FILE


def get_logger(name: str, verbose: bool = False) -> logging.Logger:
    """Return a logger that writes to logs/YYYY-MM-DD_HH-MM-SS.log."""
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger

    log_file = _ensure_log_file()
    level = logging.DEBUG if verbose else logging.INFO

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file)
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    logger.setLevel(level)
    logger.addHandler(file_handler)
    logger.propagate = False

    return logger


def set_verbose(verbose: bool) -> None:
    """Set all existing loggers to DEBUG level."""
    level = logging.DEBUG if verbose else logging.INFO
    for logger in logging.Logger.manager.loggerDict.values():
        if isinstance(logger, logging.Logger):
            logger.setLevel(level)
            for handler in logger.handlers:
                handler.setLevel(level)
