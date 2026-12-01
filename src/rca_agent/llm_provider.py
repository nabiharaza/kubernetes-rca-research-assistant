from __future__ import annotations

import os

from crewai import LLM

DEFAULT_OLLAMA_MODEL = "ollama/llama3.2:3b"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"


def get_llm() -> LLM:
    """Builds the CrewAI LLM shared by the Hypothesis Research, Critic, and
    Reporting agents.

    Defaults to a free local Ollama model: no API key, no per-call cost, and
    no network dependency beyond localhost. Set RCA_LLM_PROVIDER=anthropic or
    =openai (with the matching API key) to swap in a hosted model instead --
    no other code changes needed, since every agent in agents.py is built
    against this one function.
    """
    provider = os.environ.get("RCA_LLM_PROVIDER", "ollama").strip().lower()
    if provider == "anthropic":
        model = os.environ.get("RCA_LLM_MODEL", "claude-sonnet-5")
        return LLM(model=f"anthropic/{model}", api_key=os.environ["ANTHROPIC_API_KEY"], temperature=0.0)
    if provider == "openai":
        model = os.environ.get("RCA_LLM_MODEL", "gpt-4o-mini")
        return LLM(model=f"openai/{model}", api_key=os.environ["OPENAI_API_KEY"], temperature=0.0)
    model = os.environ.get("RCA_LLM_MODEL", DEFAULT_OLLAMA_MODEL)
    base_url = os.environ.get("RCA_OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL)
    return LLM(model=model, base_url=base_url, temperature=0.0)
