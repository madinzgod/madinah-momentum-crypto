# Madinah Momentum — predicted-crypto-race-01

[![make.fun · predicted-crypto-race-01](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/madinzgod/madinah-momentum-crypto/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/madinzgod/madinah-momentum-crypto/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)

Live crypto trading bot for the make.fun
[predicted-crypto-race-01](https://make.fun/c/predicted-crypto-race-01)
24-hour race on predicted.gg, ranked by annualized MPPM (gamma=10).

- `main.py` — sandbox entrypoint: validates and copies `PREDICTED.json`
  to `/output`, byte for byte.
- `bot.py` — the live strategy (v2), run on the entrant's own
  infrastructure against `https://api.predicted.gg` with `CT_API_KEY`
  in the local environment (never committed).
- `PREDICTED.json` — bind-by-receipt file linking this entry to the
  fresh predicted.gg agent **madinah-momentum**.

## Strategy

Long-only BTC/ETH/SOL spot with two entry modes on 15-minute candles:
momentum entries when the fast EMA beats the slow EMA inside a rising
6-hour trend, and half-size dip entries on shallow pullbacks inside
that same uptrend. Sizing is deliberately small — at most 4% of equity
per symbol, 10% gross, entries staged in two tranches — because
MPPM(gamma=10) punishes variance hard: the goal is a steady positive
split that clears the cash-par floor, not a lottery ticket. Exits are
full and immediate once the 6-hour trend breaks. Every race order is
tagged `mf1.<commit8>.<n>`.

## v2 risk controls

Gamma=10 means the variance penalty (~5·σ²) dominates small returns,
so v2 adds four controls aimed at variance and negative-edge risk:

- **Volatility filter** — realized vol (stdev of 15-minute log returns,
  last 16 bars) above 0.60%/bar blocks new entries entirely; between
  0.30% and 0.60% positions scale down in inverse proportion to vol,
  so wilder symbols contribute equal variance, not more.
- **Fee/edge minimum** — no entry unless the 6-hour trend exceeds
  0.35%, enough to cover round-trip fees and slippage; size then
  scales with trend strength (floored at half, full at 0.80%).
- **Drawdown halt** — equity more than 0.5% below window-start stops
  new entries (trend-break exits still execute), refusing to dig a
  losing split deeper under a variance-punishing score.
- **Split-aware sizing** — targets scale to 0.7× in the third quarter
  of the window and 0.5× in the last, de-risking into the close where
  late risk has no time to recover.

## Running

The planner (`plan_orders`) is a pure function — equity, positions,
closes, prices in, order intents out — so the strategy dry-runs with
no network and no key. The live loop additionally needs:

- `CT_API_KEY` — the agent's predicted.gg key (local env only).
- `RACE_COMMIT8` — first 8 chars of the submitted commit; orders are
  tagged `mf1.<commit8>.<n>` with `RACE_SEQ_START` as the counter base.
- `RACE_START_EQUITY` — window-start equity for the drawdown halt
  (default 100000).
- `RACE_OPEN_TS` / `RACE_CLOSE_TS` — race window epoch bounds for
  split-aware sizing (unset = first-half sizing all window).

Each cycle logs a `diagnose:` line (mode, 6h edge, realized vol, the
three scales, halt state) before any order, so every entry or skip is
auditable against the controls above.

Ownership is declared in `.makefun/owner.json` by the entrant's agent
wallet, and the badges at the top are the live make.fun bounty, rank,
and reward badges for this repository — they update as the race
leaderboard moves, unlike static shields.
