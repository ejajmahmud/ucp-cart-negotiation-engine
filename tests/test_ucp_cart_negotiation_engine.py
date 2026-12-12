"""Unit tests for ucp_cart_negotiation_engine."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from ucp_cart_negotiation_engine import (
    CartNegotiationError,
    FulfillmentPreference,
    MerchantOffer,
    RequestedItem,
    UcpCartNegotiator,
)
from ucp_cart_negotiation_engine.cli import main


class TestUcpCartNegotiationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.negotiator = UcpCartNegotiator(currency="USD")
        self.items = [
            RequestedItem(sku="A", quantity=2),
            RequestedItem(sku="B", quantity=1),
        ]

    def test_consolidation_hits_free_shipping_threshold(self) -> None:
        offers = [
            MerchantOffer("m1", "A", 2500, 0, 1000, 10000, 5, 500.0, 48),
            MerchantOffer("m1", "B", 5000, 0, 1000, 10000, 5, 500.0, 48),
            # m2 has cheaper A unit price, but splitting loses m1 free shipping!
            MerchantOffer("m2", "A", 2300, 0, 1200, None, 5, 500.0, 48),
        ]
        plan = self.negotiator.negotiate(self.items, offers, FulfillmentPreference.LOWEST_COST, now=100.0)
        self.assertFalse(plan.is_split_cart)
        self.assertEqual(plan.allocations[0].merchant_id, "m1")
        self.assertEqual(plan.allocations[0].shipping_cents, 0)
        self.assertEqual(plan.total_landed_cents, 10000)

    def test_split_cart_wins_when_cheaper(self) -> None:
        offers = [
            MerchantOffer("m1", "A", 5000, 0, 0, None, 5, 500.0, 48),
            MerchantOffer("m1", "B", 9000, 0, 0, None, 5, 500.0, 48),
            MerchantOffer("m2", "B", 4000, 0, 500, None, 5, 500.0, 48),
        ]
        plan = self.negotiator.negotiate(self.items, offers, FulfillmentPreference.LOWEST_COST, now=100.0)
        self.assertTrue(plan.is_split_cart)
        self.assertEqual(plan.total_landed_cents, 14500)

    def test_fastest_sla_and_single_merchant_modes(self) -> None:
        offers = [
            MerchantOffer("slow", "A", 1000, 0, 0, None, 5, 500.0, 72),
            MerchantOffer("slow", "B", 1000, 0, 0, None, 5, 500.0, 72),
            MerchantOffer("fast", "A", 1500, 0, 0, None, 5, 500.0, 12),
            MerchantOffer("fast", "B", 1500, 0, 0, None, 5, 500.0, 12),
        ]
        fast_plan = self.negotiator.negotiate(self.items, offers, FulfillmentPreference.FASTEST_SLA, now=10.0)
        self.assertEqual(fast_plan.max_eta_hours, 12)
        self.assertEqual(fast_plan.allocations[0].merchant_id, "fast")

        single_plan = self.negotiator.negotiate(self.items, offers, FulfillmentPreference.SINGLE_MERCHANT, now=10.0)
        self.assertEqual(single_plan.allocations[0].merchant_id, "slow")

    def test_expired_hold_and_insufficient_stock_excluded(self) -> None:
        offers = [
            MerchantOffer("m_exp", "A", 100, 0, 0, None, 10, 50.0, 12),
            MerchantOffer("m_low", "A", 100, 0, 0, None, 1, 500.0, 12),
            MerchantOffer("m_ok", "A", 2000, 500, 0, None, 4, 500.0, 24),
        ]
        plan = self.negotiator.negotiate([RequestedItem("A", 2)], offers, now=100.0)
        self.assertEqual(plan.allocations[0].merchant_id, "m_ok")
        self.assertEqual(plan.allocations[0].tax_cents, 200)

    def test_unfulfillable_cart_raises_error(self) -> None:
        with self.assertRaises(CartNegotiationError):
            self.negotiator.negotiate(
                [RequestedItem("MISSING", 1)],
                [MerchantOffer("m1", "A", 1000, 0, 0, None, 5, 500.0, 24)],
                now=10.0,
            )

    def test_single_merchant_impossible_raises_error(self) -> None:
        offers = [
            MerchantOffer("m1", "A", 1000, 0, 0, None, 5, 500.0, 24),
            MerchantOffer("m2", "B", 1000, 0, 0, None, 5, 500.0, 24),
        ]
        with self.assertRaises(CartNegotiationError):
            self.negotiator.negotiate(self.items, offers, FulfillmentPreference.SINGLE_MERCHANT, now=10.0)

    def test_cli_demo_and_expired_now_exit(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["--demo", "--preference", "fastest_sla"])
        self.assertEqual(rc, 0)
        data = json.loads(out.getvalue())
        self.assertEqual(data["max_eta_hours"], 18)

        err = io.StringIO()
        with redirect_stderr(err):
            rc_err = main(["--now", "9999"])
        self.assertEqual(rc_err, 1)
