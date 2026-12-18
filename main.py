"""Hourly Solana bars bot for agent-fun/bars-replay/v1.

Self-contained and deterministic: no network, no clock, no randomness.
It speaks the line protocol directly (hello / batch / done in, one reply
per batch out) and trades a cross-sectional momentum book:

* every symbol is scored on 6h / 12h / 24h close momentum plus a fast-vs-
  slow EMA gap, all divided by its recent hourly volatility;
* market breadth (share of symbols with positive 12h momentum) sets the
  total exposure with no forced floor, so a falling tape sits in cash
  while a rising tape is close to fully invested -- the point is to
  beat buy-and-hold in both directions, not to mirror it;
* only clear trends are bought: a symbol needs a volatility-scaled
  score above 0.35 to enter, the top three such scores share the
  exposure, each capped just under the 25% weight limit, and the book
  is rebalanced every six bars so hourly noise does not churn it
  through fees;
* between rebalances a position is cut outright on a sharp drop from
  its entry cost or from the highest close seen since entry;
* late in the window, if too few orders have been sent to clear the
  minimum-trades guardrail, the entry bar drops and rebalancing runs
  every bar until the book has traded enough.
"""

import json
import math
import sys

SLIPPAGE_BPS = 900          # bound on next-open move vs latest close
REBALANCE_EVERY = 6         # bars between scheduled rebalances
TOP_N = 3                   # symbols held at once
WEIGHT_CAP = 0.235          # per-symbol target cap (limit is 0.25)
MIN_TRADE_FRAC = 0.012      # ignore rebalances smaller than this of equity
STOP_FROM_COST = -0.045     # exit if down this much from entry cost
TRAIL_FROM_PEAK = -0.06     # exit if down this much from peak close
ENTRY_SCORE = 0.35          # minimum trend score to buy a symbol
RESCUE_AFTER = 54           # trade bar from which the guardrail rescue arms
RESCUE_MIN_ORDERS = 9       # orders sent by then, or the entry bar drops
RESCUE_SCORE = 0.05         # relaxed entry score while rescuing


class Book:
    """Per-symbol close history plus entry/peak marks for held names."""

    def __init__(self, hello):
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {sym: [] for sym in self.meta}
        self.peak = {}
        self.order_seq = 0
        self.orders_sent = 0

    def note_bar(self, bar):
        sym = bar["symbol"]
        if sym in self.closes:
            self.closes[sym].append(int(bar["c"]))

    def value(self, sym, qty):
        """Quote units a quantity is worth at the latest close."""
        hist = self.closes.get(sym) or []
        if not hist or qty <= 0:
            return 0
        meta = self.meta[sym]
        num = qty * hist[-1] * 10 ** self.quote_scale
        den = 10 ** (meta["qty_scale"] + meta["price_scale"])
        return num // den

    def momentum(self, sym, hours):
        hist = self.closes[sym]
        if len(hist) <= hours or hist[-1 - hours] <= 0:
            return None
        return hist[-1] / hist[-1 - hours] - 1.0

    def volatility(self, sym, hours=24):
        hist = self.closes[sym][-(hours + 1):]
        if len(hist) < 4:
            return 0.01
        rets = [math.log(hist[i] / hist[i - 1]) for i in range(1, len(hist))
                if hist[i] > 0 and hist[i - 1] > 0]
        if len(rets) < 3:
            return 0.01
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.0015)

    def ema_gap(self, sym, fast=6, slow=18):
        hist = self.closes[sym]
        if len(hist) < 4:
            return 0.0

        def ema(span):
            alpha = 2.0 / (span + 1)
            acc = float(hist[0])
            for price in hist[1:]:
                acc += alpha * (price - acc)
            return acc

        slow_ema = ema(slow)
        return ema(fast) / slow_ema - 1.0 if slow_ema > 0 else 0.0

    def score(self, sym):
        """Volatility-scaled trend score; None until some history exists."""
        parts = []
        for hours, weight in ((6, 0.45), (12, 0.35), (24, 0.20)):
            mom = self.momentum(sym, hours)
            if mom is not None:
                parts.append((mom, weight))
        if not parts:
            mom = self.momentum(sym, 2)
            if mom is None:
                return None
            parts = [(mom, 1.0)]
        total_w = sum(w for _, w in parts)
        trend = sum(m * w for m, w in parts) / total_w
        trend += 0.35 * self.ema_gap(sym)
        return trend / (self.volatility(sym) * math.sqrt(12))

    def next_id(self):
        self.order_seq += 1
        return "o%d" % self.order_seq

    def decide(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            self.note_bar(bar)
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
                for p in account["positions"] if int(p["qty"]) > 0}
        if seq < self.warmup or equity <= 0:
            return []

        # Refresh peak marks; drop marks for names no longer held.
        for sym in list(self.peak):
            if sym not in held:
                del self.peak[sym]
        for sym in held:
            hist = self.closes.get(sym) or []
            if hist:
                self.peak[sym] = max(self.peak.get(sym, hist[-1]), hist[-1])

        orders = []
        stopped = set()
        for sym in sorted(held):
            qty, cost = held[sym]
            worth = self.value(sym, qty)
            hist = self.closes.get(sym) or []
            from_cost = worth / cost - 1.0 if cost > 0 else 0.0
            from_peak = (hist[-1] / self.peak[sym] - 1.0
                         if hist and self.peak.get(sym) else 0.0)
            if from_cost <= STOP_FROM_COST or from_peak <= TRAIL_FROM_PEAK:
                orders.append({"side": "sell", "client_id": self.next_id(),
                               "symbol": sym, "qty": str(qty),
                               "max_slippage_bps": SLIPPAGE_BPS})
                stopped.add(sym)
        if orders:
            self.orders_sent += len(orders)
            return orders

        trade_bar = seq - self.warmup
        # Guardrail rescue: a quiet tape may never clear the entry bar,
        # and an entry under the minimum trade count ranks below every
        # entry that meets it, so late in the window trade on a much
        # weaker signal until enough orders have gone out.
        rescue = (trade_bar >= RESCUE_AFTER
                  and self.orders_sent < RESCUE_MIN_ORDERS)
        if not rescue and trade_bar % REBALANCE_EVERY != 0:
            return []

        scores = {}
        for sym in sorted(self.meta):
            value = self.score(sym)
            if value is not None:
                scores[sym] = value
        if not scores:
            return []

        breadth_hits = 0
        breadth_seen = 0
        for sym in scores:
            mom12 = self.momentum(sym, 12)
            if mom12 is None:
                mom12 = self.momentum(sym, 6)
            if mom12 is not None:
                breadth_seen += 1
                breadth_hits += 1 if mom12 > 0 else 0
        breadth = breadth_hits / breadth_seen if breadth_seen else 0.5
        # No forced floor: cash in a falling tape, near-full in a rising
        # one; the curve is convex so a merely mixed tape stays lightly
        # invested, and only a clear trend (ENTRY_SCORE) is bought.
        exposure = 0.96 * breadth ** 1.5

        entry_bar = RESCUE_SCORE if rescue else ENTRY_SCORE
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
        picks = [(sym, s) for sym, s in ranked if s > entry_bar][:TOP_N]
        targets = {}
        if picks:
            raw = {sym: min(WEIGHT_CAP, exposure / len(picks))
                   for sym, _ in picks}
            # Tilt toward the strongest score, still under the cap.
            best = picks[0][0]
            raw[best] = min(WEIGHT_CAP, raw[best] * 1.15)
            targets = {sym: int(equity * w) for sym, w in raw.items()}

        min_trade = max(1_000_000, int(equity * MIN_TRADE_FRAC))
        sells, buys = [], []
        for sym in sorted(set(held) | set(targets)):
            qty, _cost = held.get(sym, (0, 0))
            current = self.value(sym, qty)
            target = targets.get(sym, 0)
            delta = target - current
            if delta <= -min_trade and qty > 0:
                if target <= 0:
                    sell_qty = qty
                else:
                    sell_qty = qty * (-delta) // max(current, 1)
                if sell_qty > 0:
                    sells.append({"side": "sell",
                                  "client_id": self.next_id(),
                                  "symbol": sym, "qty": str(sell_qty),
                                  "max_slippage_bps": SLIPPAGE_BPS})
            elif delta >= min_trade:
                spend = min(delta, cash)
                if spend >= 1_000_000:
                    buys.append({"side": "buy",
                                 "client_id": self.next_id(),
                                 "symbol": sym,
                                 "notional_quote_units": str(spend),
                                 "max_slippage_bps": SLIPPAGE_BPS})
                    cash -= spend
        # Sells first in the reply; their proceeds never fund these buys
        # (sizing above already respects the cash on hand).
        reply_orders = (sells + buys)[:16]
        self.orders_sent += len(reply_orders)
        return reply_orders


def main():
    book = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            book = Book(msg)
        elif kind == "batch":
            orders = book.decide(msg) if book is not None else []
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
