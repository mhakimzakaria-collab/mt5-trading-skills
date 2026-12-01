"""Current Setup Score (CSS), 0-100. PROVISIONAL weights and thresholds until historical validation.

Eight families, each counted once (correlated signals are merged with max, never summed):
  zone_quality        15  confluence family A (best zone in the group, timeframe votes)
  snr_confluence      10  confluence family B (max matching level; breakout-retest bonus inside)
  market_structure    15  max(setup-TF break F, liquidity sweep D)   (a sweep usually precedes the break)
  htf_alignment       15  confluence family C (H1 external structure)
  entry_confirmation  15  confluence family E (M5 close-confirmed CHoCH/BOS after the tap)
  volatility          10  confluence family G (M15 regime)
  execution           10  spread condition x cost share of the stop: (1 - cost/(0.15*SL)) clipped,
                          x0.5 when spread ELEVATED, 0 when SPIKE
  net_rr              10  clip((net RR to TP1 - 1) / 2, 0, 1)

The CSS ranks setups. It is NOT a win probability, and it never overrides hard rejections (risk, margin,
stale data, execution): those are evaluated independently and decide eligibility on their own.
It is separate from the Asset Behaviour Score (Phase 5).
"""

from __future__ import annotations

WEIGHTS = {"zone_quality": 15, "snr_confluence": 10, "market_structure": 15, "htf_alignment": 15,
           "entry_confirmation": 15, "volatility": 10, "execution": 10, "net_rr": 10}
NOTE = ("Current Setup Score: provisional weights (not historically validated); ranks technical and execution "
        "quality; NOT a win probability; never overrides hard rejections; separate from the Asset Behaviour Score.")


def current_setup_score(setup: dict, cost_price: float | None, sl_distance: float | None, rr_net_tp1: float | None,
                        spread_status: str | None, weights: dict | None = None) -> dict:
    w = {**WEIGHTS, **(weights or {})}
    fam = {k: v["value"] for k, v in setup["breakdown"].items()}
    vals = {
        "zone_quality": fam.get("zone_quality", 0.0),
        "snr_confluence": fam.get("level_confluence", 0.0),
        "market_structure": max(fam.get("setup_structure", 0.0), fam.get("liquidity", 0.0)),
        "htf_alignment": fam.get("htf_structure", 0.0),
        "entry_confirmation": fam.get("ltf_confirmation", 0.0),
        "volatility": fam.get("volatility", 0.0),
    }
    if cost_price is not None and sl_distance:
        ex = max(0.0, min(1.0, 1 - cost_price / (0.15 * sl_distance)))
    else:
        ex = 0.0
    ex *= {"SPIKE": 0.0, "ELEVATED": 0.5}.get(spread_status or "", 1.0)
    vals["execution"] = ex
    vals["net_rr"] = 0.0 if rr_net_tp1 is None else max(0.0, min(1.0, (rr_net_tp1 - 1) / 2))
    bd = {k: {"value": round(v, 4), "weight": w[k], "points": round(v * w[k], 2)} for k, v in vals.items()}
    return {"total": round(sum(x["points"] for x in bd.values()), 2), "breakdown": bd, "provisional": True,
            "note": NOTE}
