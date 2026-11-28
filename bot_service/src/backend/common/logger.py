import logging
import os
from logging.handlers import TimedRotatingFileHandler

# Set up the logger
logger = logging.getLogger(__name__)

log_dir = os.path.join(os.path.normpath(os.getcwd() + os.sep + os.pardir), "logs")
log_fname = os.path.join(log_dir, "logger.log")

if not os.path.exists(log_dir):
    os.mkdir(log_dir)

shell_handler = logging.StreamHandler()
file_handler = TimedRotatingFileHandler(log_fname.strip("."), when="midnight", backupCount=30)
file_handler.suffix = r"%Y-%m-%d-%H-%M-%S.log"

logger.setLevel(logging.DEBUG)
shell_handler.setLevel(logging.DEBUG)
file_handler.setLevel(logging.DEBUG)

# Formatters for shell and file
fmt_shell = "%(message)s"
fmt_file = "%(levelname)4s %(asctime)s [%(filename)s:%(funcName)s:%(lineno)d] %(message)s"

# shell_formatter = logging.Formatter(fmt_shell)
shell_formatter = logging.Formatter(fmt_file)
file_formatter = logging.Formatter(fmt_file)

# Set formatters
shell_handler.setFormatter(shell_formatter)
file_handler.setFormatter(file_formatter)

# Add handlers
logger.addHandler(shell_handler)
logger.addHandler(file_handler)


AGENT_HOSTNAME = os.getenv("AGENT_HOSTNAME", "localhost")
AGENT_PORT = int(os.getenv("AGENT_PORT", "4317"))


class SpanFormatter(logging.Formatter):
    def __init__(self, fmt=None, datefmt=None):
        super().__init__(fmt, datefmt)
        self._current_trace_id = None
        self._current_span_id = None

    def format(self, record):
        return super().format(record)
