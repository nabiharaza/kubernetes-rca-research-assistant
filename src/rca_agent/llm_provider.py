from __future__ import annotations

import os
from typing import Protocol


class LLMProvider(Protocol):
    """Optional narrative layer.

    Safety boundary: a provider may only be asked to *phrase* a hypothesis or
    a report in natural language. It is never consulted for scoring, pruning,
    branch selection, or escalation -- those decisions stay deterministic and
    auditable (see Checkpoint 6.1). Any provider that raises or is
    unavailable simply falls back to the deterministic wording, so enabling
    or disabling an LLM never changes what the system concludes.
    """

    name: str

    def phrase_hypothesis(self, hypothesis_name: str, evidence_summary: str) -> str | None:
        ...

    def phrase_summary(self, root_cause: str, evidence_summary: str, remediation: str) -> str | None:
        ...


class NullProvider:
    """Default provider: fully offline, deterministic, no network calls."""

    name = "none"

    def phrase_hypothesis(self, hypothesis_name: str, evidence_summary: str) -> str | None:
        return None

    def phrase_summary(self, root_cause: str, evidence_summary: str, remediation: str) -> str | None:
        return None


class AnthropicProvider:
    """Thin wrapper around the Anthropic Messages API.

    Requires the `anthropic` package and `ANTHROPIC_API_KEY`. Only imported
    and constructed when explicitly selected via RCA_LLM_PROVIDER=anthropic.
    """

    name = "anthropic"

    def __init__(self, model: str = "claude-sonnet-5", api_key: str | None = None):
        import anthropic  # noqa: F401  (import error surfaces here, not at module load)

        self._client = anthropic.Anthropic(api_key=api_key or os.environ["ANTHROPIC_API_KEY"])
        self._model = model

    def _complete(self, prompt: str) -> str | None:
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.content[0].text.strip()
        except Exception:
            # Narrative enrichment is best-effort; a failure here must never
            # block or alter the deterministic diagnosis.
            return None

    def phrase_hypothesis(self, hypothesis_name: str, evidence_summary: str) -> str | None:
        prompt = (
            f"In one plain sentence, restate this root-cause hypothesis ('{hypothesis_name}') "
            f"for an SRE, grounded only in this evidence: {evidence_summary}"
        )
        return self._complete(prompt)

    def phrase_summary(self, root_cause: str, evidence_summary: str, remediation: str) -> str | None:
        prompt = (
            f"Write a two-sentence incident summary for an SRE. Root cause: {root_cause}. "
            f"Evidence: {evidence_summary}. Recommended remediation: {remediation}."
        )
        return self._complete(prompt)


class OpenAIProvider:
    """Thin wrapper around the OpenAI Chat Completions API.

    Requires the `openai` package and `OPENAI_API_KEY`. Only imported and
    constructed when explicitly selected via RCA_LLM_PROVIDER=openai.
    """

    name = "openai"

    def __init__(self, model: str = "gpt-4o-mini", api_key: str | None = None):
        import openai  # noqa: F401

        self._client = openai.OpenAI(api_key=api_key or os.environ["OPENAI_API_KEY"])
        self._model = model

    def _complete(self, prompt: str) -> str | None:
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                max_tokens=200,
                messages=[{"role": "user", "content": prompt}],
            )
            return response.choices[0].message.content.strip()
        except Exception:
            return None

    def phrase_hypothesis(self, hypothesis_name: str, evidence_summary: str) -> str | None:
        prompt = (
            f"In one plain sentence, restate this root-cause hypothesis ('{hypothesis_name}') "
            f"for an SRE, grounded only in this evidence: {evidence_summary}"
        )
        return self._complete(prompt)

    def phrase_summary(self, root_cause: str, evidence_summary: str, remediation: str) -> str | None:
        prompt = (
            f"Write a two-sentence incident summary for an SRE. Root cause: {root_cause}. "
            f"Evidence: {evidence_summary}. Recommended remediation: {remediation}."
        )
        return self._complete(prompt)


def get_llm_provider(name: str | None = None) -> LLMProvider:
    """Factory read from RCA_LLM_PROVIDER by default: 'none' (default), 'anthropic', or 'openai'.

    Any configuration or import error falls back to NullProvider rather than
    crashing the investigation -- the deterministic pipeline must keep working
    with zero API keys present.
    """

    selected = (name or os.environ.get("RCA_LLM_PROVIDER", "none")).strip().lower()
    try:
        if selected == "anthropic":
            return AnthropicProvider()
        if selected == "openai":
            return OpenAIProvider()
    except Exception:
        return NullProvider()
    return NullProvider()
