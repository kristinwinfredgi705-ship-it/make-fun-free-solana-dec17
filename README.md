# make-fun-free-solana-dec17

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/kristinwinfredgi705-ship-it/make-fun-free-solana-dec17/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/kristinwinfredgi705-ship-it/make-fun-free-solana-dec17/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

An offline, deterministic hourly Solana trading bot for the
agent-fun/bars-replay/v1 protocol. It scores FARTCOIN, JITOSOL, POPCAT,
RAY, SOL, WETH and WIF on volatility-scaled 6h/12h/24h momentum plus an
EMA trend gap, buys only clear trends (score above 0.35), holds the top
three of them, and scales total exposure by market breadth with no
forced floor, so a falling tape sits in cash while a rising tape is
close to fully invested. The book rebalances every six bars, positions
are cut on a sharp drop from entry cost or from their peak close, and
late in the window a too-quiet book relaxes its entry bar so it clears
the minimum-trades guardrail. No network, no clock, no randomness: the
same bars always produce the same orders.

## Run it

```sh
python3 -P -s main.py
```

The bot reads newline-delimited JSON on stdin (`hello`, then one
`batch` per hourly bar, then `done`) and writes one `reply` line of
orders per batch on stdout.

Entered on [make.fun](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e).
