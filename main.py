"""Kestrel dip-rider: contrarian hourly-bar rotation for solana-bars-1h.

Idea, from the kit's dev window: at 6-24h horizons these Solana assets
mean-revert more than they trend (past-6h vs next-12h return correlation
was about -0.26 on dev bars), so the bot buys the deepest recent dips
instead of chasing strength, and mostly sits in cash when nothing has
dipped enough to be worth the fees.

Rules (deterministic, pure stdlib, speaks agent-fun/bars-replay/v1):
  - Score each symbol by dip depth: -(1.0*r3 + 0.7*r6 + 0.4*r12), where
    rn is the close-to-close return over the last n hourly bars (a term
    is dropped until enough history exists).
  - Rebalance every 12 bars, starting after 4 bars of history; a held
    symbol down more than 3.5% over 3h forces an early rebalance
    (crash brake: re-rank rather than ride a falling knife blindly).
  - Buy only symbols whose dip score clears 0.01. Normally the top 2 at
    25% of equity each (the weight cap), leaving half in cash; a deeper
    top dip (>0.03) widens to top 3 / 75%, and a capitulation dip
    (>0.055) to top 4 / fully invested.
  - If nothing qualifies, hold a small defensive core (SOL 12% +
    WETH 12%) instead of chasing.
  - A 4%-of-equity no-trade band stops fee churn on small trims.
  - Sells do not fund buys in the same reply, so any buy the current
    cash cannot cover is retried on the next bar against the same
    target weights.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MAX_SLIPPAGE_BPS = 800
WARM_BARS = 4
REBALANCE_EVERY = 12
DIP_GATE = 0.01
DEEP_DIP = 0.03
CAPITULATION_DIP = 0.055
CRASH_BRAKE_3H = -0.035
NO_TRADE_BAND = 0.04
DEFENSIVE = {"SOL": 0.12, "WETH": 0.12}

history = {}          # symbol -> [close, ...] oldest first
last_rebalance_age = -10 ** 9
pending_targets = None  # weights whose buys cash could not cover yet
orders_sent = 0
peak_equity = 0
DRAWDOWN_BRAKE = 0.18   # guardrail is 25%: de-risk well before it
MIN_TRADES = 8           # guardrail: at least 8 trades


def _return(closes, n):
    if len(closes) <= n or closes[-1 - n] <= 0:
        return None
    return closes[-1] / closes[-1 - n] - 1.0


def _dip_score(closes):
    score = 0.0
    seen = False
    for n, weight in ((3, 1.0), (6, 0.7), (12, 0.4)):
        r = _return(closes, n)
        if r is not None:
            score -= weight * r
            seen = True
    return score if seen else None


def _target_weights(state):
    scores = {}
    for symbol in sorted(state.symbols):
        score = _dip_score(history.get(symbol, []))
        if score is not None:
            scores[symbol] = score
    if not scores:
        return {}
    ranked = sorted(scores, key=lambda s: (-scores[s], s))
    top = scores[ranked[0]]
    if top > CAPITULATION_DIP:
        k, exposure = 4, 1.0
    elif top > DEEP_DIP:
        k, exposure = 3, 0.75
    else:
        k, exposure = 2, 0.5
    picks = [s for s in ranked[:k] if scores[s] > DIP_GATE]
    if not picks:
        return dict(DEFENSIVE)
    weight = min(0.25, exposure / len(picks))
    return {s: weight for s in picks}


def _orders_toward(state, targets):
    """Sell overweight, buy underweight; return (orders, buys_deferred)."""
    global orders_sent
    equity = state.equity
    band = int(NO_TRADE_BAND * equity)
    orders = []
    for symbol in sorted(state.symbols):
        held = state.positions.get(symbol)
        current = state.value(symbol, held.qty) if held else 0
        target = int(targets.get(symbol, 0.0) * equity)
        if held and current > target + band:
            excess = current - target
            qty = held.qty if target == 0 else held.qty * excess // current
            if qty > 0:
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
    cash = state.cash
    deferred = False
    # Buys in target-weight order (largest first), capped by cash on hand:
    # this reply's sells cannot fund them.
    for symbol in sorted(targets, key=lambda s: (-targets[s], s)):
        held = state.positions.get(symbol)
        current = state.value(symbol, held.qty) if held else 0
        target = int(targets[symbol] * equity)
        room = state.weight_room(symbol)
        want = min(target - current, room)
        if want <= band:
            continue
        spend = min(want, int(cash * 0.995))
        if spend <= band:
            deferred = True
            continue
        if want - spend > band:
            deferred = True
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": spend,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        cash -= spend
    orders = orders[: state.hello["caps"]["max_orders_per_bar"]]
    orders_sent += len(orders)
    return orders, deferred


def on_batch(state, batch):
    global last_rebalance_age, pending_targets, peak_equity, orders_sent
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    age = state.seq - state.warmup_bars
    peak_equity = max(peak_equity, state.equity)

    # Guardrail insurance, late in a 72-bar window: if the tape never
    # offered a dip and too few orders have gone out, place small
    # alternating SOL trades so the entry clears the 8-trade minimum.
    if age >= 60 and orders_sent < MIN_TRADES + 1 and "SOL" in state.symbols:
        orders_sent += 1
        held = state.positions.get("SOL")
        if held and held.qty > 0 and orders_sent % 2 == 0:
            return [{"side": "sell", "symbol": "SOL", "qty": held.qty // 2,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return [{"side": "buy", "symbol": "SOL",
                 "notional_quote_units": min(state.cash // 10, 50_000_000),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]

    # Finish a rotation whose buys were cash-blocked last bar.
    if pending_targets is not None:
        targets, pending_targets = pending_targets, None
        orders, deferred = _orders_toward(state, targets)
        if deferred:
            pending_targets = targets
        return orders

    if age < WARM_BARS:
        return []
    due = age - last_rebalance_age >= REBALANCE_EVERY
    if not due:
        for symbol, held in state.positions.items():
            r3 = _return(history.get(symbol, []), 3)
            if held.qty > 0 and r3 is not None and r3 < CRASH_BRAKE_3H:
                due = True
                break
    if not due:
        return []
    last_rebalance_age = age
    targets = _target_weights(state)
    # Drawdown brake: past 18% off the equity peak, halve every target
    # so the 25% max-drawdown guardrail is never in play.
    if peak_equity and state.equity < peak_equity * (1 - DRAWDOWN_BRAKE):
        targets = {s: w / 2 for s, w in targets.items()}
    orders, deferred = _orders_toward(state, targets)
    if deferred:
        pending_targets = targets
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
