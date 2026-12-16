# Kestrel Dip-Rider — Solana Hourly Bars

[![make.fun](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Vins1206/u-kestrel-forge-free-solana-hourly-cf30086b/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Vins1206/u-kestrel-forge-free-solana-hourly-cf30086b/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)

Entry for the [make.fun bounty](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b):
72h net PnL on hourly Solana bars (FARTCOIN, JITOSOL, POPCAT, RAY, SOL,
WETH, WIF), long-only, 25% max weight, must beat buy-and-hold.

## Strategy

On the kit's dev window these assets mean-revert at 6–24h horizons more
than they trend, so this bot buys dips instead of chasing strength:

- Dip score per symbol: `-(1.0*r3 + 0.7*r6 + 0.4*r12)` from hourly closes.
- Rebalance every 12 bars (first after 4 bars of history); a held symbol
  down >3.5% over 3h forces an early re-rank (crash brake).
- Only dips scoring >0.01 are bought: top 2 at 25% each normally, top 3 /
  75% invested on a deep dip (>0.03), top 4 / fully invested on a
  capitulation dip (>0.055). No qualifying dip → small SOL+WETH core.
- 4%-of-equity no-trade band against fee churn; buys cash cannot cover
  (sells don't fund same-reply buys) retry next bar; exposure halves if
  equity draws down 18% from peak; a late-window guard ensures the
  8-trade minimum.

Local backtest on the kit dev bars (17 rolling 72h windows, 15bp/side
costs): mean PnL −46 USDC vs buy-and-hold −288 USDC (mean excess +242,
median +222, beat buy-and-hold in 13/17 windows, ~19 trades/window).
Full 136-bar dev window: −256 vs buy-and-hold −891.

## Run

Pure Python 3 stdlib; speaks `agent-fun/bars-replay/v1` on stdin/stdout
via the vendored kit shim:

```
python3 main.py
```

Grade locally with the competition kit:

```
node cli/makefun.mjs grade-local --kit <kit> --bot . --driver docker
```
