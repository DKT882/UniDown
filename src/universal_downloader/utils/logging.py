"""Structured rotating logging with sensitive token/credential redaction."""

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

from universal_downloader.utils.platform_utils import get_logs_dir

_REDACT_PATTERNS = (
    re.compile(r"(?i)(authorization:\s*bearer\s+)[^\s]+"),
    re.compile(r"(?i)(token=|api_key=|apikey=|password=|passwd=|secret=|auth=|sig=)([^&\s]+)"),
    re.compile(r"(https?://)([^:@/\s]+):([^@/\s]+)@"),
)


def redact_sensitive_text(text: str) -> str:
    """Mask tokens, passwords, and proxy/URL credentials from log messages."""
    redacted = text
    redacted = _REDACT_PATTERNS[0].sub(r"\1[REDACTED]", redacted)
    redacted = _REDACT_PATTERNS[1].sub(r"\1[REDACTED]", redacted)
    redacted = _REDACT_PATTERNS[2].sub(r"\1[REDACTED]:[REDACTED]@", redacted)
    return redacted


class RedactingFilter(logging.Filter):
    """Logging filter that redacts sensitive fields before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_text(a) if isinstance(a, str) else a for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_sensitive_text(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> logging.Logger:
    """Configure application-wide rotating file and console logging."""
    target_dir = log_dir or get_logs_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "universal_downloader.log"

    root_logger = logging.getLogger("universal_downloader")
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Avoid duplicate handlers when reconfigured
    if root_logger.handlers:
        for h in root_logger.handlers[:]:
            h.close()
            root_logger.removeHandler(h)

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    redactor = RedactingFilter()

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redactor)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(redactor)

    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)
    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the universal_downloader namespace."""
    if name.startswith("universal_downloader"):
        return logging.getLogger(name)
    return logging.getLogger(f"universal_downloader.{name}")

