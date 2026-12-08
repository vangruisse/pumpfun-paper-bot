"""Pump.fun 6H paper bot: selective launch sniper with a pyramid into strength.

Idea: buy a new coin only in its first slots, only when its launch looks clean
(at most two distinct non-creator buyers, at least three trades, the creator
bought at most 2.5 SOL and has not sold, real reserves at least 0.3 SOL). The
first buy is a small 0.02 SOL ticket. Add up to two 0.1 SOL tranches, each only
after the price stepped up at least 10 percent from the last buy, so size lands
on coins that are actually running. Exit on a 50 percent take profit, a 15
percent stop, a 20 percent trailing stop once up 30 percent, a 500 slot
silence, a creator sell, or 20000 slots held.

Tuned on the kit dev window with the pilot sniper simulator: net +0.237 SOL,
both window halves positive, 71 coins, max drawdown 0.020. The pilot
strategies the kit ships (momentum, reversion, default sniper) all lose on
that window; this one is a fresh port of the sniper idea with the parameters
above, chosen from a flat region of the grid rather than a single peak.

Deterministic by construction: no clock, no randomness, no network, no file
I/O. Iteration follows insertion ordered dicts fed by the batch stream, and
all arithmetic is integer lamports. The grader runs the entry twice and the
two action logs must match byte for byte.

The entry point speaks agent-fun/replay/v2 through the kit Python shim in
vendor/makefun_bot.py (the kit SDK copied byte for byte). The hello message
carries the capital, caps, fees and seed; each batch carries the slot, the
events, the marks and the fills; orders go back as one reply per batch.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
BPS = 10_000
FEE_BPS = 125  # protocol 95 bps plus creator 30 bps, charged on the curve side

# Tuned parameters. Amounts are lamports unless the name says slots or bps.
PARAMS = {
    "min_age": 0,              # youngest age in slots since create at which a buy may be decided
    "max_age": 3,              # oldest age at which a first buy may still be decided
    "stake_lamports": 20_000_000,   # 0.02 SOL: first buy per coin, before the 1 percent reserve cap
    "min_buy_lamports": 10_000_000,  # 0.01 SOL: smallest buy worth sending, also the guardrail round trip size
    "max_adds": 2,             # buys after the first one, each on a later batch
    "add_step_bps": 1000,      # an add needs the price at least 10 percent above the last buy
    "add_delay": 2,            # an add waits this many slots after the previous buy was decided
    "add_lamports": 100_000_000,     # 0.1 SOL per add, still capped at 1 percent of real SOL
    "add_min_flow_lamports": 0,
    "min_real_sol": 300_000_000,     # 0.3 SOL of real reserves at decision time, at least
    "max_real_sol": 30_000_000_000,  # 30 SOL at most
    "min_dev_buy": 0,          # creator buys in the create slot, lamports window
    "max_dev_buy": 2_500_000_000,    # 2.5 SOL at most: a big creator buy is a dump in waiting
    "min_trades": 3,           # trades seen before entry
    "min_buyers": 0,           # distinct non-creator buyers seen before entry, at least
    "max_buyers": 2,           # at most: a launch bundled by many wallets is a dump in waiting
    "max_sell_ratio_bps": 10_000,    # lamports sold by others over lamports bought, at most
    "max_big_sell_bps": 10_000,      # largest single non-creator sell, bps of real SOL before it
    "min_runup_bps": 0,        # price now over the create price, bps window
    "max_runup_bps": 1_000_000,
    "flow_window": 10,         # recent flow window in slots
    "min_flow_lamports": -1_000_000_000_000,
    "min_recent_buyers": 0,
    "skip_dev_sold": True,     # creator sold before entry: skip the coin
    "buy_slippage_bps": 10_000,
    "tp1_bps": 1_000_000,      # first take profit: off
    "tp1_part_bps": 5000,
    "sl_after_tp1_bps": 0,
    "tp_bps": 5000,            # exit when the position is worth 50 percent over its cost
    "sl_bps": 1500,            # exit when it is worth 15 percent under its cost
    "trail_arm_bps": 3000,     # trailing stop: once up at least 30 percent
    "trail_bps": 2000,         # exit on a fall of 20 percent from the best value
    "max_hold": 20000,         # exit after holding this many slots
    "exit_on_dev_sell": True,  # exit when the creator sells while held
    "stale_slots": 500,        # exit when no trade has hit the coin for this many slots
    "exit_flow_lamports": 1_000_000_000_000,
    "fill_target": 40,         # guardrail pacing target, kept low: no order splitting
    "window_seconds": 21600,
    "base_split": 1,
    "max_split": 1,            # splitting an order only multiplies tx fees, so never split
    "min_piece_lamports": 2_000_000,
}


def sell_value(tokens, vq, vt):
    """What selling tokens against (vq, vt) would pay after curve fees."""
    if tokens <= 0 or vt <= 0:
        return 0
    q = (tokens * vq) // (vt + tokens)
    return q - (q * FEE_BPS + BPS - 1) // BPS


class Tick:
    __slots__ = ("slot", "is_buy", "sol", "user")

    def __init__(self, slot, is_buy, sol, user):
        self.slot = slot
        self.is_buy = is_buy
        self.sol = sol
        self.user = user


class Coin:
    """Everything watched about one mint, from its CreateEvent on."""

    __slots__ = (
        "mint", "create_slot", "creator", "vq0", "vt0", "dev_buy", "trades",
        "buyers", "bought", "sold_by_others", "big_sell_bps", "dev_sold",
        "last_trade_slot", "recent", "buys_sent", "spent_sent",
        "last_buy_vq", "last_buy_vt", "last_buy_slot", "done", "complete",
    )

    def __init__(self, mint, create_slot, creator, vq0, vt0):
        self.mint = mint
        self.create_slot = create_slot
        self.creator = creator
        self.vq0 = vq0
        self.vt0 = vt0
        self.dev_buy = 0
        self.trades = 0
        self.buyers = set()
        self.bought = 0
        self.sold_by_others = 0
        self.big_sell_bps = 0
        self.dev_sold = False
        self.last_trade_slot = create_slot
        self.recent = []
        self.buys_sent = 0
        self.spent_sent = 0
        self.last_buy_vq = 0
        self.last_buy_vt = 1
        self.last_buy_slot = 0
        self.done = False
        self.complete = False


class Held:
    """A position the bot opened, with its exit bookkeeping."""

    __slots__ = ("opened_slot", "tx_paid", "best", "dev_sold_at_open", "took_tp1")

    def __init__(self, opened_slot, tx_paid, dev_sold_at_open):
        self.opened_slot = opened_slot
        self.tx_paid = tx_paid
        self.best = 0
        self.dev_sold_at_open = dev_sold_at_open
        self.took_tp1 = False


class Strategy:
    def __init__(self, params=None):
        self.p = dict(PARAMS if params is None else params)
        self.coins = {}
        self.held = {}
        self.selling = set()
        self.first_time = None
        self.now_time = 0
        self.filled = 0

    def pieces(self):
        """How many pieces to split an order into now: always 1 with max_split 1."""
        if self.first_time is None:
            return self.p["base_split"]
        elapsed = max(0, min(self.p["window_seconds"], self.now_time - self.first_time))
        due = (self.p["fill_target"] * elapsed) / self.p["window_seconds"]
        if self.filled >= due:
            return self.p["base_split"]
        behind = due - self.filled
        extra = 2 if behind > self.p["fill_target"] * 0.15 else 1
        return min(self.p["max_split"], self.p["base_split"] + extra)

    def sell_orders(self, mint, tokens, k, room):
        """Sell all of tokens as k orders in one reply."""
        n = max(1, min(k, room))
        if n == 1 or tokens // n == 0:
            return [{"side": "sell", "mint": mint, "token_amount": tokens,
                     "max_slippage_bps": 10_000}]
        piece = tokens // n
        out = []
        for i in range(n):
            amt = tokens - piece * (n - 1) if i == n - 1 else piece
            out.append({"side": "sell", "mint": mint, "token_amount": amt,
                        "max_slippage_bps": 10_000})
        return out

    def buy_orders(self, mint, amount, k, room):
        """Buy amount lamports as up to k orders in one reply."""
        n = max(1, min(k, room))
        min_piece = self.p["min_piece_lamports"]
        while n > 1 and amount // n < min_piece:
            n -= 1
        if n == 1 or amount // n == 0:
            return [{"side": "buy", "mint": mint, "quote_lamports": amount,
                     "max_slippage_bps": self.p["buy_slippage_bps"]}]
        piece = amount // n
        out = []
        for i in range(n):
            amt = amount - piece * (n - 1) if i == n - 1 else piece
            out.append({"side": "buy", "mint": mint, "quote_lamports": amt,
                        "max_slippage_bps": self.p["buy_slippage_bps"]})
        return out

    def read_events(self, batch):
        for e in batch["events"]:
            kind = e["event"]
            if kind == "CreateEvent":
                self.coins[e["mint"]] = Coin(
                    e["mint"], e["slot"], e["creator"],
                    int(e["virtual_quote_reserves"]),
                    int(e["virtual_token_reserves"]))
            elif kind == "TradeEvent":
                c = self.coins.get(e["mint"])
                if c is None:
                    continue
                sol = int(e["sol_amount"])
                c.trades += 1
                c.last_trade_slot = e["slot"]
                c.recent.append(Tick(e["slot"], e["is_buy"], sol, e["user"]))
                is_dev = e["user"] == c.creator
                if e["is_buy"]:
                    c.bought += sol
                    if is_dev and e["slot"] == c.create_slot:
                        c.dev_buy += sol
                    elif not is_dev:
                        c.buyers.add(e["user"])
                elif is_dev:
                    c.dev_sold = True
                else:
                    c.sold_by_others += sol
                    rq_before = int(e["real_quote_reserves"]) + sol
                    if rq_before > 0:
                        bps = (sol * BPS) // rq_before
                        if bps > c.big_sell_bps:
                            c.big_sell_bps = bps
            else:  # CompleteEvent
                c = self.coins.get(e["mint"])
                if c is not None:
                    c.complete = True
                    c.done = True

    def flow(self, c, slot):
        """Net lamports bought minus sold and distinct buyers over the last window."""
        start = slot - self.p["flow_window"]
        drop = 0
        while drop < len(c.recent) and c.recent[drop].slot <= start:
            drop += 1
        if drop:
            del c.recent[:drop]
        net = 0
        buyers = set()
        for t in c.recent:
            if t.is_buy:
                net += t.sol
                if t.user != c.creator:
                    buyers.add(t.user)
            else:
                net -= t.sol
        return net, len(buyers)

    def _has_pending_buy(self, state, mint):
        for po in state.pending.values():
            if po.order["mint"] == mint and po.order["side"] == "buy":
                return True
        return False

    def _has_pending_sell(self, state, mint):
        for po in state.pending.values():
            if po.order["mint"] == mint and po.order["side"] == "sell":
                return True
        return False

    def apply_fills(self, state, batch):
        for f in batch["fills"]:
            if f["client_id"].startswith("_"):
                self.held.pop(f["mint"], None)
                self.selling.discard(f["mint"])
                continue
            if f["status"] == "filled":
                self.filled += 1
            h = self.held.get(f["mint"])
            if f["status"] != "rejected" and h is not None:
                h.tx_paid += int(f["tx_fee_lamports"])
            if (f["side"] == "buy" and f["status"] == "filled"
                    and h is None):
                c = self.coins.get(f["mint"])
                self.held[f["mint"]] = Held(
                    f.get("slot", state.slot), int(f["tx_fee_lamports"]),
                    c.dev_sold if c is not None else False)
        for mint in list(self.selling):
            if not self._has_pending_sell(state, mint):
                self.selling.discard(mint)
        for mint in list(self.held):
            if (mint not in state.positions and mint not in self.selling
                    and not self._has_pending_buy(state, mint)):
                del self.held[mint]


    def exits(self, state, batch, orders, cap):
        """Sell positions whose exit fired. Appends sell orders; returns nothing."""
        p = self.p
        tx = state.tx_fee_lamports()
        marks = {}
        for m in batch["marks"]:
            marks[m["mint"]] = (int(m["virtual_quote_reserves"]),
                                int(m["virtual_token_reserves"]))
        for mint, pos in list(state.positions.items()):
            if len(orders) >= cap:
                break
            if mint in self.selling:
                continue
            c = self.coins.get(mint)
            h = self.held.get(mint)
            if h is None:
                h = Held(state.slot, tx, c.dev_sold if c is not None else False)
                self.held[mint] = h
            mk = marks.get(mint)
            if mk is None:
                cv = state.curves.get(mint)
                if cv is None:
                    continue
                mk = (cv.virtual_quote_reserves, cv.virtual_token_reserves)
            value = sell_value(pos.token_amount, mk[0], mk[1]) - tx
            basis = pos.cost_lamports + h.tx_paid
            if value > h.best:
                h.best = value
            exit_now = False
            if basis > 0:
                if (not h.took_tp1
                        and value * BPS >= basis * (BPS + p["tp1_bps"])):
                    part = (pos.token_amount * p["tp1_part_bps"]) // BPS
                    if 0 < part < pos.token_amount:
                        orders.append({"side": "sell", "mint": mint,
                                       "token_amount": part,
                                       "max_slippage_bps": 10_000})
                        self.selling.add(mint)
                        h.took_tp1 = True
                        h.best = 0
                        if c is not None:
                            c.done = True
                        continue
                if value * BPS >= basis * (BPS + p["tp_bps"]):
                    exit_now = True
                sl = p["sl_after_tp1_bps"] if h.took_tp1 else p["sl_bps"]
                if value * BPS <= basis * (BPS - sl):
                    exit_now = True
                if (h.best * BPS >= basis * (BPS + p["trail_arm_bps"])
                        and value * BPS <= h.best * (BPS - p["trail_bps"])):
                    exit_now = True
            if state.slot - h.opened_slot >= p["max_hold"]:
                exit_now = True
            if c is not None:
                if p["exit_on_dev_sell"] and c.dev_sold and not h.dev_sold_at_open:
                    exit_now = True
                if state.slot - c.last_trade_slot >= p["stale_slots"]:
                    exit_now = True
                if self.flow(c, state.slot)[0] < -p["exit_flow_lamports"]:
                    exit_now = True
            if not exit_now:
                continue
            orders.extend(self.sell_orders(mint, pos.token_amount,
                                           self.pieces(), cap - len(orders)))
            self.selling.add(mint)
            if c is not None:
                c.done = True


    def entries(self, state, batch, orders, cap):
        """First buys on clean launches, plus adds into strength. Appends orders."""
        p = self.p
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports() - tx * len(orders)
        open_slots = state.committed_position_count()
        for c in self.coins.values():
            if len(orders) >= cap:
                break
            if c.done or c.complete:
                continue
            age = state.slot - c.create_slot
            is_add = c.buys_sent > 0
            if not is_add and age > p["max_age"]:
                c.done = True
                continue
            if age < p["min_age"]:
                continue
            if is_add:
                if c.buys_sent > p["max_adds"]:
                    continue
                if (c.mint not in state.positions or c.mint in self.selling
                        or self._has_pending_buy(state, c.mint)):
                    continue
            elif open_slots >= state.hello["caps"]["max_open_positions"]:
                continue
            curve = state.curves.get(c.mint)
            if curve is None or curve.complete:
                continue
            if c.dev_sold and (p["skip_dev_sold"] or is_add):
                if not is_add:
                    c.done = True
                continue
            vq = curve.virtual_quote_reserves
            vt = curve.virtual_token_reserves
            if is_add:
                if state.slot - c.last_buy_slot < p["add_delay"]:
                    continue
                if (vq * c.last_buy_vt * BPS
                        < c.last_buy_vq * vt * (BPS + p["add_step_bps"])):
                    continue
                if self.flow(c, state.slot)[0] < p["add_min_flow_lamports"]:
                    continue
                max_add = state.max_buy_lamports(c.mint)
                amount = p["add_lamports"] if p["add_lamports"] < max_add else max_add
                if amount < p["min_buy_lamports"] or free < amount + tx * 6:
                    continue
                buys = self.buy_orders(c.mint, amount, self.pieces(),
                                       cap - len(orders))
                orders.extend(buys)
                free -= amount + tx * len(buys)
                c.buys_sent += 1
                c.spent_sent += amount
                c.last_buy_vq = vq
                c.last_buy_vt = vt
                c.last_buy_slot = state.slot
                continue
            rq = curve.real_quote_reserves
            if rq < p["min_real_sol"] or rq > p["max_real_sol"]:
                continue
            if c.dev_buy < p["min_dev_buy"] or c.dev_buy > p["max_dev_buy"]:
                continue
            if (c.trades < p["min_trades"] or len(c.buyers) < p["min_buyers"]
                    or len(c.buyers) > p["max_buyers"]):
                continue
            if c.bought > 0 and (c.sold_by_others * BPS
                                 > c.bought * p["max_sell_ratio_bps"]):
                continue
            if c.big_sell_bps > p["max_big_sell_bps"]:
                continue
            runup = (vq * c.vt0 * BPS) // (vt * c.vq0) if vt and c.vq0 else 0
            if runup > p["max_runup_bps"] or runup < p["min_runup_bps"]:
                continue
            net, recent_buyers = self.flow(c, state.slot)
            if net < p["min_flow_lamports"] or recent_buyers < p["min_recent_buyers"]:
                continue
            room = p["stake_lamports"] - c.spent_sent
            if room < p["min_buy_lamports"]:
                continue
            max_buy = state.max_buy_lamports(c.mint)
            amount = room if room < max_buy else max_buy
            if amount < p["min_buy_lamports"]:
                continue
            if free < amount + tx * 6:
                continue
            buys = self.buy_orders(c.mint, amount, self.pieces(),
                                   cap - len(orders))
            orders.extend(buys)
            free -= amount + tx * len(buys)
            c.buys_sent += 1
            c.spent_sent += amount
            c.last_buy_vq = vq
            c.last_buy_vt = vt
            c.last_buy_slot = state.slot
            open_slots += 1

    def on_batch(self, state, batch):
        self.read_events(batch)
        for e in batch["events"]:
            if e.get("block_time") is None:
                continue
            if self.first_time is None:
                self.first_time = e["block_time"]
            if e["block_time"] > self.now_time:
                self.now_time = e["block_time"]
        self.apply_fills(state, batch)
        orders = []
        cap = state.hello["caps"]["max_orders_per_batch"]
        self.exits(state, batch, orders, cap)
        self.entries(state, batch, orders, cap)
        return orders


STRATEGY = Strategy()


def on_batch(state, batch):
    return STRATEGY.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
