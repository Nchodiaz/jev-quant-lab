from __future__ import annotations

import hashlib
import json
from typing import Protocol

from jev_quant_lab.domain.feature_request import FeatureRequest, FeatureValue
from jev_quant_lab.features.registry import DEFAULT_FEATURE_REGISTRY, FeatureRegistry


class PointInTimeDataProvider(Protocol):
    """Data boundary used by FeatureService.

    Production implementations must guarantee that every returned source row was
    available no later than the requested as_of timestamp.
    """

    def source_state(self, request: FeatureRequest, required_sources: tuple[str, ...]) -> dict:
        ...


class FeatureCache(Protocol):
    def get(self, key: str) -> FeatureValue | None:
        ...

    def put(self, key: str, value: FeatureValue) -> None:
        ...


class MemoryFeatureCache:
    def __init__(self) -> None:
        self.values: dict[str, FeatureValue] = {}

    def get(self, key: str) -> FeatureValue | None:
        value = self.values.get(key)
        if value is None:
            return None
        return value.model_copy(update={"cache_hit": True})

    def put(self, key: str, value: FeatureValue) -> None:
        self.values[key] = value.model_copy(update={"cache_hit": False})


class FeatureService:
    """On-demand deterministic feature gateway.

    This class intentionally does not let Jev execute arbitrary Python. A feature
    must exist in FeatureRegistry and have an explicit calculator implementation.
    """

    def __init__(
        self,
        provider: PointInTimeDataProvider,
        calculators: dict[str, callable],
        registry: FeatureRegistry = DEFAULT_FEATURE_REGISTRY,
        cache: FeatureCache | None = None,
    ) -> None:
        self.provider = provider
        self.calculators = calculators
        self.registry = registry
        self.cache = cache or MemoryFeatureCache()

    def _cache_key(
        self, request: FeatureRequest, formula_version: str, source_state_hash: str
    ) -> str:
        payload = {
            "feature": request.feature,
            "ticker": request.ticker,
            "as_of_utc": request.as_of_utc.isoformat(),
            "params": request.params,
            "timeframe": request.timeframe,
            "session_scope": request.session_scope,
            "universe_event_id": request.universe_event_id,
            "formula_version": formula_version,
            "source_state_hash": source_state_hash,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def compute(self, request: FeatureRequest) -> FeatureValue:
        definition = self.registry.get(request.feature)
        request = request.model_copy(
            update={"params": self.registry.normalized_params(request.feature, request.params)}
        )
        if not definition.point_in_time_safe:
            raise ValueError(f"Feature is not approved for point-in-time research: {request.feature}")

        source_state = self.provider.source_state(request, definition.required_sources)
        source_hash = hashlib.sha256(
            json.dumps(source_state, sort_keys=True, default=str).encode()
        ).hexdigest()
        key = self._cache_key(request, definition.formula_version, source_hash)
        cached = self.cache.get(key)
        if cached is not None:
            return cached

        if request.feature not in self.calculators:
            raise NotImplementedError(
                f"Registered feature has no calculator yet: {request.feature}. "
                "Codex should implement the deterministic calculator rather than guessing a value."
            )

        raw = self.calculators[request.feature](source_state=source_state, params=request.params)

        # Calculators return a dict so availability/quality remain explicit.
        value = FeatureValue(
            feature=request.feature,
            ticker=request.ticker,
            as_of_utc=request.as_of_utc,
            value=raw["value"],
            available_at_utc=raw.get("available_at_utc", request.as_of_utc),
            formula_version=definition.formula_version,
            source_state_hash=source_hash,
            params=request.params,
            timeframe=request.timeframe,
            session_scope=request.session_scope,
            source=raw.get("source", source_state.get("_sources", [])),
            quality_flags=raw.get("quality_flags", []),
            metadata=raw.get("metadata", {}),
        )
        self.cache.put(key, value)
        return value
