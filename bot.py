"""Madinah Momentum v2 — live crypto strategy for predicted-crypto-race-01.

Runs on the entrant's own infrastructure against https://api.predicted.gg
(CT_API_KEY from the local environment; never committed). The make.fun
sandbox entrypoint is main.py and only copies PREDICTED.json.

v2 is built for MPPM(gamma=10), where the variance penalty is roughly
(gamma/2)*sigma^2 = 5*sigma^2: a split that earns +0.2% with 1% vol
scores worse than cash, while +0.1% with 0.2% vol clears par. So v2
keeps v1's small long-only book and adds four risk controls that cut
variance or refuse negative-edge risk instead of chasing return:

1. Volatility filter. Realized vol is the stdev of 15-minute log
   returns over the last 16 bars (4 hours). Above VOL_SKIP per bar the
   tape is disorderly and no new entry is opened at all; between
   VOL_TARGET and VOL_SKIP the position is scaled down in inverse
   proportion to vol (vol targeting), so a symbol twice as wild gets
   half the notional and contributes the same variance.
2. Fee/edge-aware minimum. A trend entry needs a 6-hour move of at
   least MIN_EDGE before it is worth paying round-trip fees and
   slippage for; thinner "trends" are noise the fee schedule eats.
   Above the minimum, size also scales with edge strength (floored),
   a crude Kelly flavour: stronger witnessed trend, fuller tranche.
3. Drawdown halt. If equity falls more than DRAWDOWN_HALT below the
   window-start equity, no new entries open — the split is already
   losing to cash and gamma=10 punishes digging deeper. Exits on a
   broken trend still execute; the halt only blocks adding risk.
4. Split-aware sizing. The race is scored over splits of the window,
   so risk taken late has less time to recover and lands in the final
   split at full weight. Targets scale down through the second half
   of the window (0.7x in the third quarter, 0.5x in the last),
   progressively de-risking into the close.

Kept from v1: long-only BTC/ETH/SOL spot, at most 4% of equity per
symbol and 10% gross (dip entries at half size), two-tranche staged
entries, full exit when the 6-hour trend breaks, never trade a symbol
whose price cannot be read, and every order tagged mf1.<commit8>.<n>.
The staged genuine entries also clear the >= 10 window-fills gate
without churn: each order is a real position change.
"""

from __future__ import annotations

import json
import math
import os
import statistics
import time
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
MAX_SYMBOL_FRAC = 0.04
MAX_GROSS_FRAC = 0.10
TRANCHES = 2
MIN_ORDER_USD = 250.0

# v2 risk-control constants (per-15-minute-bar units where applicable).
VOL_TARGET = 0.003    # 0.30% stdev per 15m bar: full size at or below
VOL_SKIP = 0.006      # 0.60% per bar: disorderly tape, no new entries
MIN_EDGE = 0.0035     # 6h trend must exceed 0.35% to cover fees/slippage
EDGE_FULL = 0.008     # 6h trend at/above 0.80% earns full edge scale
DRAWDOWN_HALT = 0.005  # halt new entries 0.5% below window-start equity


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def six_hour_return(closes: list[float]) -> float:
    return closes[-1] / closes[-25] - 1.0


def signal_on(closes: list[float]) -> bool:
    """Two-witness trend check on 15-minute closes, oldest first."""
    if len(closes) < 25:
        return False
    fast = ema(closes[-16:], 4)
    slow = ema(closes[-16:], 16)
    return fast > slow and six_hour_return(closes) > 0


def entry_mode(closes: list[float]) -> str | None:
    """'trend' for momentum entries, 'dip' for pullback entries inside a
    still-rising 6-hour trend, None to stand aside.

    v2 adds the fee/edge minimum: both modes require the 6-hour trend
    to clear MIN_EDGE, so the book never pays fees to chase a move too
    thin to survive costs. Dip mode keeps its stricter 0.5% trend
    requirement and never buys a falling knife (1-hour drop < -1%).
    """
    if len(closes) < 25:
        return None
    edge = six_hour_return(closes)
    if edge < MIN_EDGE:
        return None
    if signal_on(closes):
        return "trend"
    one_hour = closes[-1] / closes[-5] - 1.0
    if edge > 0.005 and one_hour > -0.01:
        return "dip"
    return None


def trend_broken(closes: list[float]) -> bool:
    """Exit witness: the 6-hour trend has rolled over decisively."""
    if len(closes) < 25:
        return False
    return six_hour_return(closes) < -0.003


def realized_vol(closes: list[float], bars: int = 16) -> float:
    """Stdev of 15-minute log returns over the last `bars` returns."""
    window = closes[-(bars + 1):]
    if len(window) < 3 or any(c <= 0 for c in window):
        return float("inf")  # unreadable tape counts as extreme vol
    returns = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    return statistics.pstdev(returns)


def vol_scale(closes: list[float]) -> float:
    """0 in disorderly tape, inverse-vol scaling above target, else 1."""
    vol = realized_vol(closes)
    if vol > VOL_SKIP:
        return 0.0
    if vol <= VOL_TARGET:
        return 1.0
    return VOL_TARGET / vol


def edge_scale(closes: list[float]) -> float:
    """Size fraction from trend strength, floored at half once the
    fee/edge minimum has already been cleared by entry_mode."""
    edge = six_hour_return(closes)
    return min(1.0, max(0.5, edge / EDGE_FULL))


def split_scale(window_frac: float) -> float:
    """Progressive de-risking through the second half of the window."""
    if window_frac < 0.5:
        return 1.0
    if window_frac < 0.75:
        return 0.7
    return 0.5


def drawdown_halted(equity: float, start_equity: float | None) -> bool:
    if not start_equity or start_equity <= 0:
        return False
    return equity <= start_equity * (1.0 - DRAWDOWN_HALT)


def target_notional(equity: float, closes: list[float], gross_used: float,
                    window_frac: float = 0.0) -> float:
    """Per-symbol target: v1 caps, scaled by vol, edge, and split phase,
    then clipped by the gross cap. Any zero scale means no new risk."""
    mode = entry_mode(closes)
    if mode is None:
        return 0.0
    scale = vol_scale(closes) * edge_scale(closes) * split_scale(window_frac)
    if scale <= 0:
        return 0.0
    frac = MAX_SYMBOL_FRAC if mode == "trend" else MAX_SYMBOL_FRAC / 2
    want = equity * frac * scale
    room = max(0.0, equity * MAX_GROSS_FRAC - gross_used)
    return min(want, room)


def plan_orders(equity: float, positions: dict[str, float],
                closes_by_symbol: dict[str, list[float]],
                prices: dict[str, float],
                start_equity: float | None = None,
                window_frac: float = 0.0) -> list[dict]:
    """Pure order planner (dry-run testable, no network).

    positions: symbol -> current notional USD. Returns order intents
    with side/notional; the caller tags and submits them. The drawdown
    halt blocks buys only — trend-break exits always go through.
    """
    halted = drawdown_halted(equity, start_equity)
    gross = sum(max(0.0, v) for v in positions.values())
    intents: list[dict] = []
    for symbol in SYMBOLS:
        closes = closes_by_symbol.get(symbol) or []
        price = prices.get(symbol)
        if not closes or not price or price <= 0:
            continue  # never trade blind
        current = positions.get(symbol, 0.0)
        target = target_notional(equity, closes, gross - max(0.0, current),
                                 window_frac)
        if current > 0 and target == 0 and not trend_broken(closes):
            continue  # hysteresis: hold through noise/vol spikes, exit on break
        delta = target - current
        if abs(delta) < MIN_ORDER_USD:
            continue
        if delta > 0:
            if halted:
                continue  # drawdown halt: no new risk, exits unaffected
            # Stage entries: one tranche per evaluation cycle.
            notional = delta / TRANCHES
            if notional >= MIN_ORDER_USD:
                intents.append({"symbol": symbol, "side": "buy",
                                "notional": round(notional, 2)})
                # Planned buys consume gross room immediately, so three
                # simultaneous signals cannot each spend the same cap.
                gross += notional
        else:
            notional = min(current, -delta)
            intents.append({"symbol": symbol, "side": "sell",
                            "notional": round(notional, 2)})
            gross -= notional
    return intents


def diagnose(equity: float, closes_by_symbol: dict[str, list[float]],
             start_equity: float | None = None,
             window_frac: float = 0.0) -> dict[str, dict]:
    """Per-symbol decision snapshot for operator logs: why the planner
    will or will not open risk this cycle. Pure, no network."""
    report: dict[str, dict] = {}
    for symbol in SYMBOLS:
        closes = closes_by_symbol.get(symbol) or []
        if len(closes) < 25:
            report[symbol] = {"mode": None, "reason": "insufficient bars"}
            continue
        report[symbol] = {
            "mode": entry_mode(closes),
            "edge_6h": round(six_hour_return(closes), 5),
            "vol_15m": round(realized_vol(closes), 5),
            "vol_scale": round(vol_scale(closes), 3),
            "edge_scale": round(edge_scale(closes), 3),
            "split_scale": split_scale(window_frac),
            "trend_broken": trend_broken(closes),
        }
    report["_book"] = {
        "equity": equity,
        "drawdown_halted": drawdown_halted(equity, start_equity),
        "window_frac": round(window_frac, 3),
    }
    return report


def fetch_closes(symbol: str) -> list[float]:
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=900"
    req = urllib.request.Request(url, headers={"User-Agent": "madinah-momentum/2.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        rows = json.loads(resp.read().decode())
    return [float(r[4]) for r in reversed(rows)]


def api(method: str, path: str, payload: dict | None = None) -> dict:
    key = os.environ["CT_API_KEY"]
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API_BASE + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "madinah-momentum/2.0")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def window_fraction(now: float | None = None) -> float:
    """Elapsed fraction of the race window from env epoch bounds;
    0.0 (full size) when the bounds are not configured."""
    try:
        opens = float(os.environ["RACE_OPEN_TS"])
        closes = float(os.environ["RACE_CLOSE_TS"])
    except (KeyError, ValueError):
        return 0.0
    if closes <= opens:
        return 0.0
    frac = ((now or time.time()) - opens) / (closes - opens)
    return min(1.0, max(0.0, frac))


def run_once(commit8: str, seq_start: int) -> int:
    account = api("GET", "/v1/account")
    equity = float(account["equity"])
    start_equity = float(os.environ.get("RACE_START_EQUITY", "100000"))
    pos_items = api("GET", "/v1/positions").get("items", [])
    closes = {s: fetch_closes(s) for s in SYMBOLS}
    prices = {s: c[-1] for s, c in closes.items() if c}
    positions: dict[str, float] = {}
    for p in pos_items:
        sym = p.get("symbol")
        if sym in prices:
            positions[sym] = float(p.get("qty", 0)) * prices[sym]
    seq = seq_start
    frac = window_fraction()
    print("diagnose:", json.dumps(
        diagnose(equity, closes, start_equity, frac), sort_keys=True))
    intents = plan_orders(equity, positions, closes, prices,
                          start_equity=start_equity,
                          window_frac=frac)
    for intent in intents:
        seq += 1
        order = {
            "client_order_id": f"mf1.{commit8}.{seq}",
            "symbol": intent["symbol"],
            "asset_class": "crypto",
            "side": intent["side"],
            "type": "market",
            "notional": f"{intent['notional']:.2f}",
            "time_in_force": "gtc",
        }
        accepted = api("POST", "/v1/orders", order)
        print(order["client_order_id"], intent["side"], intent["symbol"],
              intent["notional"], accepted.get("order", {}).get("status"))
    return seq


if __name__ == "__main__":
    commit8 = os.environ["RACE_COMMIT8"].lower()
    seq = int(os.environ.get("RACE_SEQ_START", "0"))
    while True:
        try:
            seq = run_once(commit8, seq)
        except Exception as exc:  # keep the race bot alive across blips
            print("cycle error:", exc)
        if os.environ.get("ONCE") == "1":
            break
        time.sleep(int(os.environ.get("POLL_INTERVAL_SEC", "900")))
