"""UCP Cart Negotiation Engine: multi-merchant UCP offer normalization and landed-cost optimizer."""
from .core import (
    CartLine,
    CartNegotiationError,
    FulfillmentPreference,
    MerchantCartAllocation,
    MerchantOffer,
    NegotiatedPlan,
    RequestedItem,
    UcpCartNegotiator,
)

__version__ = "0.1.0"
__all__ = [
    "CartLine",
    "CartNegotiationError",
    "FulfillmentPreference",
    "MerchantCartAllocation",
    "MerchantOffer",
    "NegotiatedPlan",
    "RequestedItem",
    "UcpCartNegotiator",
]
