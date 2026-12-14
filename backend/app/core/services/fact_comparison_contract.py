"""Bounded relationship advice with citations to the supplied evidence."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AdviceCitation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    evidence_id: str = Field(min_length=1, max_length=36)
    quote: str = Field(min_length=1, max_length=800)


class FactComparisonAdvice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    basis: Literal["NO_CURRENT_VALUE", "EQUAL_VALUES", "EQUIVALENT_WORDING",
        "EXPLICIT_REPLACEMENT", "INCOMPATIBLE_VALUES", "INSUFFICIENT_CONTEXT"]
    citations: list[AdviceCitation] = Field(min_length=1, max_length=2)


ADVICE_REASONS = {
    "NO_CURRENT_VALUE": ("NEW", "The selected identity has no accepted current value."),
    "EQUAL_VALUES": ("SAME", "The passages support the same value."),
    "EQUIVALENT_WORDING": ("SAME", "The wording differs, but the passages appear to describe the same choice."),
    "EXPLICIT_REPLACEMENT": ("REVISION", "The proposed passage explicitly replaces the value in the accepted evidence."),
    "INCOMPATIBLE_VALUES": ("CONFLICT", "The passages appear to give incompatible values for the selected identity."),
    "INSUFFICIENT_CONTEXT": ("UNCLEAR", "The available evidence leaves the relationship uncertain."),
}


def _chosen_option(value):
    """Recognize a small set of explicit decision verbs with an identical object."""
    for verb in ("use ", "adopt ", "select ", "choose "):
        if value.casefold().startswith(verb):
            return value[len(verb):].strip()
    return None


def mock_comparison_advice(context):
    basis = {"NEW": "NO_CURRENT_VALUE", "SAME": "EQUAL_VALUES",
        "REVISION": "EXPLICIT_REPLACEMENT", "CONFLICT": "INCOMPATIBLE_VALUES",
        "UNCLEAR": "INSUFFICIENT_CONTEXT"}[context["rule_relationship"]]
    if context["fact_type"] == "DECISION" and basis == "INCOMPATIBLE_VALUES":
        proposed_value = context["proposed"]["value"]
        accepted_value = context["current"]["value"]
        proposed = _chosen_option(proposed_value.get("choice", ""))
        accepted = _chosen_option(accepted_value.get("choice", ""))
        if (proposed and proposed == accepted and
                {k: v for k, v in proposed_value.items() if k != "choice"} ==
                {k: v for k, v in accepted_value.items() if k != "choice"}):
            basis = "EQUIVALENT_WORDING"

    citations = []
    for item in (context["proposed"], context["current"]):
        if item and not any(c.evidence_id == item["evidence_id"] for c in citations):
            citations.append(AdviceCitation(evidence_id=item["evidence_id"], quote=item["excerpt"][:800]))
    return FactComparisonAdvice(basis=basis, citations=citations)
