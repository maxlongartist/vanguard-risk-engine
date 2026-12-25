"""Standalone subset of Vanguard. All defaults are illustrative test inputs."""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class Action(Enum):
    OPEN = "open"
    ADD = "add"
    REVERSE = "reverse"
    CLOSE = "close"


@dataclass(frozen=True)
class Order:
    asset: str
    price: float
    remaining: float
    stop_loss: float | None
    action: Action = Action.OPEN
    terminal: bool = False
    order_id: str = "example"


@dataclass(frozen=True)
class Position:
    asset: str
    entry_price: float
    quantity: float
    margin_allocated: float
    stop_loss: float | None


@dataclass(frozen=True)
class Limits:
    max_positions: int = 3
    max_correlated_positions: int = 2
    max_stop_risk_fraction: float = .01
    max_total_stop_risk_fraction: float = .03
    max_position_margin_fraction: float = .2
    max_margin_fraction: float = .4
    default_leverage: float = 1
    crypto_leverage: float = 2
    other_crypto_leverage: float = 1


@dataclass(frozen=True)
class Config:
    risk: Limits = Limits()


MAJOR_CRYPTO = {"BTC", "ETH", "SOL"}
OTHER_CRYPTO = {"HYPE", "LIT", "NEAR", "XRP", "TAO"}
_ASSET_GROUPS = {
    "crypto": MAJOR_CRYPTO | OTHER_CRYPTO,
    "metals": {"XAU", "XAG", "XPT"},
    "energy": {"WTI", "BRENTOIL"},
    "equity": {"NVDA", "TSLA", "US100", "US500", "MU", "DRAM"},
    "fx": {"EURUSD"},
}


def _asset_symbol(value: object) -> str | None:
    """Return a normalized non-empty symbol, or None for malformed input."""
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    return symbol or None


def asset_group(asset: str) -> str:
    normalized = _asset_symbol(asset)
    for group, symbols in _ASSET_GROUPS.items():
        if normalized in symbols:
            return group
    return "other"


def _finite_float(value) -> float | None:
    """Convert a numeric field to a finite float; reject bools and junk."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


class RiskEngine:
    def __init__(self, config: Config = Config(), halt_reason: str = ""):
        self._config = config
        self._kill_switch = bool(halt_reason)
        self._kill_reason = halt_reason
        self._risk_multiplier = 1.0

    def can_open_position(
        self,
        asset: str,
        positions: list[Position],
        open_orders: list[Order],
    ) -> tuple[bool, str]:
        """Check whether a new position is allowed.

        Returns (allowed, reason). reason is empty when allowed=True.
        """
        if self._kill_switch:
            return False, f"kill switch active: {self._kill_reason}"

        normalized_asset = _asset_symbol(asset)
        if normalized_asset is None:
            return False, "asset must be a non-empty symbol"

        risk = self._config.risk
        # Occupancy = open positions + outstanding (non-terminal) pending
        # orders. A pending order is a committed intent to hold a slot, so
        # it must count against the cap or a burst of limit orders bypasses
        # max_positions entirely (the bug that let a single cycle submit the
        # whole universe while Positions stayed at 0).
        pending = [o for o in open_orders if not o.terminal]
        occupancy = len(positions) + len(pending)
        if occupancy >= risk.max_positions:
            return False, (
                f"max positions reached ({occupancy}/{risk.max_positions}: "
                f"{len(positions)} open + {len(pending)} pending)"
            )

        # Check for duplicate asset in positions
        for pos in positions:
            symbol = _asset_symbol(pos.asset)
            if symbol is None:
                return False, "position has an invalid asset symbol"
            if symbol == normalized_asset:
                return False, f"position already open for {asset}"

        # Check for duplicate asset in open orders (pending entry)
        for order in open_orders:
            if order.terminal:
                continue
            symbol = _asset_symbol(order.asset)
            if symbol is None:
                return False, "open order has an invalid asset symbol"
            if symbol == normalized_asset:
                return False, f"open order already pending for {asset}"

        group = asset_group(normalized_asset)
        # Unknown symbols are intentionally not placed in a fabricated
        # correlation bucket. Their ordinary portfolio caps still apply.
        if group != "other":
            correlated = sum(1 for p in positions if asset_group(p.asset) == group)
            correlated += sum(
                1 for o in pending
                if asset_group(o.asset) == group
                and _asset_symbol(o.asset) != normalized_asset
            )
            if correlated >= risk.max_correlated_positions:
                return False, (
                    f"correlated exposure cap reached for {group} "
                    f"({correlated}/{risk.max_correlated_positions})"
                )

        return True, ""

    def size_position(
        self,
        equity: float,
        entry: float,
        stop_loss: float,
        positions: list[Position],
        pending_orders: list[Order] | None = None,
        *,
        asset: str | None = None,
        round_trip_cost_bps: float = 0.0,
    ) -> float:
        """Compute position quantity from risk budget.

        Formula:
          risk_budget = equity * max_stop_risk_fraction
          per_unit_risk = |entry - stop_loss| + execution cost allowance
          quantity = risk_budget / per_unit_risk

        Capped by:
          - max_position_margin_fraction: max_notional = equity * frac
          - remaining margin pool
        """
        risk = self._config.risk
        equity_value = _finite_float(equity)
        entry_value = _finite_float(entry)
        stop_value = _finite_float(stop_loss)
        cost_value = _finite_float(round_trip_cost_bps)
        if None in (equity_value, entry_value, stop_value, cost_value):
            return 0.0
        equity, entry, stop_loss, round_trip_cost_bps = (
            equity_value, entry_value, stop_value, cost_value
        )
        if min(equity, entry, stop_loss) <= 0 or round_trip_cost_bps < 0:
            return 0.0
        if abs(entry - stop_loss) < 1e-12:
            return 0.0
        cost_fraction = round_trip_cost_bps / 10_000
        normalized_asset = None
        if asset is not None:
            normalized_asset = _asset_symbol(asset)
            if normalized_asset is None:
                return 0.0
        per_unit_risk = abs(entry - stop_loss) + max(entry, stop_loss) * cost_fraction
        if per_unit_risk < 1e-12:
            return 0.0

        risk_budget = equity * risk.max_stop_risk_fraction * self._risk_multiplier
        # Allocate the remaining portfolio budget rather than oversizing an
        # otherwise eligible trade and relying on a later rejection. Keep
        # absolute stop distance conservative; never net long/short exposure.
        committed_risk = 0.0
        for position in positions:
            if _asset_symbol(position.asset) is None:
                return 0.0
            entry_price = _finite_float(position.entry_price)
            quantity = _finite_float(position.quantity)
            margin = _finite_float(position.margin_allocated)
            if (
                entry_price is None or entry_price < 0
                or quantity is None or quantity < 0
                or margin is None or margin < 0
            ):
                return 0.0
            stop = None if position.stop_loss is None else _finite_float(position.stop_loss)
            if position.stop_loss is not None and (stop is None or stop <= 0):
                return 0.0
            distance = abs(entry_price - stop) if stop is not None else entry_price
            committed_risk += (distance + max(entry_price, stop or 0) * cost_fraction) * quantity
        for order in pending_orders or ():
            if order.terminal or order.action not in {Action.OPEN, Action.ADD, Action.REVERSE}:
                continue
            if _asset_symbol(order.asset) is None:
                return 0.0
            price = _finite_float(order.price)
            remaining = _finite_float(order.remaining)
            stop = None if order.stop_loss is None else _finite_float(order.stop_loss)
            if price is None or price <= 0:
                return 0.0
            if remaining is None or remaining < 0:
                return 0.0
            if order.stop_loss is not None and (stop is None or stop <= 0):
                return 0.0
            if remaining == 0.0:
                continue
            distance = abs(price - stop) if stop is not None else price
            committed_risk += (distance + max(price, stop or 0) * cost_fraction) * remaining
        portfolio_budget = equity * risk.max_total_stop_risk_fraction * self._risk_multiplier
        risk_budget = min(risk_budget, max(0.0, portfolio_budget - committed_risk))
        quantity = risk_budget / per_unit_risk

        # Cap by per-position margin fraction
        max_notional = equity * risk.max_position_margin_fraction
        # ADD orders must share the original asset allocation, not receive
        # a fresh per-position allowance on every analysis cycle.
        if normalized_asset:
            allocated = sum(
                float(p.entry_price) * float(p.quantity) for p in positions
                if _asset_symbol(p.asset) == normalized_asset
            )
            for o in pending_orders or ():
                if (
                    o.terminal
                    or o.action not in {Action.OPEN, Action.ADD, Action.REVERSE}
                    or _asset_symbol(o.asset) != normalized_asset
                ):
                    continue
                order_price = _finite_float(o.price)
                order_remaining = _finite_float(o.remaining)
                if order_price is None or order_price <= 0:
                    return 0.0
                if order_remaining is None or order_remaining < 0:
                    return 0.0
                if order_remaining == 0.0:
                    continue
                allocated += order_price * order_remaining
            max_notional = max(0.0, max_notional - allocated)
        max_qty_by_margin = max_notional / entry if entry > 0 else 0.0
        quantity = min(quantity, max_qty_by_margin)

        # Cap by remaining margin pool
        used_margin = sum(float(p.margin_allocated) for p in positions)
        # Reserve margin for outstanding pending orders so the shared pool
        # cannot be over-allocated across not-yet-filled entries.
        for po in pending_orders or ():
            if po.terminal or po.action not in {Action.OPEN, Action.ADD, Action.REVERSE}:
                continue
            pending_price = _finite_float(po.price)
            pending_quantity = _finite_float(po.remaining)
            # A malformed pending row must not manufacture margin capacity.
            # Aggregate admission also fails closed below; returning zero
            # here keeps direct callers safe as well.
            if pending_price is None or pending_quantity is None:
                return 0.0
            if pending_price <= 0 or pending_quantity < 0:
                return 0.0
            if pending_quantity == 0.0:
                continue
            lev = self.leverage_for(po.asset)
            used_margin += (
                pending_price * pending_quantity / lev
                if lev > 0 else pending_price * pending_quantity
            )
        max_total_margin = equity * risk.max_margin_fraction
        remaining_margin = max(0.0, max_total_margin - used_margin)
        # The margin pool must use the same asset-aware leverage as the
        # pending-order reservation.  Falling back to the default leverage
        # here overstated capacity for OTHER_CRYPTO (and any future asset
        # class with a different venue leverage policy).
        leverage = self._effective_leverage_for_margin(normalized_asset)
        max_qty_by_pool = (remaining_margin * leverage) / entry if entry > 0 else 0.0
        quantity = min(quantity, max_qty_by_pool)

        # Ensure finite and non-negative
        if not math.isfinite(quantity) or quantity < 0:
            return 0.0

        return quantity

    def check_total_risk(
        self,
        equity: float,
        positions: list[Position],
        pending_orders: list[Order] | None = None,
    ) -> tuple[bool, str]:
        """Check portfolio-wide risk limits.

        Returns (within_limits, reason). reason is empty when within limits.
        """
        risk = self._config.risk
        equity_value = _finite_float(equity)
        if equity_value is None or equity_value < 0:
            return False, (
                "equity must be a finite non-negative number for aggregate "
                "risk admission"
            )
        equity = equity_value

        # Check aggregate stop risk for filled positions and outstanding open
        # intents.  A pending entry already reserves exposure even though it
        # is not a Position yet; omitting it lets several orders collectively
        # exceed the portfolio stop-risk budget before the next fill cycle.
        total_stop_risk = 0.0
        total_margin = 0.0
        for pos in positions:
            if _asset_symbol(pos.asset) is None:
                return False, "position has an invalid asset symbol for aggregate risk admission"
            entry_price = _finite_float(pos.entry_price)
            quantity = _finite_float(pos.quantity)
            margin = _finite_float(pos.margin_allocated)
            if (
                entry_price is None or entry_price < 0
                or quantity is None or quantity < 0
                or margin is None or margin < 0
            ):
                return False, (
                    f"position for {pos.asset} has invalid entry, quantity or "
                    "margin for aggregate risk admission"
                )
            stop = None if pos.stop_loss is None else _finite_float(pos.stop_loss)
            if pos.stop_loss is not None and (stop is None or stop <= 0):
                return False, (
                    f"position for {pos.asset} has invalid stop for aggregate "
                    "risk admission"
                )
            if stop is not None:
                total_stop_risk += abs(entry_price - stop) * quantity
            total_margin += margin

        pending_margin = 0.0
        for order in pending_orders or ():
            if order.terminal or order.action not in {
                Action.OPEN, Action.ADD, Action.REVERSE,
            }:
                continue
            if _asset_symbol(order.asset) is None:
                return False, (
                    f"pending open order {order.order_id} has invalid asset "
                    "for aggregate risk admission"
                )
            remaining = _finite_float(order.remaining)
            if remaining is None or remaining < 0:
                return False, (
                    f"pending open order {order.order_id} has invalid remaining "
                    "for aggregate risk admission"
                )
            if remaining == 0.0:
                continue
            order_price = _finite_float(order.price)
            if order_price is None or order_price <= 0:
                return False, (
                    f"pending open order {order.order_id} has no valid price "
                    "for aggregate risk admission"
                )
            leverage = self.leverage_for(order.asset)
            pending_margin += (
                order_price * remaining / leverage
                if leverage > 0 else order_price * remaining
            )
            if order.stop_loss is not None:
                order_stop = _finite_float(order.stop_loss)
                if order_stop is None or order_stop <= 0:
                    return False, (
                        f"pending open order {order.order_id} has invalid stop "
                        "for aggregate risk admission"
                    )
                total_stop_risk += abs(
                    order_price - order_stop
                ) * remaining

        max_total_risk = equity * risk.max_total_stop_risk_fraction * self._risk_multiplier
        if total_stop_risk > max_total_risk:
            return False, (
                f"total stop risk {total_stop_risk:.2f} exceeds limit "
                f"{max_total_risk:.2f} ({risk.max_total_stop_risk_fraction:.1%} "
                f"of equity x multiplier {self._risk_multiplier:.2f})"
            )

        # Check aggregate margin usage
        total_margin += pending_margin
        max_margin = equity * risk.max_margin_fraction
        if total_margin > max_margin:
            return False, (
                f"total margin {total_margin:.2f} exceeds limit "
                f"{max_margin:.2f} ({risk.max_margin_fraction:.1%} of equity)"
            )

        return True, ""

    def leverage_for(self, asset: str) -> float:
        """Return the configured leverage for an asset class."""
        risk = self._config.risk
        normalized = _asset_symbol(asset)
        if normalized in MAJOR_CRYPTO:
            return risk.crypto_leverage
        if normalized in OTHER_CRYPTO:
            return risk.other_crypto_leverage
        return risk.default_leverage

    def _effective_leverage_for_margin(self, asset: str | None = None) -> float:
        """Return the asset-aware leverage used for margin calculations."""
        return self.leverage_for(asset) if asset else self._config.risk.default_leverage
