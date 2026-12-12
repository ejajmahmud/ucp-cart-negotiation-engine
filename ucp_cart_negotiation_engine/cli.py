"""CLI entrypoint for ucp-cart-negotiation-engine."""
import argparse
import json
import sys
from typing import List, Optional

from .core import (
    CartNegotiationError,
    FulfillmentPreference,
    MerchantOffer,
    RequestedItem,
    UcpCartNegotiator,
)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ucp-cart-negotiation-engine",
        description="Optimize multi-merchant UCP carts by landed cost, SLA, and hold TTL.",
    )
    parser.add_argument(
        "--preference",
        choices=[p.value for p in FulfillmentPreference],
        default=FulfillmentPreference.LOWEST_COST.value,
        help="Cart optimization preference",
    )
    parser.add_argument("--now", type=float, default=100.0, help="Current epoch timestamp for hold TTL check")
    parser.add_argument("--demo", action="store_true", help="Run UCP multi-merchant negotiation demo")
    args = parser.parse_args(argv)

    try:
        negotiator = UcpCartNegotiator(currency="USD")
        items = [
            RequestedItem(sku="USB-HUB", quantity=2),
            RequestedItem(sku="NVME-1TB", quantity=1),
        ]
        offers = [
            MerchantOffer("m_alpha", "USB-HUB", 2500, 800, 999, 5000, 5, hold_expires_at=500.0, eta_hours=48),
            MerchantOffer("m_alpha", "NVME-1TB", 7000, 800, 999, 5000, 3, hold_expires_at=500.0, eta_hours=48),
            MerchantOffer("m_beta", "USB-HUB", 2300, 800, 1200, 10000, 5, hold_expires_at=500.0, eta_hours=18),
            MerchantOffer("m_beta", "NVME-1TB", 7400, 800, 1200, 10000, 4, hold_expires_at=500.0, eta_hours=18),
        ]
        plan = negotiator.negotiate(items, offers, preference=FulfillmentPreference(args.preference), now=args.now)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "preference": plan.preference.value,
                    "total_landed_cents": plan.total_landed_cents,
                    "max_eta_hours": plan.max_eta_hours,
                    "is_split_cart": plan.is_split_cart,
                    "merchants": [
                        {
                            "merchant_id": a.merchant_id,
                            "subtotal_cents": a.subtotal_cents,
                            "tax_cents": a.tax_cents,
                            "shipping_cents": a.shipping_cents,
                            "landed_cents": a.landed_cents,
                        }
                        for a in plan.allocations
                    ],
                },
                indent=2,
            )
        )
        return 0
    except (CartNegotiationError, ValueError) as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
