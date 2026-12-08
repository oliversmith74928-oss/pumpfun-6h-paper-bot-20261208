"""Early-launch lottery bot for the pump.fun 6h paper-trading replay.

Idea, in one paragraph: most pump.fun coins die, a few run to the bonding
curve's completion price (about 14.7x the launch price), and the only reliable
early tell of a real launch is several distinct wallets buying in the first
slots. So this bot buys small and early, but only launches with real breadth
(at least 7 distinct non-creator buyers and 0.5 SOL net buy flow, and only
while the price is still near its launch price, never the top of the opening
burst, and never after the creator has already sold), then lets winners run: a wide stop (-30% of cost), a trailing exit
once the position is up 2x (sell on a 30% fall from its peak value), a
400-slot time limit (a position up 10% gets 3000 slots to run), and an
instant exit when the creator sells while the bot holds (the one reliable
rug tell in the data). The money is made by adding
to proven runners: up to five 0.075 SOL add-ons as the position's value
passes 1.25x, 1.5x, 2.5x, 4x and 6x its cost, so size concentrates in the coins that
already showed they can run. A coin that has not run within 400 slots is
dead money and the slot is freed for the next launch, which is also what
clears the 20-coin bar.

Everything is a pure function of the batches the harness sends: integer
lamport arithmetic only, no clock, no randomness, no I/O, iteration only
over insertion-ordered maps fed by the batch stream, so the two graded
executions produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

LAMPORTS = makefun_bot.LAMPORTS_PER_SOL
BPS = makefun_bot.BPS

# ---- entry filter -------------------------------------------------------
MIN_BUYERS = 7               # distinct non-creator buyers since create
MIN_NET_LAMPORTS = 500_000_000   # 0.5 SOL net buy flow since create
MIN_AGE_SLOTS = 10           # never buy the very first burst
MAX_AGE_SLOTS = 150          # only launches this young may be entered
MAX_RUNUP_NUM = 14           # skip when price is already 14/10 = 1.4x create
MAX_RUNUP_DEN = 10
STAKE_LAMPORTS = 50_000_000      # 0.05 SOL first buy (the adds carry size)
MIN_BUY_LAMPORTS = 10_000_000    # 0.01 SOL: the guardrail's round-trip floor
MIN_ENTRY_LAMPORTS = 30_000_000  # 0.03 SOL: skip launches too thin to matter
ADD_LAMPORTS = 75_000_000        # 0.075 SOL per add-on
ADD_AT = ((5, 4), (3, 2), (5, 2), (4, 1), (6, 1))  # 1.25x, 1.5x, 2.5x, 4x, 6x

# ---- exits --------------------------------------------------------------
STOP_NUM = 7                 # stop loss: value below 7/10 of cost
STOP_DEN = 10
TRAIL_ARM_NUM = 2            # trailing stop arms at 2x cost
TRAIL_ARM_DEN = 1
TRAIL_KEEP_NUM = 7           # ...then exit below 7/10 of the peak value
TRAIL_KEEP_DEN = 10
MAX_HOLD_SLOTS = 400         # about 3 minutes; non-runners are dead money
MAX_HOLD_WINNING_SLOTS = 3000  # a position up 10% gets longer to run
HOLD_WIN_NUM = 11            # "up" means value at least 11/10 of cost
HOLD_WIN_DEN = 10
STALE_SLOTS = 300            # no trade on the coin for this long: exit

MAX_SLIPPAGE_BPS = 10_000    # exits must execute; entries are time-critical
BUY_CAP_MARGIN_NUM = 95      # buy at most 95% of the 1%-of-reserve cap
BUY_CAP_MARGIN_DEN = 100
CURVE_FEE_BPS = 125          # protocol 95 + creator 30 bps


def ceil_div(a, b):
    return -(-a // b)


def liquidation_value(tokens, vq, vt):
    """Lamports selling `tokens` would pay, curve fees deducted (no tx fee)."""
    if tokens <= 0 or vt <= 0:
        return 0
    q = (tokens * vq) // (vt + tokens)
    if q > 0:
        q -= ceil_div(q * CURVE_FEE_BPS, BPS)
    return q


class Coin:
    """Early tape of one launch, from its CreateEvent on."""

    __slots__ = ("created_slot", "creator", "vq0", "vt0", "buyers",
                 "net_lamports", "last_trade_slot", "tried", "dev_sold")

    def __init__(self, created_slot, creator, vq0, vt0):
        self.created_slot = created_slot
        self.creator = creator
        self.vq0 = vq0
        self.vt0 = vt0
        self.buyers = set()
        self.net_lamports = 0
        self.last_trade_slot = created_slot
        self.tried = False
        self.dev_sold = False


class Held:
    """One open position and its exit state."""

    __slots__ = ("entry_slot", "peak_value", "adds", "dev_sold", "exiting",
                 "last_trade_slot")

    def __init__(self, entry_slot):
        self.entry_slot = entry_slot
        self.peak_value = 0
        self.adds = 0
        self.dev_sold = False
        self.exiting = False
        self.last_trade_slot = entry_slot


coins = {}   # mint -> Coin, insertion order (first-seen order)
held = {}    # mint -> Held, insertion order


def on_batch(state, batch):
    slot = batch["slot"]
    tx = state.tx_fee_lamports()
    cap_orders = state.hello["caps"]["max_orders_per_batch"]

    # ---- fold this batch's events into the tapes ------------------------
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(e["slot"], e["creator"],
                                   int(e["virtual_quote_reserves"]),
                                   int(e["virtual_token_reserves"]))
            continue
        if e["event"] != "TradeEvent":
            continue
        c = coins.get(mint)
        if c is None:
            continue
        if mint not in touched:
            touched.append(mint)
        c.last_trade_slot = e["slot"]
        sol = int(e["sol_amount"])
        if e["is_buy"]:
            c.net_lamports += sol
            if e["user"] != c.creator:
                c.buyers.add(e["user"])
        else:
            c.net_lamports -= sol
            if e["user"] == c.creator:
                c.dev_sold = True
                if mint in held:
                    held[mint].dev_sold = True
        h = held.get(mint)
        if h is not None:
            h.last_trade_slot = e["slot"]

    # ---- drop positions the replay already closed -----------------------
    for mint in list(held):
        if mint not in state.positions:
            pending = False
            for p in state.pending.values():
                if p.order["mint"] == mint:
                    pending = True
                    break
            if not pending:
                del held[mint]

    # ---- latest reserves per mint (marks first, else the curve) ---------
    reserves = {}
    for m in batch["marks"]:
        reserves[m["mint"]] = (int(m["virtual_quote_reserves"]),
                               int(m["virtual_token_reserves"]))
    for mint in state.positions:
        if mint not in reserves:
            curve = state.curves.get(mint)
            if curve is not None:
                reserves[mint] = (curve.virtual_quote_reserves,
                                  curve.virtual_token_reserves)

    # ---- register newly filled positions --------------------------------
    for mint in state.positions:
        if mint not in held:
            held[mint] = Held(slot)

    orders = []
    pending_mints = set()
    for p in state.pending.values():
        pending_mints.add(p.order["mint"])

    # ---- exits first, in mint order (deterministic) ---------------------
    for mint in sorted(held):
        if len(orders) >= cap_orders:
            break
        h = held[mint]
        pos = state.positions.get(mint)
        if pos is None or mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is not None and curve.complete:
            continue
        vq, vt = reserves.get(mint, (0, 0))
        if vt <= 0:
            continue
        value = liquidation_value(pos.token_amount, vq, vt) - tx
        if value > h.peak_value:
            h.peak_value = value
        cost = pos.cost_lamports
        exit_now = False
        if h.dev_sold:
            exit_now = True
        elif value * STOP_DEN < cost * STOP_NUM:
            exit_now = True
        elif (h.peak_value * TRAIL_ARM_DEN >= cost * TRAIL_ARM_NUM
              and value * TRAIL_KEEP_DEN < h.peak_value * TRAIL_KEEP_NUM):
            exit_now = True
        elif slot - h.entry_slot > MAX_HOLD_WINNING_SLOTS:
            exit_now = True
        elif (slot - h.entry_slot > MAX_HOLD_SLOTS
              and value * HOLD_WIN_DEN < cost * HOLD_WIN_NUM):
            exit_now = True
        elif slot - h.last_trade_slot > STALE_SLOTS:
            exit_now = True
        if not exit_now:
            continue
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": pos.token_amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        h.exiting = True
        pending_mints.add(mint)

    # ---- add-ons to proven runners --------------------------------------
    free = state.free_cash_lamports()
    for mint in sorted(held):
        if len(orders) >= cap_orders:
            break
        h = held[mint]
        if h.adds >= len(ADD_AT) or h.exiting:
            continue
        pos = state.positions.get(mint)
        if pos is None or mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        vq, vt = reserves.get(mint, (0, 0))
        if vt <= 0:
            continue
        value = liquidation_value(pos.token_amount, vq, vt) - tx
        num, den = ADD_AT[h.adds]
        if value * den < pos.cost_lamports * num:
            continue
        cap = state.max_buy_lamports(mint) * BUY_CAP_MARGIN_NUM // BUY_CAP_MARGIN_DEN
        amount = ADD_LAMPORTS
        if amount > cap:
            amount = cap
        if amount < MIN_BUY_LAMPORTS or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        h.adds += 1
        free -= amount + tx
        pending_mints.add(mint)

    # ---- new entries on launches that traded this batch -----------------
    slots_left = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
    for mint in touched:
        if len(orders) >= cap_orders or slots_left <= 0:
            break
        if mint in held or mint in pending_mints:
            continue
        c = coins.get(mint)
        if c is None or c.tried:
            continue
        age = slot - c.created_slot
        if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
            continue
        if len(c.buyers) < MIN_BUYERS or c.net_lamports < MIN_NET_LAMPORTS:
            continue
        if c.dev_sold:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        # Skip the top of the opening burst: price already 1.4x its launch.
        if (curve.virtual_quote_reserves * c.vt0 * MAX_RUNUP_DEN
                >= c.vq0 * curve.virtual_token_reserves * MAX_RUNUP_NUM):
            continue
        cap = state.max_buy_lamports(mint) * BUY_CAP_MARGIN_NUM // BUY_CAP_MARGIN_DEN
        amount = STAKE_LAMPORTS
        if amount > cap:
            amount = cap
        if amount < MIN_ENTRY_LAMPORTS or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        c.tried = True
        free -= amount + tx
        slots_left -= 1
        pending_mints.add(mint)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
