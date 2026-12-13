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

    def test_pending_exhausts_budget(self):
        order = Order("BTC", 100, 4, 90)
        self.assertFalse(self.engine.check_total_risk(1000, [], [order])[0])
        self.assertEqual(self.engine.size_position(1000, 100, 95, [], [order]), 0)
