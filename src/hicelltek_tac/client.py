"""Zero-dependency HTTP client and offline 3GPP TS 23.003 / GSMA TS.06 validators.

Author: TAKWA SEBAI (HiCellTek)
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

from .types import RbiClassification, SupportedLanguage, TacLookupHit, TacLookupMiss

DEFAULT_BASE_URL = "https://imei.hicelltek.com/api"
MAX_BATCH_SIZE = 100
SUPPORTED_LANGUAGES = ("en", "fr", "es", "ar")

# 3GPP TS 23.003 / GSMA TS.06 Reporting Body Identifiers reserved for Test Mobile Equipment
_TEST_ME_RBI_PREFIXES = frozenset({"00", "02", "03", "04", "05", "06", "07", "08", "09"})
_SEPARATORS_RE = re.compile(r"[\s\-]+")
_COUNTRY_RE = re.compile(r"^[A-Za-z]{2}$")

TacLookupResult = Union[TacLookupHit, TacLookupMiss, Dict[str, Any]]


class HiCellTekApiError(Exception):
    """Raised on HTTP 401, 403, 422, 429, or 5xx responses from the HiCellTek API."""

    def __init__(
        self,
        status_code: int,
        message: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        retry_after_seconds: Optional[int] = None,
    ) -> None:
        super().__init__(f"HTTP {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.payload: Dict[str, Any] = dict(payload) if payload is not None else {}
        self.retry_after_seconds = retry_after_seconds


def _normalize_digits(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("Identifier must be provided as a string.")
    return _SEPARATORS_RE.sub("", value.strip())


def compute_luhn_check_digit(first_14_digits: str) -> str:
    """Compute the 15th IMEI check digit per 3GPP TS 23.003 Annex B (Luhn mod-10)."""
    cleaned = _normalize_digits(first_14_digits)
    if len(cleaned) != 14 or not cleaned.isascii() or not cleaned.isdigit():
        raise ValueError("Expected exactly 14 ASCII digits to compute the IMEI check digit.")

    checksum = 0
    for index, char in enumerate(cleaned):
        digit = ord(char) - 48
        if index % 2 == 1:
            doubled = digit * 2
            checksum += doubled - 9 if doubled > 9 else doubled
        else:
            checksum += digit
    return str((10 - (checksum % 10)) % 10)


def is_valid_imei_luhn(imei: str) -> bool:
    """Return True if *imei* is a 15-digit ASCII string with a valid Luhn check digit."""
    if not isinstance(imei, str):
        return False
    cleaned = _SEPARATORS_RE.sub("", imei.strip())
    if len(cleaned) != 15 or not cleaned.isascii() or not cleaned.isdigit():
        return False
    return compute_luhn_check_digit(cleaned[:14]) == cleaned[14]


def extract_tac(tac_or_imei: str, *, strict_luhn: bool = False) -> str:
    """Validate an 8-digit TAC or 15-digit IMEI and return its 8-digit TAC prefix."""
    cleaned = _normalize_digits(tac_or_imei)
    if len(cleaned) == 8 and cleaned.isascii() and cleaned.isdigit():
        return cleaned
    if len(cleaned) == 15 and cleaned.isascii() and cleaned.isdigit():
        if strict_luhn and not is_valid_imei_luhn(cleaned):
            raise ValueError("15-digit IMEI failed 3GPP TS 23.003 Luhn check digit validation.")
        return cleaned[:8]
    raise ValueError("Expected an 8-digit TAC or a 15-digit IMEI.")


def classify_tac_prefix(tac_or_imei: str) -> RbiClassification:
    """Offline check for 3GPP/GSMA Test ME RBI prefixes ('00' and '02'..'09')."""
    tac = extract_tac(tac_or_imei)
    if tac[:2] in _TEST_ME_RBI_PREFIXES:
        return "test_me_rbi"
    return "commercial_candidate"


def _parse_retry_after(headers: Any) -> Optional[int]:
    if headers is None:
        return None
    raw = headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = int(str(raw).strip())
        return val if val >= 0 else None
    except ValueError:
        return None


class HiCellTekTacClient:
    """Production REST client for https://imei.hicelltek.com/api (OpenAPI 3.1 v1.6.3).

    Supports context-manager usage and defaults to privacy-preserving 8-digit TAC
    truncation when given full 15-digit IMEIs on lookup endpoints.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = 10.0,
    ) -> None:
        resolved_key = (api_key if api_key is not None else os.environ.get("HICELLTEK_API_KEY", "")).strip()
        if not resolved_key:
            raise ValueError(
                "Missing API key. Pass api_key='hct_...' or export the HICELLTEK_API_KEY environment variable."
            )
        if not base_url.startswith("https://"):
            raise ValueError("base_url must use HTTPS.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be strictly positive.")

        self._api_key = resolved_key
        self._base_url = base_url.rstrip("/")
        self._timeout = float(timeout_seconds)

    def __enter__(self) -> HiCellTekTacClient:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def _prepare_identifier(self, value: str, *, send_tac_only: bool, strict_luhn: bool) -> str:
        cleaned = _normalize_digits(value)
        if len(cleaned) == 8 and cleaned.isascii() and cleaned.isdigit():
            return cleaned
        if len(cleaned) == 15 and cleaned.isascii() and cleaned.isdigit():
            if strict_luhn and not is_valid_imei_luhn(cleaned):
                raise ValueError("15-digit IMEI failed 3GPP TS 23.003 Luhn check digit validation.")
            return cleaned[:8] if send_tac_only else cleaned
        raise ValueError("Identifier must be an 8-digit TAC or a 15-digit IMEI.")

    def _validate_country(self, country: str) -> str:
        if not isinstance(country, str):
            raise TypeError("country must be a 2-letter ISO 3166-1 alpha-2 string.")
        normalized = country.strip().upper()
        if not _COUNTRY_RE.match(normalized):
            raise ValueError("country must be a 2-letter ISO 3166-1 alpha-2 code (for example 'FR' or 'US').")
        return normalized

    def _validate_lang(self, lang: str) -> SupportedLanguage:
        if lang not in SUPPORTED_LANGUAGES:
            raise ValueError(f"lang must be one of {SUPPORTED_LANGUAGES}.")
        return lang  # type: ignore[return-value]

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[Mapping[str, Any]] = None,
        return_404_json: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "hicelltek-tac-python/1.0.0",
            "X-Api-Key": self._api_key,
        }
        encoded_body: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            encoded_body = json.dumps(body, separators=(",", ":")).encode("utf-8")

        request = urllib.request.Request(url=url, data=encoded_body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                raw_bytes = response.read()
                return json.loads(raw_bytes.decode("utf-8")) if raw_bytes else {}
        except urllib.error.HTTPError as exc:
            error_text = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
            parsed_error: Dict[str, Any] = {}
            if error_text:
                try:
                    candidate = json.loads(error_text)
                    parsed_error = candidate if isinstance(candidate, dict) else {"detail": candidate}
                except json.JSONDecodeError:
                    parsed_error = {"raw": error_text}

            if exc.code == 404 and return_404_json and parsed_error.get("found") is False:
                return parsed_error

            message = str(parsed_error.get("message") or parsed_error.get("error") or exc.reason)
            raise HiCellTekApiError(
                exc.code,
                message,
                parsed_error,
                retry_after_seconds=_parse_retry_after(exc.headers),
            ) from exc

    def lookup(
        self,
        query: str,
        *,
        lang: SupportedLanguage = "en",
        send_tac_only: bool = True,
        strict_luhn: bool = False,
    ) -> TacLookupResult:
        """Resolve a single 8-digit TAC or 15-digit IMEI via POST /v1/tac/lookup."""
        checked_lang = self._validate_lang(lang)
        outbound = self._prepare_identifier(query, send_tac_only=send_tac_only, strict_luhn=strict_luhn)
        return self._request(
            "POST",
            "/v1/tac/lookup",
            body={"query": outbound, "lang": checked_lang},
            return_404_json=True,
        )

    def batch_lookup(
        self,
        queries: Sequence[str],
        *,
        lang: SupportedLanguage = "en",
        send_tac_only: bool = True,
        strict_luhn: bool = False,
    ) -> List[TacLookupResult]:
        """Resolve 1 to 100 TACs or IMEIs in a single request via POST /v1/tac/batch (Pro/Business)."""
        if isinstance(queries, (str, bytes)) or not queries or len(queries) > MAX_BATCH_SIZE:
            raise ValueError(f"queries must be a sequence of 1 to {MAX_BATCH_SIZE} identifiers.")
        checked_lang = self._validate_lang(lang)
        outbound_items = [
            self._prepare_identifier(item, send_tac_only=send_tac_only, strict_luhn=strict_luhn)
            for item in queries
        ]
        response = self._request("POST", "/v1/tac/batch", body={"queries": outbound_items, "lang": checked_lang})
        results = response.get("results", [])
        return list(results) if isinstance(results, list) else []

    def check_readiness(
        self,
        tac_or_imei: str,
        country: str,
        *,
        send_tac_only: bool = True,
        strict_luhn: bool = False,
    ) -> Dict[str, Any]:
        """Evaluate destination eSIM, VoLTE, and 2G/3G sunset readiness via GET /v1/readiness/{imei}/{country}."""
        outbound = self._prepare_identifier(tac_or_imei, send_tac_only=send_tac_only, strict_luhn=strict_luhn)
        iso_country = self._validate_country(country)
        safe_id = urllib.parse.quote(outbound, safe="")
        return self._request("GET", f"/v1/readiness/{safe_id}/{iso_country}", return_404_json=True)

    def check_compatibility(self, tac_or_imei: str, country: str) -> Dict[str, Any]:
        """Evaluate 4G/5G band and voice operator compatibility via GET /v1/compatibility/{tac}/{country}."""
        tac8 = extract_tac(tac_or_imei)
        iso_country = self._validate_country(country)
        return self._request("GET", f"/v1/compatibility/{tac8}/{iso_country}", return_404_json=True)

    def list_countries(self) -> Dict[str, Any]:
        """List all supported countries and operator counts via GET /v1/compatibility/countries."""
        return self._request("GET", "/v1/compatibility/countries")

    def key_profile(self) -> Dict[str, Any]:
        """Inspect active API key plan, limits, and remaining quota via GET /v1/keys/me."""
        return self._request("GET", "/v1/keys/me")

    def key_usage(self, days: int = 30) -> Dict[str, Any]:
        """Retrieve daily usage analytics (1 to 90 days) via GET /v1/keys/usage."""
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 90:
            raise ValueError("days must be an integer between 1 and 90.")
        return self._request("GET", f"/v1/keys/usage?days={days}")
