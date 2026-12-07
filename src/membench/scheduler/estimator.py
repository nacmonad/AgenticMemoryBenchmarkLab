"""Historical + prior cost estimation for whole-trial and remaining-session admission."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from membench.core.models import TrialSpec
from membench.gateway.config import ModelPrice, PriceSheet

# Conservative overhead multipliers for systems with extra LLM calls before real history exists.
DEFAULT_MEMSYS_MULTIPLIER: dict[str, float] = {
    "none": 1.0,
    "oracle": 1.05,
    "notes": 1.25,
    "uniichat": 1.80,
}


@dataclass
class CostEstimator:
    """Estimates remaining USD/DIEM cost for a trial before admitting it into an epoch."""

    price_sheet: PriceSheet = field(default_factory=PriceSheet)
    safety_factor: float = 1.15
    fallback_usd_per_m_tokens: float = 0.15  # ~Venice GLM flash effective cached rate
    historical_costs: dict[tuple[str, str, str], list[float]] = field(default_factory=dict)

    def record_observed_cost(self, item_id: str, memsys_name: str, model: str, cost_usd: float) -> None:
        if cost_usd > 0:
            self.historical_costs.setdefault((item_id, memsys_name, model), []).append(cost_usd)

    def _p90(self, vals: list[float]) -> float:
        s = sorted(vals)
        idx = min(len(s) - 1, max(0, math.ceil(0.9 * len(s)) - 1))
        return s[idx]

    def estimate_trial_cost(
        self,
        *,
        spec: TrialSpec,
        memsys_name: str,
        model: str,
        start_from_session: int = 1,
    ) -> float:
        """Estimate remaining DIEM/USD cost for `spec` starting at `start_from_session`."""
        total_sessions = max(1, len(spec.sessions))
        remaining_sessions = sum(1 for s in spec.sessions if s.index >= start_from_session)
        if remaining_sessions <= 0:
            return 0.0
        fraction = remaining_sessions / total_sessions

        hist = self.historical_costs.get((spec.item_id, memsys_name, model))
        if hist:
            return round(self._p90(hist) * fraction * self.safety_factor, 6)

        haystack_bytes = int(spec.metadata.get("haystack_bytes") or 0)
        mult = DEFAULT_MEMSYS_MULTIPLIER.get(memsys_name, 1.5)
        # Approximate prompt tokens from haystack bytes (re-read ~2x across turns) + per-session overhead
        est_prompt_tokens = int((haystack_bytes / 3.5) * 2.0 * mult * fraction) + (remaining_sessions * 2500)
        est_output_tokens = int(remaining_sessions * 800 * mult)

        mp: ModelPrice | None = self.price_sheet.price_for(model)
        if mp is not None:
            raw_usd = mp.compute_usd(est_prompt_tokens, est_output_tokens)
        else:
            raw_usd = ((est_prompt_tokens + est_output_tokens) / 1_000_000.0) * self.fallback_usd_per_m_tokens
        return round(max(raw_usd * self.safety_factor, 0.0001), 6)
