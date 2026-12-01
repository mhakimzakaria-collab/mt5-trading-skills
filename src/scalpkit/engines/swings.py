"""Confirmed fractal swing points, recorded at the candle where they become KNOWABLE.

Rule (identical to the reference implementation ``scalpkit.mt5base.swings_ref``): a swing high at pivot candle i
with k candles each side requires H_i > max(H_{i-k..i-1}) and H_i >= max(H_{i+1..i+k}); lows mirrored.
All 2k+1 candles must be closed and in one continuous segment. The swing is only usable from the
close of candle i+k (``confirm_index``); nothing is back-dated.
"""

from __future__ import annotations


def confirmed_swings(P, k: int, upto: int | None = None) -> list[dict]:
    last = P.n - 1 if upto is None else min(upto, P.n - 1)
    out = []
    for j in range(2 * k, last + 1):  # j = confirmation candle
        i = j - k
        if P.seg[i - k] != P.seg[j]:
            continue
        atr = P.atr[j]
        left_h, right_h = P.h[i - k:i], P.h[i + 1:j + 1]
        left_l, right_l = P.l[i - k:i], P.l[i + 1:j + 1]
        base = {"pivot_index": i, "confirm_index": j, "pivot_time_raw": int(P.t[i]),
                "confirmation_time_raw": int(P.t[j]) + P.tf_seconds, "k": k,
                "atr_at_confirm": None if atr != atr else float(atr)}
        if P.h[i] > left_h.max() and P.h[i] >= right_h.max():
            react = P.h[i] - right_l.min()
            out.append({**base, "type": "HIGH", "price": float(P.h[i]),
                        "reaction_atr": None if atr != atr or atr <= 0 else round(float(react / atr), 4)})
        if P.l[i] < left_l.min() and P.l[i] <= right_l.min():
            react = right_h.max() - P.l[i]
            out.append({**base, "type": "LOW", "price": float(P.l[i]),
                        "reaction_atr": None if atr != atr or atr <= 0 else round(float(react / atr), 4)})
    return out
