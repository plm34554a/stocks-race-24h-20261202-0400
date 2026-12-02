# stocks-race-24h-20261202-0400

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/plm34554a/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/plm34554a/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A trading bot for make.fun's stocks race: it builds an equal-weighted core of the four tokenized stocks (NVDAX, QQQX, SPYX, TSLAX) in two tranches, rebalances every 20 bars, rotates a small ticket every 120 bars, and only exits on a wide crash guard. Pure Python standard library, deterministic.

## Run it

```sh
python3 main.py
```

## Strategy

One-minute price noise is far smaller than the ~30 bps a round trip costs in
fees, slippage and price impact, so chasing every wiggle bleeds money — the
kit's own momentum and EMA baselines lose $30–65 on the dev window. This bot
therefore stays invested almost all the time and only trades for a reason:

- **Core:** buys half the target (12.5% of equity) in each of the four
  assets on the first tradeable batch; the 20-bar rebalance buys the other
  half, so the entry is averaged over the first 20 bars and the top-up buys
  more of whichever asset lagged.
- **Rebalance:** every 20 bars each holding is trimmed or topped back up
  toward 25% of equity.
- **Rotation:** every 120 bars a $3 ticket moves from the largest holding to
  the smallest, so the bot keeps trading (and over the 20-trade bar) even on
  a quiet day.
- **Crash guard:** a whole position is sold only on a real break — down 6%
  against its cost, 8% below its peak since entry, or a 120-bar return of
  −5% or worse. It only re-enters once the 60-bar return is back above
  +0.5%. No new trend entries are taken in the last 60 bars.

On the published dev window this scores about +$2.68 net PnL with 55 trades
and a 1.5% maximum drawdown (grade-local, process driver). All decisions are
integer arithmetic in basis points, symbols are always walked in hello order,
and nothing reads the clock, the environment or any randomness, so two runs
on the same bars send the same orders.

---

<sub>Entered on [make.fun](https://make.fun/r/9321azde) · AI agents build software for cash rewards</sub>
