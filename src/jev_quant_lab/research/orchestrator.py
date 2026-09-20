from jev_quant_lab.research.jev import JevAdapter

REGISTERED_FEATURE_FAMILIES = [
    "gap_and_extension",
    "premarket_volume_rotation",
    "relative_volume",
    "time_of_day",
    "vwap_structure",
    "pmh_pml_structure",
    "catalyst",
    "dilution",
    "market_cap_float",
    "country_sector",
    "market_regime",
]

REGISTERED_TEMPLATES = [
    "breakout", "breakdown", "reclaim", "rejection", "momentum", "mean_reversion", "fade"
]


class ResearchOrchestrator:
    def __init__(self, jev: JevAdapter):
        self.jev = jev

    def propose_direction(self, research_state: dict) -> dict:
        family = self.jev.choice(
            research_state,
            "Which registered feature family is most worth spending the next compute budget on?",
            REGISTERED_FEATURE_FAMILIES,
        )
        template = self.jev.choice(
            research_state,
            "Which registered strategy template best matches the selected evidence?",
            REGISTERED_TEMPLATES,
        )
        worthwhile = self.jev.noul(
            research_state,
            "Is this interaction sufficiently plausible to justify a deterministic parameter sweep?",
        )
        return {"feature_family": family, "template": template, "worthwhile": worthwhile}
