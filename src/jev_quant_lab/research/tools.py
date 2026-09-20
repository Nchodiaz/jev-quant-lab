from __future__ import annotations

from pydantic import BaseModel, Field

from jev_quant_lab.features.registry import DEFAULT_FEATURE_REGISTRY


class ResearchToolSpec(BaseModel):
    name: str
    description: str
    allowed_features: list[str] = Field(default_factory=list)


def registered_research_tools() -> list[ResearchToolSpec]:
    """Tool contract exposed to a future Jev orchestration layer.

    Jev may request registered calculations or deterministic cohort analyses, but
    cannot execute arbitrary SQL/Python or bypass the holdout firewall.
    """

    return [
        ResearchToolSpec(
            name="get_feature",
            description=(
                "Compute one registered point-in-time feature for a ticker/as-of timestamp. "
                "The backend owns formulas and data-availability checks."
            ),
            allowed_features=DEFAULT_FEATURE_REGISTRY.names(),
        ),
        ResearchToolSpec(
            name="summarize_feature",
            description=(
                "Deterministically summarize a registered feature over the current discovery cohort "
                "using N, mean, median, percentiles and missingness."
            ),
            allowed_features=DEFAULT_FEATURE_REGISTRY.names(),
        ),
        ResearchToolSpec(
            name="test_interaction",
            description=(
                "Run a bounded deterministic cohort/interaction analysis over discovery data only. "
                "Returns sample counts and target distributions; never exposes final holdout."
            ),
            allowed_features=DEFAULT_FEATURE_REGISTRY.names(),
        ),
    ]
