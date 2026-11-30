"""Structured JSON logging configuration."""

import json
import logging
import re

SECRET_PATTERNS = (
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"), "[REDACTED]"),
    (
        re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
        "[REDACTED]",
    ),
    (
        re.compile(
            r"(\b(?:api[_-]?key|auth_jwt_secret|secret|password|token)\b[\"']?\s*[:=]\s*[\"']?)([^\s,;\"']+)"
        ),
        r"\1[REDACTED]",
    ),
)


def redact_secrets(text: str) -> str:
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "logger": record.name,
            "message": redact_secrets(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = redact_secrets(self.formatException(record.exc_info))
        return json.dumps(payload)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
