import logging

from .security import install_log_redaction

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s:%(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# Every handler on the root logger redacts tokens, whichever library logs.
install_log_redaction()

logger = logging.getLogger("moodle-mcp")
