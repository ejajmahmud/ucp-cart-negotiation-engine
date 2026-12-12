"""Core UCP multi-merchant cart normalizer, hold TTL verifier, and landed-cost optimizer."""
from dataclasses import dataclass
from enum import Enum
from itertools import product
from typing import Dict, List, Optional, Sequence, Tuple


class FulfillmentPreference(str, Enum):
    """Optimization objective for multi-merchant UCP cart selection."""

    LOWEST_COST = "lowest_cost"
    FASTEST_SLA = "fastest_sla"
    SINGLE_MERCHANT = "single_merchant"


class CartNegotiationError(ValueError):
    """Raised when requested items cannot be fulfilled by valid UCP merchant offers."""


@dataclass(frozen=True)
class RequestedItem:
    """Line item requested by the user/agent."""

    sku: str
    quantity: int
    max_unit_price_cents: Optional[int] = None


@dataclass(frozen=True)
class MerchantOffer:
    """Normalized UCP SKU offer from a single merchant with inventory hold TTL."""

    merchant_id: str
    sku: str
    unit_price_cents: int
    tax_rate_bps: int
    shipping_cents: int
    free_shipping_threshold_cents: Optional[int]
    available_qty: int
    hold_expires_at: float
    eta_hours: int
    currency: str = "USD"


@dataclass(frozen=True)
class CartLine:
    """Fulfilled SKU line allocated to a specific merchant."""

    sku: str
    quantity: int
    unit_price_cents: int
    subtotal_cents: int
    tax_cents: int
    eta_hours: int
    hold_expires_at: float


@dataclass(frozen=True)
class MerchantCartAllocation:
    """Aggregated sub-cart for one merchant including threshold-aware shipping."""

    merchant_id: str
    lines: Tuple[CartLine, ...]
    subtotal_cents: int
    tax_cents: int
    shipping_cents: int
    landed_cents: int
    max_eta_hours: int
    earliest_hold_expiry: float


@dataclass(frozen=True)
class NegotiatedPlan:
    """Selected optimal UCP fulfillment plan across one or more merchants."""

    preference: FulfillmentPreference
    currency: str
    allocations: Tuple[MerchantCartAllocation, ...]
    total_landed_cents: int
    max_eta_hours: int
    earliest_hold_expiry: float
    is_split_cart: bool


def _compute_bps_tax(amount_cents: int, tax_rate_bps: int) -> int:
    return (amount_cents * tax_rate_bps + 5000) // 10000


class UcpCartNegotiator:
    """Optimizes multi-merchant UCP carts over landed cost, shipping thresholds, SLA, and hold TTLs."""

    def __init__(self, currency: str = "USD", min_hold_margin_s: float = 0.0) -> None:
        self.currency = currency.upper()
        self.min_hold_margin_s = float(min_hold_margin_s)

    def _filter_offers_for_item(
        self,
        item: RequestedItem,
        offers: Sequence[MerchantOffer],
        now: float,
    ) -> List[MerchantOffer]:
        if item.quantity < 1:
            raise CartNegotiationError(f"Quantity for SKU '{item.sku}' must be >= 1.")
        valid: List[MerchantOffer] = []
        for offer in offers:
            if offer.sku != item.sku:
                continue
            if offer.currency.upper() != self.currency:
                continue
            if offer.hold_expires_at <= now + self.min_hold_margin_s:
                continue
            if offer.available_qty < item.quantity:
                continue
            if offer.unit_price_cents < 0 or offer.tax_rate_bps < 0 or offer.shipping_cents < 0:
                continue
            if item.max_unit_price_cents is not None and offer.unit_price_cents > item.max_unit_price_cents:
                continue
            valid.append(offer)
        return valid

    def _score_assignment(
        self,
        items: Sequence[RequestedItem],
        chosen: Tuple[MerchantOffer, ...],
        preference: FulfillmentPreference,
    ) -> NegotiatedPlan:
        by_merchant: Dict[str, List[Tuple[RequestedItem, MerchantOffer]]] = {}
        for item, offer in zip(items, chosen):
            by_merchant.setdefault(offer.merchant_id, []).append((item, offer))

        allocations: List[MerchantCartAllocation] = []
        for merchant_id in sorted(by_merchant):
            pairs = by_merchant[merchant_id]
            lines: List[CartLine] = []
            subtotal = 0
            tax = 0
            max_eta = 0
            min_hold = float("inf")
            base_shipping = max(o.shipping_cents for _, o in pairs)
            thresholds = [o.free_shipping_threshold_cents for _, o in pairs if o.free_shipping_threshold_cents is not None]
            free_threshold = min(thresholds) if thresholds else None

            for item, offer in pairs:
                line_sub = item.quantity * offer.unit_price_cents
                line_tax = _compute_bps_tax(line_sub, offer.tax_rate_bps)
                subtotal += line_sub
                tax += line_tax
                max_eta = max(max_eta, offer.eta_hours)
                min_hold = min(min_hold, offer.hold_expires_at)
                lines.append(
                    CartLine(
                        sku=item.sku,
                        quantity=item.quantity,
                        unit_price_cents=offer.unit_price_cents,
                        subtotal_cents=line_sub,
                        tax_cents=line_tax,
                        eta_hours=offer.eta_hours,
                        hold_expires_at=offer.hold_expires_at,
                    )
                )

            shipping = 0 if (free_threshold is not None and subtotal >= free_threshold) else base_shipping
            landed = subtotal + tax + shipping
            allocations.append(
                MerchantCartAllocation(
                    merchant_id=merchant_id,
                    lines=tuple(lines),
                    subtotal_cents=subtotal,
                    tax_cents=tax,
                    shipping_cents=shipping,
                    landed_cents=landed,
                    max_eta_hours=max_eta,
                    earliest_hold_expiry=min_hold,
                )
            )

        total_landed = sum(a.landed_cents for a in allocations)
        overall_eta = max(a.max_eta_hours for a in allocations)
        overall_hold = min(a.earliest_hold_expiry for a in allocations)
        return NegotiatedPlan(
            preference=preference,
            currency=self.currency,
            allocations=tuple(allocations),
            total_landed_cents=total_landed,
            max_eta_hours=overall_eta,
            earliest_hold_expiry=overall_hold,
            is_split_cart=len(allocations) > 1,
        )

    def negotiate(
        self,
        items: Sequence[RequestedItem],
        offers: Sequence[MerchantOffer],
        preference: FulfillmentPreference = FulfillmentPreference.LOWEST_COST,
        now: float = 0.0,
    ) -> NegotiatedPlan:
        """Select the optimal valid single- or multi-merchant fulfillment plan."""
        if not items:
            raise CartNegotiationError("At least one RequestedItem is required.")

        candidates_per_item: List[List[MerchantOffer]] = []
        for item in items:
            valid = self._filter_offers_for_item(item, offers, now)
            if not valid:
                raise CartNegotiationError(f"No valid un-expired offer with sufficient stock for SKU '{item.sku}'.")
            candidates_per_item.append(valid)

        plans: List[NegotiatedPlan] = []
        if preference == FulfillmentPreference.SINGLE_MERCHANT:
            common_merchants = set.intersection(*({o.merchant_id for o in cands} for cands in candidates_per_item))
            if not common_merchants:
                raise CartNegotiationError("No single merchant can fulfill all requested SKUs.")
            for m_id in sorted(common_merchants):
                chosen = tuple(
                    min(
                        (o for o in cands if o.merchant_id == m_id),
                        key=lambda o: (o.unit_price_cents, o.eta_hours),
                    )
                    for cands in candidates_per_item
                )
                plans.append(self._score_assignment(items, chosen, preference))
        else:
            # Deduplicate identical merchant offers per item keeping lowest cost/ETA representative.
            for combo in product(*candidates_per_item):
                plans.append(self._score_assignment(items, combo, preference))

        if preference == FulfillmentPreference.FASTEST_SLA:
            return min(plans, key=lambda p: (p.max_eta_hours, p.total_landed_cents, len(p.allocations)))
        return min(plans, key=lambda p: (p.total_landed_cents, p.max_eta_hours, len(p.allocations)))
