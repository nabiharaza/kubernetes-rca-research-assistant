"""Small shared helpers for this project's run/eval scripts' console output.

Not part of the installed `rca_agent` package -- just de-duplicated code between
scripts/run_demo.py and scripts/evaluate.py so the "suppress framework noise, colorize
the one-line verdicts" logic lives in one place instead of two copies.
"""

from __future__ import annotations

import logging
import os
import warnings

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
# CrewAI's own telemetry: an unrelated "ephemeral execution traces" link/panel it
# prints on stdout outside the logging system, so the logger suppression below can't
# reach it. Must be set before a Crew is constructed.
os.environ.setdefault("CREWAI_TRACING_ENABLED", "false")

# These are the libraries' own internal execution tracing (CrewAI step logs, litellm/httpx
# request logs, model-loading messages) -- none of it is this project's own code or logic.
THIRD_PARTY_LOGGERS = (
    "crewai",
    "litellm",
    "LiteLLM",
    "httpx",
    "httpx2",
    "httpcore",
    "chromadb",
    "sentence_transformers",
    "huggingface_hub",
    "urllib3",
)


def is_debug(argv: list[str]) -> bool:
    return "--debug" in argv or os.environ.get("RCA_DEBUG") == "1"


def configure_logging(debug: bool) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("rca_agent").setLevel(logging.INFO if debug else logging.WARNING)
    for name in THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.INFO if debug else logging.ERROR)
    if not debug:
        warnings.filterwarnings("ignore", category=DeprecationWarning)


def color(text: str, code: str, enabled: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if enabled else text
