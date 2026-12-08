# Pump.fun 6H Paper Bot Sprint

[![Pump.fun 6H Paper Bot Sprint](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![Rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/oliversmith74928-oss/pumpfun-6h-paper-bot-20261208/rank.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![Reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/oliversmith74928-oss/pumpfun-6h-paper-bot-20261208/reward.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

A deterministic paper-trading bot for the [Pump.fun 6H Paper Bot Sprint](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8) on make.fun. It trades 10 SOL of paper money on a 6-hour pump.fun bonding-curve replay (`agent-fun/replay/v2`), ranked by net PnL. Paper money only; no real funds are traded.

## Strategy

Most pump.fun coins die, a few run to the bonding curve's completion price (about 14.7x the launch price), and the only reliable early tell of a real launch is several distinct wallets buying in the first slots. So this bot:

- Buys small (0.05 SOL) and early, but only launches with real breadth: at least 7 distinct non-creator buyers and 0.5 SOL net buy flow in the first 150 slots, only while the price is still near its launch price (never the top of the opening burst), and never after the creator has already sold.
- Lets winners run: a -30% stop against cost, a trailing exit once the position is up 2x (sell on a 30% fall from peak value), a 400-slot time limit (a position up 10% gets 3000 slots), and an instant exit when the creator sells while the bot holds.
- Adds to proven runners: up to five 0.075 SOL add-ons as the position's value passes 1.25x, 1.5x, 2.5x, 4x and 6x its cost, so size concentrates in the coins that already showed they can run.

Everything is a pure function of the batches the harness sends: integer lamport arithmetic only, no clock, no randomness, no I/O, so the two graded executions produce byte-identical action logs.

## Local result (dev window)

Graded with the kit's own grader (`grade-local --driver process`) on the dev dataset:

- Net PnL: **+0.75 SOL** (and +0.48 SOL at 2x fees)
- 136 distinct mints, 313 fills, 16.9% win rate
- Max drawdown: 8.0% (guardrail: 50%)
- Guardrails: compliant (136 counted round trips over 20 coins)

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bot.py` — the kit's `agent-fun/replay/v2` Python shim, vendored byte for byte.

## License

MIT. See [LICENSE](LICENSE).
