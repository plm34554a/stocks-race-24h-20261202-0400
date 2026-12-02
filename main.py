"""Stocks race bot: an equal-weight core with a wide crash guard and rotation.

The bot trades the four tokenized stocks (NVDAX, QQQX, SPYX, TSLAX) against
USDC on 1-minute bars, speaking agent-fun/bars-replay/v1 through the kit's
Python shim (vendored under vendor/).

Idea, in one paragraph: one-minute price noise is far smaller than the
~30 bps a round trip costs in fees, slippage and impact, so chasing every
wiggle bleeds money (the kit's own momentum and EMA baselines lose $30-65 on
the dev window). This bot therefore stays invested almost all the time and
only trades for a reason: it buys half its equal-weight core (12.5% of equity
in each asset) on the first tradeable batch and lets the 20-bar rebalance buy
the other half, so the entry is averaged over the first 20 bars and the
top-up buys more of whichever asset lagged; it then rebalances back toward
equal weights every 20 bars, and rotates a small $3 ticket from the largest
holding to the smallest every 120 bars, which keeps it trading (and over the
20-trade bar) even on a quiet day. A wide crash guard sells a whole position
only on a real break -- down 6% against its cost, 8% below its peak since
entry, or a 120-bar return of -5% or worse -- and it only re-enters once the
60-bar return is back above +0.5%. No new trend entries are taken in the
last 60 bars.

Every decision is integer arithmetic in basis points, the symbols are always
walked in hello order, and nothing reads the clock, the environment or any
randomness, so two runs on the same bars send the same orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy constants (all in basis points unless noted) ---
TARGET_BPS = 2500          # 25% of equity per asset
INITIAL_BPS = TARGET_BPS // 2  # first tranche: half the target per asset
MAX_SLIP_BPS = 300         # 3% slippage cap on every order
GUARD_BPS = 600            # sell if a position is down 6% against its cost
TRAIL_BPS = 800            # sell if a close is 8% under its peak since entry
EXIT_R120_BPS = -500       # sell if the 120-bar return is -5% or worse
REENTER_BPS = 50           # re-enter once the 60-bar return is +0.5% or better
REBALANCE_EVERY = 20       # rebalance to equal weights every 20 bars
ROTATE_EVERY = 120         # rotate a small ticket every 120 bars
ROTATE_AT = 60             # ... on bars where seq % 120 == 60
ROTATE_USDC = 3_000_000    # $3 in micro-USDC
STOP_ENTRY_SEQ = 1380      # no new trend entries in the last 60 bars


class Bot:
    """Per-run strategy state; one instance per execution."""

    def __init__(self, state):
        self.state = state
        self.symbols = [s["symbol"] for s in state.hello["symbols"]]
        self.min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        self.max_orders = int(state.hello["caps"]["max_orders_per_bar"])
        self.max_weight_bps = int(state.hello["caps"]["max_weight_bps"])
        self.closes = {s: [] for s in self.symbols}
        self.peak = {}      # symbol -> highest close seen while holding it
        self.exited = {}    # symbol -> True while the crash guard keeps it out
        self.started = False

    # -- helpers ---------------------------------------------------------
    def ret_bps(self, symbol, lookback):
        """Return in bps over the last `lookback` bars, or None without history."""
        hist = self.closes[symbol]
        if len(hist) <= lookback:
            return None
        then = hist[-1 - lookback]
        now = hist[-1]
        if then <= 0:
            return None
        return (now - then) * 10000 // then

    def value(self, symbol):
        """Current value of the held position at the latest close, or 0."""
        held = self.state.positions.get(symbol)
        if held is None or held.qty <= 0:
            return 0
        return self.state.value(symbol, held.qty)

    # -- order planning --------------------------------------------------
    def decide(self):
        """Return the merged order list for this batch (sells first)."""
        state = self.state
        seq = state.seq
        sells = {}   # symbol -> qty
        buys = {}    # symbol -> notional quote units

        def add_sell(symbol, qty):
            if qty > 0:
                sells[symbol] = sells.get(symbol, 0) + qty

        def add_buy(symbol, notional):
            if notional > 0:
                buys[symbol] = buys.get(symbol, 0) + notional

        if state.warming_up:
            return []
        if not self.started:
            # First tradeable batch: buy half the core in each asset. The
            # 20-bar rebalance below buys the other half, so the entry is
            # averaged over the first 20 bars and the top-up favours the
            # asset that lagged.
            self.started = True
            for symbol in self.symbols:
                if state.close(symbol) is None:
                    continue
                add_buy(symbol, state.equity * INITIAL_BPS // 10000)
                close = state.close(symbol)
                if close is not None:
                    self.peak[symbol] = close
            return self._merge(sells, buys)

        # Crash guard and re-entry, per asset.
        for symbol in self.symbols:
            close = state.close(symbol)
            if close is None:
                continue
            held = state.positions.get(symbol)
            if held is not None and held.qty > 0:
                self.peak[symbol] = max(self.peak.get(symbol, close), close)
                val = self.value(symbol)
                r120 = self.ret_bps(symbol, 120)
                if (val * 10000 <= held.cost * (10000 - GUARD_BPS)
                        or close * 10000 <= self.peak[symbol] * (10000 - TRAIL_BPS)
                        or (r120 is not None and r120 <= EXIT_R120_BPS)):
                    add_sell(symbol, held.qty)
                    self.exited[symbol] = True
                    self.peak.pop(symbol, None)
            elif self.exited.get(symbol):
                if seq >= STOP_ENTRY_SEQ:
                    continue
                r60 = self.ret_bps(symbol, 60)
                if r60 is not None and r60 >= REENTER_BPS:
                    add_buy(symbol, state.equity * TARGET_BPS // 10000)
                    self.peak[symbol] = close
                    self.exited[symbol] = False

        # Rebalance toward equal weights every 20 bars.
        if seq % REBALANCE_EVERY == 0:
            for symbol in self.symbols:
                if state.close(symbol) is None:
                    continue
                val = self.value(symbol)
                target = state.equity * TARGET_BPS // 10000
                diff = val - target
                if diff >= self.min_notional:
                    held = state.positions.get(symbol)
                    if held is not None and held.qty > 0 and val > 0:
                        add_sell(symbol, held.qty * diff // val)
                elif diff <= -self.min_notional and not self.exited.get(symbol):
                    add_buy(symbol, -diff)

        # Rotation: every 120 bars move $3 from the largest holding to the
        # smallest, so the bot keeps trading even on a quiet day.
        if seq % ROTATE_EVERY == ROTATE_AT:
            vals = {}
            for symbol in self.symbols:
                if not self.exited.get(symbol):
                    vals[symbol] = self.value(symbol)
            if len(vals) >= 2:
                big = max(vals, key=lambda s: vals[s])
                small = min(vals, key=lambda s: vals[s])
                if big != small and vals[big] > 0:
                    held = state.positions.get(big)
                    if held is not None and held.qty > 0:
                        amt = ROTATE_USDC if ROTATE_USDC < vals[big] else vals[big]
                        add_sell(big, held.qty * amt // vals[big])
                    add_buy(small, ROTATE_USDC)

        return self._merge(sells, buys)

    def _merge(self, sells, buys):
        """Turn per-symbol intents into valid orders (sells first, then buys)."""
        state = self.state
        orders = []
        # Sells: cap the merged qty at the position; drop a partial sell that
        # would be worth less than the minimum notional.
        for symbol in self.symbols:
            qty = sells.get(symbol, 0)
            if qty <= 0:
                continue
            held = state.positions.get(symbol)
            if held is None or held.qty <= 0:
                continue
            if qty > held.qty:
                qty = held.qty
            if qty < held.qty and state.value(symbol, qty) < self.min_notional:
                continue
            orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                           "max_slippage_bps": MAX_SLIP_BPS})
        # Buys: cap each by the weight room left and all of them by the cash.
        cash_left = state.cash
        planned = {}
        for symbol in self.symbols:
            notional = buys.get(symbol, 0)
            if notional <= 0:
                continue
            room = state.weight_room(symbol) - planned.get(symbol, 0)
            if room <= 0:
                continue
            if notional > room:
                notional = room
            if notional > cash_left:
                notional = cash_left
            if notional < self.min_notional:
                continue
            planned[symbol] = planned.get(symbol, 0) + notional
            cash_left -= notional
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIP_BPS})
        return orders[: self.max_orders]


BOT = None


def on_batch(state, batch):
    """Record this batch's closes, then answer with the planned orders."""
    global BOT
    if BOT is None:
        BOT = Bot(state)
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        if symbol in BOT.closes:
            BOT.closes[symbol].append(int(bar["c"]))
    try:
        return BOT.decide()
    except Exception as exc:  # never break the protocol on a bad bar
        sys.stderr.write("bot error on batch %d: %r\n" % (state.seq, exc))
        return []


makefun_bars.run(on_batch)
