"""Unit test suite for hicelltek_tac (offline validators + mocked HTTP transport)."""

from __future__ import annotations

import email.message
import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hicelltek_tac import (  # noqa: E402
    HiCellTekApiError,
    HiCellTekTacClient,
    classify_tac_prefix,
    compute_luhn_check_digit,
    extract_tac,
    is_valid_imei_luhn,
)


class _FakeHttpResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestOfflineValidators(unittest.TestCase):
    def test_3gpp_ts_23003_luhn_check_digit(self) -> None:
        # 3GPP TS 23.003 standard Luhn verification
        body14 = "35407115123456"
        digit = compute_luhn_check_digit(body14)
        valid_imei = f"{body14}{digit}"
        self.assertTrue(is_valid_imei_luhn(valid_imei))
        self.assertTrue(is_valid_imei_luhn(f"{body14[:8]}-{body14[8:14]}-{digit}"))
        tampered = f"{body14}{(int(digit) + 1) % 10}"
        self.assertFalse(is_valid_imei_luhn(tampered))
        self.assertFalse(is_valid_imei_luhn("35407115"))

    def test_extract_tac_and_strict_luhn_mode(self) -> None:
        self.assertEqual(extract_tac("3540 7115"), "35407115")
        digit = compute_luhn_check_digit("35407115999999")
        self.assertEqual(extract_tac(f"35407115999999{digit}", strict_luhn=True), "35407115")
        with self.assertRaises(ValueError):
            extract_tac(f"35407115999999{(int(digit) + 2) % 10}", strict_luhn=True)

    def test_gsma_ts06_test_me_rbi_classification(self) -> None:
        self.assertEqual(classify_tac_prefix("00440015"), "test_me_rbi")
        self.assertEqual(classify_tac_prefix("02123456"), "test_me_rbi")
        self.assertEqual(classify_tac_prefix("01123456"), "commercial_candidate")  # PTCRB = 01 (commercial)
        self.assertEqual(classify_tac_prefix("35407115"), "commercial_candidate")  # BABT = 35 (commercial)


class TestHiCellTekTacClient(unittest.TestCase):
    def test_security_enforces_https_and_non_empty_key(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(ValueError):
                HiCellTekTacClient()
        with self.assertRaises(ValueError):
            HiCellTekTacClient(api_key="hct_placeholder", base_url="http://imei.hicelltek.com/api")
        with self.assertRaises(ValueError):
            HiCellTekTacClient(api_key="hct_placeholder", timeout_seconds=0)

    def test_context_manager_and_privacy_tac_truncation(self) -> None:
        captured: dict = {}

        def fake_urlopen(req: object, timeout: float = 10.0) -> _FakeHttpResponse:
            r = req  # type: ignore[assignment]
            captured["url"] = r.full_url  # type: ignore[attr-defined]
            captured["body"] = json.loads(r.data.decode("utf-8"))  # type: ignore[attr-defined]
            captured["key"] = r.headers.get("X-api-key")  # type: ignore[attr-defined]
            captured["timeout"] = timeout
            return _FakeHttpResponse({"found": True, "tac": "35407115", "model": "Galaxy S24"})

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            with HiCellTekTacClient(api_key="hct_placeholder", timeout_seconds=5.0) as client:
                result = client.lookup("354071150000000")

        self.assertTrue(result["found"])
        self.assertEqual(captured["url"], "https://imei.hicelltek.com/api/v1/tac/lookup")
        self.assertEqual(captured["body"], {"query": "35407115", "lang": "en"})
        self.assertEqual(captured["key"], "hct_placeholder")
        self.assertEqual(captured["timeout"], 5.0)

    def test_404_structured_rbi_reason_returned_without_exception(self) -> None:
        client = HiCellTekTacClient(api_key="hct_placeholder")
        miss_payload = {
            "found": False,
            "tac": "99123456",
            "valid_tac": False,
            "reason": "unallocated_rbi",
            "message": "Unallocated RBI",
        }
        err = urllib.error.HTTPError(
            url="https://imei.hicelltek.com/api/v1/tac/lookup",
            code=404,
            msg="Not Found",
            hdrs=email.message.Message(),
            fp=io.BytesIO(json.dumps(miss_payload).encode("utf-8")),
        )
        with patch("urllib.request.urlopen", side_effect=err):
            result = client.lookup("99123456")
        self.assertFalse(result["found"])
        self.assertEqual(result["reason"], "unallocated_rbi")

    def test_429_parses_retry_after_header(self) -> None:
        client = HiCellTekTacClient(api_key="hct_placeholder")
        hdrs = email.message.Message()
        hdrs["Retry-After"] = "45"
        err = urllib.error.HTTPError(
            url="https://imei.hicelltek.com/api/v1/tac/lookup",
            code=429,
            msg="Too Many Requests",
            hdrs=hdrs,
            fp=io.BytesIO(json.dumps({"message": "Daily quota reached"}).encode("utf-8")),
        )
        with patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(HiCellTekApiError) as ctx:
                client.lookup("35407115")
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(ctx.exception.retry_after_seconds, 45)
        self.assertIn("Daily quota reached", ctx.exception.message)

    def test_batch_rejects_strings_empty_and_over_100(self) -> None:
        client = HiCellTekTacClient(api_key="hct_placeholder")
        with self.assertRaises(ValueError):
            client.batch_lookup([])
        with self.assertRaises(ValueError):
            client.batch_lookup("35407115")  # passing a bare string instead of list must fail loudly
        with self.assertRaises(ValueError):
            client.batch_lookup(["35407115"] * 101)

    def test_readiness_and_usage_input_validation(self) -> None:
        client = HiCellTekTacClient(api_key="hct_placeholder")
        with self.assertRaises(ValueError):
            client.check_readiness("35407115", "FRA")
        with self.assertRaises(ValueError):
            client.key_usage(days=0)
        with self.assertRaises(ValueError):
            client.key_usage(days=True)  # bool is a subclass of int in Python


if __name__ == "__main__":
    unittest.main()
