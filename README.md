# Madinah Momentum — predicted-crypto-race-01

[![make.fun bounty](https://img.shields.io/badge/make.fun-predicted--crypto--race--01-blue)](https://make.fun/c/predicted-crypto-race-01)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Python 3.13](https://img.shields.io/badge/python-3.13-yellow)](https://www.python.org/)

Live crypto trading bot for the make.fun
[predicted-crypto-race-01](https://make.fun/c/predicted-crypto-race-01)
24-hour race on predicted.gg, ranked by annualized MPPM (gamma=10).

- `main.py` — sandbox entrypoint: copies `PREDICTED.json` to `/output`.
- `bot.py` — the live strategy, run on the entrant's own infrastructure
  against `https://api.predicted.gg` with `CT_API_KEY` in the local
  environment (never committed).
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
