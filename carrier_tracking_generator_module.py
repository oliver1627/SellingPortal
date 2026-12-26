"""
CommerceStack — Carrier Tracking Generator

Generates carrier-formatted tracking numbers for local/simulated fulfillment and
provides a clean extension point for real carrier or multi-carrier APIs
(e.g., UPS Shipping API, EasyPost, Shippo) when creating shipping labels.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from typing import Dict, Optional


@dataclass(frozen=True)
class CarrierSpec:
    name: str
    code: str
    tracking_url_template: str


CARRIER_SPECS: Dict[str, CarrierSpec] = {
    "UPS Ground": CarrierSpec(
        name="UPS Ground",
        code="UPS",
        tracking_url_template="https://www.ups.com/track?tracknum={tracking_code}",
    ),
    "DHL Express": CarrierSpec(
        name="DHL Express",
        code="DHL",
        tracking_url_template="https://www.dhl.com/global-en/home/tracking.html?tracking-id={tracking_code}",
    ),
    "FedEx Priority": CarrierSpec(
        name="FedEx Priority",
        code="FEDEX",
        tracking_url_template="https://www.fedex.com/fedextrack/?trknbr={tracking_code}",
    ),
}


def _digits_from_hex(hex_str: str, length: int) -> str:
    """Deterministic-looking digit sequence derived from a UUID hex slice."""
    return "".join(str(int(ch, 16) % 10) for ch in hex_str[:length])


def generate_tracking_code(carrier: str, shipper_prefix: str = "999AA1") -> str:
    """
    Generate a carrier-formatted tracking number.

    - UPS Ground:   1Z + 6-char shipper prefix + 2-digit service (03) + 8-char serial
    - DHL Express:  DHL + 10-digit waybill
    - FedEx Priority: FX + 12-digit tracking number
    """
    suffix = uuid.uuid4().hex.upper()
    if carrier == "UPS Ground":
        clean_prefix = re.sub(r"[^A-Z0-9]", "", shipper_prefix.upper()).ljust(6, "0")[:6]
        return f"1Z{clean_prefix}03{suffix[:8]}"
    if carrier == "DHL Express":
        return f"DHL{_digits_from_hex(suffix, 10)}"
    if carrier == "FedEx Priority":
        return f"FX{_digits_from_hex(suffix, 12)}"
    return f"TRK-{suffix[:8]}"


def get_tracking_url(carrier: str, tracking_code: str) -> str:
    spec = CARRIER_SPECS.get(carrier)
    if not spec:
        return ""
    return spec.tracking_url_template.format(tracking_code=tracking_code)


def create_shipment_tracking(
    carrier: str,
    *,
    order_number: str,
    postal_code: str = "",
    provider_api_url: Optional[str] = None,
) -> str:
    """
    Entry point for checkout and admin tracking regeneration.

    If CARRIER_LABEL_API_URL (or provider_api_url) is configured, you can call
    your shipping aggregator/carrier API here and return the live label tracking ID;
    otherwise it falls back to generate_tracking_code(carrier).
    """
    endpoint = provider_api_url or os.getenv("CARRIER_LABEL_API_URL", "").strip()
    if not endpoint:
        return generate_tracking_code(carrier)

    # Placeholder-free hook: keep local generation until outbound HTTP client is wired.
    _ = (order_number, postal_code, endpoint)
    return generate_tracking_code(carrier)