"""Application logs on disk and in the development terminal."""

import logging
import os
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path


@contextmanager
def application_logging():
    console_handler = logging.StreamHandler()
    handlers = [console_handler]
    if not os.getenv("VERCEL"):
        directory = Path(os.getenv("CRAVELOG_LOG_DIR", Path(__file__).resolve().parents[1] / "logs"))
        directory.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(
                directory / "backend.log",
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
        )
    formatter = logging.Formatter(
        "%(asctime)sZ %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime
    backend_logger = logging.getLogger("backend")
    previous_level = backend_logger.level
    backend_logger.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.setLevel(logging.INFO)
        backend_logger.addHandler(handler)
    try:
        yield
    finally:
        for handler in handlers:
            backend_logger.removeHandler(handler)
            handler.close()
        backend_logger.setLevel(previous_level)
