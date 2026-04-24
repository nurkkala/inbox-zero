"""Shared logging configuration for inbox-zero pipeline."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

_LOG_FILE: Path | None = None
_PROGRAM: str = "inbox-zero"
_PENDING_LOGGERS: list[logging.Logger] = []


def setup_logging(program: str, logs_dir: Path = Path("logs")) -> None:
    """Set the program name and create the log file. Call once at startup in main()."""
    load_dotenv()
    global _PROGRAM, _LOG_FILE
    _PROGRAM = program
    logs_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    _LOG_FILE = logs_dir / f"{program}_{timestamp}.log"

    # Attach file handler to any loggers created before setup_logging was called
    for logger in _PENDING_LOGGERS:
        _attach_handler(logger)
    _PENDING_LOGGERS.clear()


def _attach_handler(logger: logging.Logger) -> None:
    assert _LOG_FILE is not None
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler = logging.FileHandler(_LOG_FILE)
    handler.setLevel(logger.level)
    handler.setFormatter(formatter)
    logger.addHandler(handler)


def get_logger(name: str) -> logging.Logger:
    """Return a logger. File handler is attached once setup_logging() has been called."""
    logger = logging.getLogger(name)

    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False

    if _LOG_FILE is not None:
        _attach_handler(logger)
    else:
        # setup_logging() not called yet — queue for attachment later
        _PENDING_LOGGERS.append(logger)

    return logger


def set_verbose(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    for logger in logging.Logger.manager.loggerDict.values():
        if isinstance(logger, logging.Logger):
            logger.setLevel(level)
            for handler in logger.handlers:
                handler.setLevel(level)
