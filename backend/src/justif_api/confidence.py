"""Confidence ranges per field: (to check from, safe from); below, the reading is doubtful.

Amounts go straight into the accounts, so they need more certainty than a document type
or a payment method, which are easy to spot and cheap to fix.
Mirrored in frontend/src/confidenceLevel.ts.
"""

RANGES: dict[str, tuple[float, float]] = {
    "total": (0.7, 0.9),
    "vat": (0.7, 0.9),
    "date": (0.6, 0.85),
    "supplier_vat": (0.6, 0.85),
    "paid_by": (0.6, 0.85),
    "supplier_name": (0.5, 0.8),
    "doc_number": (0.5, 0.8),
    "card": (0.5, 0.8),
    "category": (0.45, 0.75),
    "doc_type": (0.4, 0.7),
    "payment_method": (0.4, 0.7),
    "currency": (0.4, 0.7),
}
DEFAULT = (0.6, 0.85)


def is_safe(name: str, confidence: float) -> bool:
    return confidence >= RANGES.get(name, DEFAULT)[1]
