"""Official Python client for the HiCellTek IMEI & TAC Intelligence API.

Author: TAKWA SEBAI (HiCellTek)
"""

from .client import (
    DEFAULT_BASE_URL,
    MAX_BATCH_SIZE,
    HiCellTekApiError,
    HiCellTekTacClient,
    classify_tac_prefix,
    compute_luhn_check_digit,
    extract_tac,
    is_valid_imei_luhn,
)
from .types import (
    BrandInfo,
    NotFoundReason,
    RbiClassification,
    ReadinessStatus,
    RegionalVariant,
    SupportedLanguage,
    TacLookupHit,
    TacLookupMiss,
)

__all__ = [
    "BrandInfo",
    "DEFAULT_BASE_URL",
    "HiCellTekApiError",
    "HiCellTekTacClient",
    "MAX_BATCH_SIZE",
    "NotFoundReason",
    "RbiClassification",
    "ReadinessStatus",
    "RegionalVariant",
    "SupportedLanguage",
    "TacLookupHit",
    "TacLookupMiss",
    "classify_tac_prefix",
    "compute_luhn_check_digit",
    "extract_tac",
    "is_valid_imei_luhn",
]
__version__ = "1.0.0"
