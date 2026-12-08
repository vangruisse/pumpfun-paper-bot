# Pump.fun 6H Paper Bot

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/vangruisse/pumpfun-paper-bot/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8/vangruisse/pumpfun-paper-bot/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8)

A deterministic paper-trading bot for the [Pump.fun 6H Paper Bot Sprint](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8) on make.fun. It trades 10 SOL of paper money on a 6 hour pump.fun bonding-curve replay, ranked by net PnL. Paper money only, no real funds traded.

## Strategy

Selective launch sniper with a pyramid into strength:

- Buy a new coin only in its first 3 slots, and only when the launch looks clean: at most 2 distinct non-creator buyers, at least 3 trades, the creator bought at most 2.5 SOL and has not sold, real reserves at least 0.3 SOL.
- First buy is a small 0.02 SOL ticket. Add up to two 0.1 SOL tranches, each only after the price stepped up at least 10 percent from the last buy, so size lands on coins that are actually running.
- Exit on a 50 percent take profit, a 15 percent stop, a 20 percent trailing stop once up 30 percent, 500 slots of silence, a creator sell, or 20000 slots held.

The bot is a pure function of the batches the harness sends: no clock, no randomness, no network, no file I/O. Two executions produce byte-identical action logs.

## Dev window score (kit grade-local, process driver)

- Net PnL: +0.2113 SOL (return +2.11 percent), 90 percent interval -0.123 .. +0.642 SOL
- 173 fills over 70 coins, 70 round trips, win rate 11.4 percent
- Max drawdown 0.0202 (guardrail limit 0.50)
- Guardrails met: 70 coins hold a round trip of at least 0.01 SOL
- At 2x fees net PnL is still +0.1268 SOL
- Two executions reproduced byte for byte

For comparison on the same dev window, the kit pilot strategies score: momentum -9.39 SOL, reversion -4.02 SOL, default sniper -0.49 SOL, equal weight -0.019 SOL.

## Layout

- `main.py` - the entry point, Python standard library only
- `vendor/makefun_bot.py` - the kit Python SDK shim, copied byte for byte

## Run it

The kit grades it with `node cli/makefun.mjs grade-local --kit <kit> --bot . --driver process` (Python 3.13 on PATH).
