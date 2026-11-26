"""ALPHA Logging Configuration"""
import sys
import logging
import logging.handlers
from pathlib import Path
from typing import Any, Dict

try:
    import structlog
    from pythonjsonlogger import jsonlogger
    HAS_STRUCTLOG = True
except ImportError:
    structlog = None
    jsonlogger = None
    HAS_STRUCTLOG = False

from app.core.config import settings


class StandardLoggerWrapper:
    """Fallback structured logger using standard logging library."""
    
    def __init__(self, logger: logging.Logger):
        self._logger = logger

    def _format_msg(self, event: str, **kwargs) -> str:
        if kwargs:
            extra_str = " ".join(f"{k}={v}" for k, v in kwargs.items())
            return f"{event} | {extra_str}"
        return event

    def info(self, event: str, **kwargs):
        self._logger.info(self._format_msg(event, **kwargs))

    def warning(self, event: str, **kwargs):
        self._logger.warning(self._format_msg(event, **kwargs))

    def error(self, event: str, **kwargs):
        self._logger.error(self._format_msg(event, **kwargs))

    def debug(self, event: str, **kwargs):
        self._logger.debug(self._format_msg(event, **kwargs))

    def exception(self, event: str, **kwargs):
        self._logger.exception(self._format_msg(event, **kwargs))

    def critical(self, event: str, **kwargs):
        self._logger.critical(self._format_msg(event, **kwargs))


def setup_logging() -> None:
    """Configure structured logging for ALPHA."""
    
    # Ensure log directory exists
    log_file = Path(settings.logging.file)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    
    # Configure standard library logging
    logging.basicConfig(
        level=getattr(logging, settings.logging.level.upper(), logging.INFO),
        format="%(message)s",
        stream=sys.stdout,
    )
    
    # Configure file handler with rotation
    file_handler = logging.handlers.RotatingFileHandler(
        log_file,
        maxBytes=settings.logging.max_size_mb * 1024 * 1024,
        backupCount=settings.logging.backup_count,
        encoding="utf-8",
    )
    
    if settings.logging.format == "json" and jsonlogger:
        file_formatter = jsonlogger.JsonFormatter(
            fmt="%(timestamp)s %(level)s %(logger)s %(message)s",
            timestamp=True,
        )
    else:
        file_formatter = logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
        )
    
    file_handler.setFormatter(file_formatter)
    
    # Get root logger and add file handler
    root_logger = logging.getLogger()
    root_logger.addHandler(file_handler)
    
    # Configure structlog if available
    if HAS_STRUCTLOG:
        structlog.configure(
            processors=[
                structlog.stdlib.filter_by_level,
                structlog.stdlib.add_logger_name,
                structlog.stdlib.add_log_level,
                structlog.stdlib.PositionalArgumentsFormatter(),
                structlog.processors.TimeStamper(fmt="iso"),
                structlog.processors.StackInfoRenderer(),
                structlog.processors.format_exc_info,
                structlog.processors.UnicodeDecoder(),
                structlog.processors.JSONRenderer() if settings.logging.format == "json"
                else structlog.dev.ConsoleRenderer(colors=True),
            ],
            context_class=dict,
            logger_factory=structlog.stdlib.LoggerFactory(),
            wrapper_class=structlog.stdlib.BoundLogger,
            cache_logger_on_first_use=True,
        )


def get_logger(name: str):
    """Get a structured logger instance."""
    if HAS_STRUCTLOG:
        return structlog.get_logger(name)
    return StandardLoggerWrapper(logging.getLogger(name))


class LoggerMixin:
    """Mixin to add logger to classes."""
    
    @property
    def logger(self):
        if not hasattr(self, "_logger"):
            self._logger = get_logger(self.__class__.__name__)
        return self._logger
