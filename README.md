# Vanguard · Portfolio risk engine

A standalone Python extract from a paper-trading system. It addresses a failure mode where a strategy submits a batch of limit orders while the positions table still appears empty.

## The pending-order problem

Suppose the limit is three positions. Three orders have been accepted and none has filled. A check that counts only filled positions reports three free slots. [The admission check](risk.py) counts outstanding orders as well, so the next request is declined.

| Check | What it considers |
| --- | --- |
| can_open_position | Halt state, occupied slots, duplicate assets and grouped exposures |
| size_position | Stop distance, cost allowance, outstanding commitments and remaining margin |
| check_total_risk | Aggregate stop exposure and margin for positions and pending entries |

## Reproduce

Run `python3 -m unittest -v` with Python 3.10 or newer. The [regression suite](test_risk.py) uses synthetic orders and no external dependencies.

## Scope

The decision methods come from Vanguard. Lightweight records and illustrative limits replace the application configuration, event bus and database. No broker connection or order routing is included.

Callers must provide consistent snapshots and serialize admissions. Two concurrent checks against the same stale snapshot could both pass. Asset groups are static categories. The calculations do not model liquidation, gaps or exchange-specific collateral rules.
