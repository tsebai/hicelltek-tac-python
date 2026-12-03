"""Typed response structures aligned with HiCellTek OpenAPI 3.1 (v1.6.3)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, TypedDict

SupportedLanguage = Literal["en", "fr", "es", "ar"]
RbiClassification = Literal["commercial_candidate", "test_me_rbi"]
NotFoundReason = Literal["not_in_database", "test_me_rbi", "unallocated_rbi"]
ReadinessStatus = Literal["ready", "partial", "not_ready", "insufficient_data"]


class BrandInfo(TypedDict, total=False):
    name: str
    slug: str
    logo: str


class RegionalVariant(TypedDict, total=False):
    region_code: str
    model_variant: str
    notes: str


class TacLookupHit(TypedDict, total=False):
    found: Literal[True]
    tac: str
    brand: BrandInfo
    model: str
    marketing_name: Optional[str]
    model_info: Optional[str]
    device_type: Optional[str]
    iot_rat_support: List[str]
    regional_variant: RegionalVariant
    year: Optional[int]
    chipset: Optional[str]
    image_url: str
    specifications: Dict[str, Any]
    specifications_locked: List[str]
    meta: Dict[str, Any]


class TacLookupMiss(TypedDict):
    found: Literal[False]
    tac: str
    valid_tac: bool
    reason: NotFoundReason
    message: str
