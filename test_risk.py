import unittest
from risk import RiskEngine, Order, Position


class RiskTests(unittest.TestCase):
    def setUp(self):
        self.engine = RiskEngine()
        self.pending = Order("BTC", 100, 1, 95)

    def test_pending_occupies_slot(self):
        orders = [Order(s, 100, 1, 95) for s in ("BTC", "NVDA", "XAU")]
        self.assertFalse(self.engine.can_open_position("EURUSD", [], orders)[0])

    def test_terminal_releases_slot(self):
        done = Order("BTC", 100, 1, 95, terminal=True)
        self.assertTrue(self.engine.can_open_position("BTC", [], [done])[0])

    def test_duplicate(self):
        self.assertFalse(self.engine.can_open_position("BTC", [], [self.pending])[0])

    def test_correlation_across_pending_and_filled(self):
        held = Position("ETH", 100, 1, 50, 95)
        self.assertFalse(self.engine.can_open_position("SOL", [held], [self.pending])[0])

    def test_halt(self):
        self.assertFalse(RiskEngine(halt_reason="pause").can_open_position("BTC", [], [])[0])

    def test_cost_reduces_size(self):
        size = self.engine.size_position
        self.assertEqual(size(1000, 100, 90, []), 1)
        self.assertTrue(0 < size(1000, 100, 90, [], round_trip_cost_bps=20) < 1)

    def test_bad_price(self):
        self.assertEqual(self.engine.size_position(1000, float("nan"), 90, []), 0)

    def test_malformed_sizing_inputs_fail_closed(self):
        size = self.engine.size_position
        for value in ("bad", None, True, False, float("nan"), float("inf")):
            self.assertEqual(size(value, 100, 90, []), 0)
            self.assertEqual(size(1000, value, 90, []), 0)
            self.assertEqual(size(1000, 100, value, []), 0)
            self.assertEqual(size(1000, 100, 90, [], round_trip_cost_bps=value), 0)
        self.assertEqual(size(1000, 100, 90, [], round_trip_cost_bps=-1), 0)
        self.assertEqual(size(1000, 100, 90, []), 1)

    def test_pending_exhausts_budget(self):
        order = Order("BTC", 100, 4, 90)
        self.assertFalse(self.engine.check_total_risk(1000, [], [order])[0])
        self.assertEqual(self.engine.size_position(1000, 100, 95, [], [order]), 0)

    def test_duplicate_asset_is_case_insensitive(self):
        held = Position("btc", 100, 1, 50, 95)
        self.assertFalse(self.engine.can_open_position("BTC", [held], [])[0])
        pending = Order("btc", 100, 1, 95)
        self.assertFalse(self.engine.can_open_position("BTC", [], [pending])[0])

    def test_malformed_pending_rows_fail_closed(self):
        malformed = (
            Order("BTC", "bad", 1, 95),
            Order("BTC", 100, "bad", 95),
            Order("BTC", 100, 1, "bad"),
            Order("BTC", None, 1, 95),
            Order("BTC", 100, None, 95),
            Order("BTC", float("nan"), 1, 95),
            Order("BTC", 100, float("inf"), 95),
            Order("BTC", True, 1, 95),
            Order("BTC", 100, -1, 95),
        )
        for order in malformed:
            self.assertEqual(
                self.engine.size_position(1000, 100, 95, [], [order]), 0
            )
            self.assertEqual(
                self.engine.size_position(
                    1000, 100, 95, [], [order], asset="BTC"
                ),
                0,
            )
            self.assertFalse(
                self.engine.check_total_risk(1000, [], [order])[0]
            )

    def test_asset_cap_subtracts_pending_allocation(self):
        pending = Order("BTC", 100, 1.5, 95)
        self.assertEqual(
            self.engine.size_position(1000, 100, 95, [], [pending], asset="BTC"),
            0.5,
        )

    def test_numeric_string_pending_fields_are_accepted(self):
        numeric = Order("BTC", 100, 1, 95)
        text = Order("BTC", "100", "1", "95")
        self.assertEqual(
            self.engine.size_position(1000, 100, 95, [], [numeric]),
            self.engine.size_position(1000, 100, 95, [], [text]),
        )
        self.assertEqual(
            self.engine.check_total_risk(1000, [], [numeric]),
            self.engine.check_total_risk(1000, [], [text]),
        )
        self.assertEqual(
            self.engine.size_position(1000, 100, 95, [], [numeric], asset="BTC"),
            self.engine.size_position(1000, 100, 95, [], [text], asset="BTC"),
        )

    def test_malformed_equity_and_positions_fail_closed(self):
        for equity in (float("nan"), float("inf"), float("-inf"), "bad", True, -1):
            ok, reason = self.engine.check_total_risk(equity, [], [])
            self.assertFalse(ok)
            self.assertTrue(reason)
        malformed = (
            Position("BTC", float("nan"), 1, 0, 90),
            Position("BTC", float("inf"), 1, 0, 90),
            Position("BTC", 100, float("nan"), 0, 90),
            Position("BTC", 100, -1, 0, 90),
            Position("BTC", 100, 1, float("nan"), 90),
            Position("BTC", 100, 1, -1, 90),
            Position("BTC", 100, 1, 0, float("nan")),
            Position("BTC", 100, 1, 0, 0),
            Position("BTC", -100, 1, 0, 90),
        )
        for position in malformed:
            ok, reason = self.engine.check_total_risk(1000, [position], [])
            self.assertFalse(ok)
            self.assertTrue(reason)

    def test_valid_numeric_string_positions_pass_total_risk(self):
        numeric = Position("BTC", 100, 1, 50, 95)
        text = Position("BTC", "100", "1", "50", "95")
        self.assertEqual(
            self.engine.check_total_risk(10000, [numeric], []),
            self.engine.check_total_risk(10000, [text], []),
        )

    def test_malformed_asset_symbols_fail_closed(self):
        for bad in (None, 5, [], "", "   "):
            ok, reason = self.engine.can_open_position(bad, [], [])
            self.assertFalse(ok)
            self.assertTrue(reason)
            self.assertFalse(
                self.engine.can_open_position(
                    "BTC", [Position(bad, 100, 1, 50, 95)], []
                )[0]
            )
            self.assertFalse(
                self.engine.can_open_position(
                    "BTC", [], [Order(bad, 100, 1, 95)]
                )[0]
            )
            self.assertEqual(
                self.engine.size_position(
                    1000, 100, 90, [Position(bad, 100, 1, 50, 95)]
                ),
                0,
            )
            self.assertEqual(
                self.engine.size_position(1000, 100, 90, [], [Order(bad, 100, 1, 95)]),
                0,
            )
            self.assertFalse(
                self.engine.check_total_risk(
                    1000, [Position(bad, 100, 1, 50, 95)], []
                )[0]
            )
            self.assertFalse(
                self.engine.check_total_risk(1000, [], [Order(bad, 100, 1, 95)])[0]
            )
        for bad in (5, [], "", "   "):
            self.assertEqual(
                self.engine.size_position(1000, 100, 90, [], asset=bad), 0
            )
        self.assertEqual(self.engine.leverage_for(None), 1)
        self.assertGreater(self.engine.size_position(1000, 100, 90, []), 0)


class ZeroRemainingPendingTests(unittest.TestCase):
    def test_zero_remaining_pending_order_does_not_block_sizing(self):
        engine = RiskEngine()
        empty = engine.size_position(1000, 100, 95, [])
        zero = Order("BTC", 100, 0, 95)
        self.assertGreater(empty, 0)
        self.assertEqual(engine.size_position(1000, 100, 95, [], [zero]), empty)
        self.assertEqual(
            engine.size_position(1000, 100, 95, [], [zero], asset="BTC"), empty
        )

    def test_zero_remaining_order_still_validates_its_price(self):
        engine = RiskEngine()
        for bad in (Order("BTC", 0, 0, 95), Order("BTC", "bad", 0, 95)):
            self.assertEqual(engine.size_position(1000, 100, 95, [], [bad]), 0)
