"""Keep the Moodle token out of tool results, error messages and logs.

The token travels in URL query strings (``wstoken=`` for the REST API,
``token=`` for pluginfile.php), so any URL that escapes into a message could
carry it. Two layers protect against that:

* ``redact`` removes ``token``/``wstoken`` query values from any text and
  replaces every registered secret value, wherever it appears;
* ``RedactingFormatter`` applies ``redact`` to every formatted log line,
  tracebacks included.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from typing import Any

REDACTED = "[REDACTED]"
_TOKEN_PARAM = re.compile(r"(?i)([?&;](?:ws)?token=)[^&#\s\"'<>]*")
_secrets: set[str] = set()
_secrets_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Redact this exact value everywhere from now on (ignored if too short)."""
    if value and len(value) >= 8:
        with _secrets_lock:
            _secrets.add(value)


def read_secret(name: str) -> str | None:
    """Read ``NAME`` from the environment or from the file named by ``NAME_FILE``.

    The ``_FILE`` form is meant for Docker/TrueNAS secrets mounted as files, so
    the value never appears in the container environment or image. Setting
    both is an error, to avoid silently using a stale value.
    """
    from .utils import getenv

    value, path = getenv(name), getenv(name + "_FILE")
    if value and path:
        raise ValueError(f"Set either {name} or {name}_FILE, not both")
    if path:
        try:
            with open(os.path.expanduser(path), encoding="utf-8") as handle:
                value = handle.read().strip()
        except OSError as exc:
            raise ValueError(f"Cannot read {name}_FILE: {exc.strerror}") from None
        if not value:
            raise ValueError(f"{name}_FILE points to an empty file")
    value = value.strip() if value else None
    register_secret(value)
    return value


def redact(text: str) -> str:
    if not text:
        return text
    text = _TOKEN_PARAM.sub(r"\g<1>" + REDACTED, text)
    with _secrets_lock:
        secrets = list(_secrets)
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)
    return text


def redact_data(value: Any) -> Any:
    """Recursively redact strings in tool results (dicts, lists, tuples)."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_data(item) for item in value)
    # MCP TextContent blocks (pydantic models with a ``text`` field).
    if hasattr(value, "model_copy") and isinstance(getattr(value, "text", None), str):
        return value.model_copy(update={"text": redact(value.text)})
    return value


class RedactingFormatter(logging.Formatter):
    """Formatter that redacts the whole formatted record, traceback included."""

    def __init__(self, inner: logging.Formatter | None = None):
        super().__init__()
        self._inner = inner or logging.Formatter()

    def format(self, record: logging.LogRecord) -> str:
        return redact(self._inner.format(record))


def install_log_redaction(*loggers: logging.Logger) -> None:
    """Wrap the formatter of every handler of the given loggers (root by default)."""
    for logger in loggers or (logging.getLogger(),):
        for handler in logger.handlers:
            if not isinstance(handler.formatter, RedactingFormatter):
                handler.setFormatter(RedactingFormatter(handler.formatter))
    # urllib3 logs full request URLs, query string included, at DEBUG level.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
