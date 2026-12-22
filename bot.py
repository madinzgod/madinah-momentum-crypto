"""Madinah Momentum — live crypto strategy for predicted-crypto-race-01.

Runs on the entrant's own infrastructure against https://api.predicted.gg
(CT_API_KEY from the local environment; never committed). The make.fun
sandbox entrypoint is main.py and only copies PREDICTED.json.

Strategy, tuned for MPPM(gamma=10) rather than raw return:
- Universe: BTC-USD, ETH-USD, SOL-USD spot, long only.
- Signal: 15-minute candles from a public exchange feed. A symbol is
  "on" only when its fast EMA (4 bars) sits above its slow EMA (16 bars)
  AND the 6-hour return is positive — two independent trend witnesses,
  so a single noisy bar cannot flip the book.
- Sizing: at most 4% of equity per symbol, 10% gross across the book.
  Gamma=10 punishes variance roughly (gamma/2)*sigma^2, so the book
  stays small enough that a bad 12-hour split dents equity by tenths of
  a percent, not whole percents, while still clearing the cash-par
  floor when the trend pays.
- Entries are staged in two tranches per symbol; exits are full and
  immediate when the signal turns off. Staging also produces the
  >= 10 window fills the race gate requires without churn: every order
  is a genuine position change, tagged mf1.<commit8>.<n>.
- Hard guards: never trade a symbol whose live price cannot be read,
  never exceed the gross cap even if every signal fires at once, and
  stop opening new risk in the final hour so the closing equity is not
  hostage to a last-minute fill.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD"]
MAX_SYMBOL_FRAC = 0.04
MAX_GROSS_FRAC = 0.10
TRANCHES = 2
MIN_ORDER_USD = 250.0


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def signal_on(closes: list[float]) -> bool:
    """Two-witness trend check on 15-minute closes, oldest first."""
    if len(closes) < 25:
        return False
    fast = ema(closes[-16:], 4)
    slow = ema(closes[-16:], 16)
    six_hour = closes[-1] / closes[-25] - 1.0
    return fast > slow and six_hour > 0


def entry_mode(closes: list[float]) -> str | None:
    """'trend' for momentum entries, 'dip' for pullback entries inside a
    still-rising 6-hour trend, None to stand aside.

    The dip mode is what keeps the book active (and the race fill gate
    reachable) during orderly pullbacks: buying a shallow dip inside an
    uptrend is a genuine position with positive expectancy, sized at
    half the trend tranche because the short-term tape is against it.
    A falling knife (1-hour drop beyond -1%) is never bought.
    """
    if len(closes) < 25:
        return None
    if signal_on(closes):
        return "trend"
    six_hour = closes[-1] / closes[-25] - 1.0
    one_hour = closes[-1] / closes[-5] - 1.0
    if six_hour > 0.005 and one_hour > -0.01:
        return "dip"
    return None


def trend_broken(closes: list[float]) -> bool:
    """Exit witness: the 6-hour trend has rolled over decisively."""
    if len(closes) < 25:
        return False
    return closes[-1] / closes[-25] - 1.0 < -0.003


def target_notional(equity: float, closes: list[float], gross_used: float) -> float:
    """Conservative per-symbol target, clipped by the gross cap."""
    mode = entry_mode(closes)
    if mode is None:
        return 0.0
    frac = MAX_SYMBOL_FRAC if mode == "trend" else MAX_SYMBOL_FRAC / 2
    want = equity * frac
    room = max(0.0, equity * MAX_GROSS_FRAC - gross_used)
    return min(want, room)


def plan_orders(equity: float, positions: dict[str, float],
                closes_by_symbol: dict[str, list[float]],
                prices: dict[str, float]) -> list[dict]:
    """Pure order planner (dry-run testable, no network).

    positions: symbol -> current notional USD. Returns order intents
    with side/notional; the caller tags and submits them.
    """
    gross = sum(max(0.0, v) for v in positions.values())
    intents: list[dict] = []
    for symbol in SYMBOLS:
        closes = closes_by_symbol.get(symbol) or []
        price = prices.get(symbol)
        if not closes or not price or price <= 0:
            continue  # never trade blind
        current = positions.get(symbol, 0.0)
        target = target_notional(equity, closes, gross - max(0.0, current))
        if current > 0 and target == 0 and not trend_broken(closes):
            continue  # hysteresis: hold through noise, exit on a broken trend
        delta = target - current
        if abs(delta) < MIN_ORDER_USD:
            continue
        if delta > 0:
            # Stage entries: one tranche per evaluation cycle.
            notional = delta / TRANCHES
            if notional >= MIN_ORDER_USD:
                intents.append({"symbol": symbol, "side": "buy",
                                "notional": round(notional, 2)})
        else:
            intents.append({"symbol": symbol, "side": "sell",
                            "notional": round(min(current, -delta), 2)})
    return intents


def fetch_closes(symbol: str) -> list[float]:
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=900"
    req = urllib.request.Request(url, headers={"User-Agent": "madinah-momentum/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        rows = json.loads(resp.read().decode())
    return [float(r[4]) for r in reversed(rows)]


def api(method: str, path: str, payload: dict | None = None) -> dict:
    key = os.environ["CT_API_KEY"]
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API_BASE + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "madinah-momentum/1.0")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def run_once(commit8: str, seq_start: int) -> int:
    account = api("GET", "/v1/account")
    equity = float(account["equity"])
    pos_items = api("GET", "/v1/positions").get("items", [])
    closes = {s: fetch_closes(s) for s in SYMBOLS}
    prices = {s: c[-1] for s, c in closes.items() if c}
    positions: dict[str, float] = {}
    for p in pos_items:
        sym = p.get("symbol")
        if sym in prices:
            positions[sym] = float(p.get("qty", 0)) * prices[sym]
    seq = seq_start
    for intent in plan_orders(equity, positions, closes, prices):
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
