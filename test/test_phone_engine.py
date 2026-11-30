"""Unit tests for phone normalization and the Twilio lookup engine."""

import json
import types
from typing import Any

import pytest
from twilio.base.exceptions import TwilioRestException

from ccat.domain import normalize_phone
from ccat.engines import twilio_phone_check
from ccat.engines.twilio_phone_check import lookup_phone, verify_phone

#: TWILIO_* environment variables the engine reads; tests pin them so
#: credential resolution never depends on the operator's environment.
TWILIO_ENV_VARS = (
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_API_KEY",
    "TWILIO_API_SCI",
    "TWILIO_API_SECRET",
    "TWILIO_API_CLIENT_SECRET",
)


@pytest.fixture(autouse=True)
def _clear_twilio_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every TWILIO_* variable out of the test environment."""
    for name in TWILIO_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class TestNormalizePhone:
    """Replay-key normalization for typed phone numbers."""

    def test_us_10_digit(self) -> None:
        """Ten digits gain the +1 country prefix."""
        assert normalize_phone("(906) 555-1234") == "+19065551234"

    def test_us_11_digit_leading_one(self) -> None:
        """Eleven digits starting with 1 keep their digits after +."""
        assert normalize_phone("1-906-555-1234") == "+19065551234"

    def test_plus_e164_passthrough(self) -> None:
        """A + input with 8-15 digits stays E.164."""
        assert normalize_phone("+19065551234") == "+19065551234"

    def test_international_number(self) -> None:
        """A +44 number keeps its full international form."""
        assert normalize_phone("+44 20 7946 0018") == "+442079460018"

    def test_extension_suffix_cut(self) -> None:
        """X / ext. / ; suffixes are cut before digit extraction."""
        assert normalize_phone("(906) 555-1234 x22") == "+19065551234"
        assert normalize_phone("906-555-1234 ext. 4") == "+19065551234"
        assert normalize_phone("906-555-1234;99") == "+19065551234"

    def test_five_digit_junk(self) -> None:
        """Unrecognizable input stays bare digits (stable key)."""
        assert normalize_phone("12-345") == "12345"

    def test_empty_string(self) -> None:
        """No digits at all yields the empty key."""
        assert normalize_phone("") == ""
        assert normalize_phone("   ") == ""


class _StubInstance:
    """Minimal PhoneNumberInstance stand-in.

    Attributes:
        fields: Every documented response property, set from the
            keyword arguments (None when absent).
    """

    def __init__(self, **fields: Any) -> None:
        """Store one attribute per documented response property.

        Args:
            fields: The response values to expose as attributes.
        """
        for name in twilio_phone_check.RESPONSE_FIELDS:
            setattr(self, name, fields.get(name))


def _stub_client(
    monkeypatch: pytest.MonkeyPatch,
    instance: _StubInstance | None = None,
    error: Exception | None = None,
) -> list[tuple[str, object]]:
    """Patch the SDK Client with a fake returning a stub instance.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        instance: The stub the fake ``fetch`` returns.
        error: An exception the fake ``fetch`` raises instead.

    Returns:
        The list of (number, fields) arguments each fetch received.
    """
    calls: list[tuple[str, object]] = []

    def phone_numbers(number: str) -> Any:
        """Return a context whose fetch records its arguments."""

        def fetch(fields: object = None) -> _StubInstance:
            """Return the stub, or raise the configured error."""
            calls.append((number, fields))
            if error is not None:
                raise error
            assert instance is not None
            return instance

        return types.SimpleNamespace(fetch=fetch)

    fake = types.SimpleNamespace(
        lookups=types.SimpleNamespace(
            v2=types.SimpleNamespace(phone_numbers=phone_numbers)
        )
    )
    monkeypatch.setattr(
        twilio_phone_check, "Client", lambda *args, **kwargs: fake
    )
    return calls


_VALID_INSTANCE = _StubInstance(
    calling_country_code="1",
    country_code="US",
    phone_number="+19065551234",
    national_format="(906) 555-1234",
    valid=True,
    validation_errors=None,
    url="https://lookups.twilio.com/v2/PhoneNumbers/+19065551234",
)


class TestLookupPhone:
    """Twilio Lookup v2 engine behavior with the SDK faked."""

    def test_valid_number(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A valid response maps to status "valid" with empty errors."""
        _stub_client(monkeypatch, _VALID_INSTANCE)
        result = lookup_phone(
            "+19065551234", api_key="SKtest", api_secret="secret"
        )
        assert result is not None
        assert result["phone"] == "+19065551234"
        assert result["status"] == "valid"
        assert result["validation_errors"] == ""
        assert result["national_format"] == "(906) 555-1234"
        assert result["country_code"] == "US"
        assert result["line_type"] == ""
        assert result["carrier_name"] == ""

    def test_invalid_number(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """valid=False plus validation errors maps to "invalid"."""
        _stub_client(
            monkeypatch,
            _StubInstance(
                calling_country_code="1",
                country_code="US",
                phone_number="+19065551234",
                national_format="(906) 555-1234",
                valid=False,
                validation_errors=["TOO_LONG"],
                url="https://lookups.twilio.com/v2/PhoneNumbers/+19065551234",
            ),
        )
        result = lookup_phone(
            "+1906555123410", api_key="SKtest", api_secret="secret"
        )
        assert result is not None
        assert result["status"] == "invalid"
        assert result["validation_errors"] == "TOO_LONG"

    def test_line_type_intelligence_package(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The paid package's type and carrier land in the result."""
        calls = _stub_client(
            monkeypatch,
            _StubInstance(
                calling_country_code="1",
                country_code="US",
                phone_number="+19065551234",
                national_format="(906) 555-1234",
                valid=True,
                validation_errors=None,
                line_type_intelligence={
                    "type": "mobile",
                    "carrier_name": "Verizon",
                    "mobile_country_code": "310",
                    "mobile_network_code": "004",
                    "error_code": None,
                },
                url="https://lookups.twilio.com/v2/PhoneNumbers/+19065551234",
            ),
        )
        result = lookup_phone(
            "+19065551234",
            api_key="SKtest",
            api_secret="secret",
            line_type_intelligence=True,
        )
        assert result is not None
        assert result["line_type"] == "mobile"
        assert result["carrier_name"] == "Verizon"
        assert calls == [("+19065551234", "line_type_intelligence")]

    def test_caller_name_and_line_status_packages(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The paid caller-name and Line Status packages land in the result."""
        calls = _stub_client(
            monkeypatch,
            _StubInstance(
                calling_country_code="1",
                country_code="US",
                phone_number="+19065551234",
                national_format="(906) 555-1234",
                valid=True,
                validation_errors=None,
                line_type_intelligence={
                    "type": "mobile",
                    "carrier_name": "Verizon",
                },
                caller_name={
                    "caller_name": "JANE DOE",
                    "phone_number_type": "CONSUMER",
                },
                line_status={"status": "active", "error_code": None},
                url="https://lookups.twilio.com/v2/PhoneNumbers/+19065551234",
            ),
        )
        result = lookup_phone(
            "+19065551234",
            api_key="SKtest",
            api_secret="secret",
            line_type_intelligence=True,
            caller_name=True,
            line_status=True,
        )
        assert result is not None
        assert result["caller_name"] == "JANE DOE"
        assert result["line_status"] == "active"
        assert result["line_type"] == "mobile"
        assert calls == [
            (
                "+19065551234",
                "line_type_intelligence,caller_name,line_status",
            )
        ]

    def test_integer_and_country_code_inputs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Fire's int parsing is undone: bare digits regain their plus."""
        calls = _stub_client(monkeypatch, _VALID_INSTANCE)

        # Ten digits: left bare for Twilio's default-US parsing.
        result = lookup_phone(9065551234, api_key="SK", api_secret="s")
        assert result is not None
        assert calls[-1] == ("9065551234", None)
        # fire eats the plus of "+19065551234" (unary-plus int): the
        # eleven digits regain it as the US country code.
        result = lookup_phone(19065551234, api_key="SK", api_secret="s")
        assert result is not None
        assert calls[-1] == ("+19065551234", None)
        # Non-US country codes survive the same way.
        result = lookup_phone(442079460018, api_key="SK", api_secret="s")
        assert result is not None
        assert calls[-1] == ("+442079460018", None)
        # A quoted plus passes through verbatim.
        result = lookup_phone("+19065551234", api_key="SK", api_secret="s")
        assert result is not None
        assert calls[-1] == ("+19065551234", None)
        # Loose national formats pass through untouched.
        result = lookup_phone("(906) 555-1234", api_key="SK", api_secret="s")
        assert result is not None
        assert calls[-1] == ("(906) 555-1234", None)

    def test_full_flag_requests_every_package(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """--full is shorthand for all three paid flags together."""
        calls = _stub_client(
            monkeypatch,
            _StubInstance(
                calling_country_code="1",
                country_code="US",
                phone_number="+19065551234",
                national_format="(906) 555-1234",
                valid=True,
                validation_errors=None,
                line_type_intelligence={"type": "mobile"},
                url="https://lookups.twilio.com/v2/PhoneNumbers/+19065551234",
            ),
        )
        assert verify_phone(9065551234, api_key="SK", api_secret="s", full=True)
        assert calls == [
            (
                "9065551234",
                "line_type_intelligence,caller_name,line_status",
            )
        ]

    def test_404_is_invalid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A Twilio 404 means "no such number", not a call failure."""
        _stub_client(
            monkeypatch,
            error=TwilioRestException(
                404,
                "/v2/PhoneNumbers/+190655512341",
                "The requested resource was not found",
                code=20404,
            ),
        )
        result = lookup_phone(
            "+190655512341", api_key="SKtest", api_secret="secret"
        )
        assert result is not None
        assert result["status"] == "invalid"

    def test_other_api_error_returns_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Any other Twilio error leaves the number unchecked."""
        _stub_client(
            monkeypatch,
            error=TwilioRestException(
                500, "/v2/PhoneNumbers/+19065551234", "Internal error"
            ),
        )
        assert (
            lookup_phone("+19065551234", api_key="SKtest", api_secret="secret")
            is None
        )

    def test_no_credentials_returns_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without credentials the number is never sent to Twilio."""
        monkeypatch.setattr(
            twilio_phone_check,
            "Client",
            lambda *args, **kwargs: pytest.fail("no call"),
        )
        assert lookup_phone("+19065551234") is None

    def test_raw_response_is_full_json(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """raw_response is valid JSON with every response property."""
        _stub_client(monkeypatch, _VALID_INSTANCE)
        result = lookup_phone(
            "+19065551234", api_key="SKtest", api_secret="secret"
        )
        assert result is not None
        payload = json.loads(result["raw_response"])
        assert set(payload) == set(twilio_phone_check.RESPONSE_FIELDS)
        assert payload["phone_number"] == "+19065551234"
        assert payload["valid"] is True


class TestCredentialResolution:
    """Environment credential shapes the engine accepts."""

    def test_api_key_and_client_secret(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """TWILIO_API_SCI + TWILIO_API_CLIENT_SECRET resolve."""
        monkeypatch.setenv("TWILIO_API_SCI", "SKdeploy")
        monkeypatch.setenv("TWILIO_API_CLIENT_SECRET", "deploysecret")
        assert twilio_phone_check.credentials_available() is True
        assert twilio_phone_check._resolve_credentials(None, None, None) == (
            "SKdeploy",
            "deploysecret",
            None,
        )

    def test_api_key_and_secret(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """TWILIO_API_KEY + TWILIO_API_SECRET resolve."""
        monkeypatch.setenv("TWILIO_API_KEY", "SKstandard")
        monkeypatch.setenv("TWILIO_API_SECRET", "standardsecret")
        assert twilio_phone_check._resolve_credentials(None, None, None) == (
            "SKstandard",
            "standardsecret",
            None,
        )

    def test_account_sid_and_auth_token(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """TWILIO_ACCOUNT_SID + TWILIO_AUTH_TOKEN resolve first."""
        monkeypatch.setenv("TWILIO_ACCOUNT_SID", "ACdeploy")
        monkeypatch.setenv("TWILIO_AUTH_TOKEN", "authtoken")
        monkeypatch.setenv("TWILIO_API_SCI", "SKdeploy")
        monkeypatch.setenv("TWILIO_API_CLIENT_SECRET", "deploysecret")
        assert twilio_phone_check._resolve_credentials(None, None, None) == (
            "ACdeploy",
            "authtoken",
            "ACdeploy",
        )

    def test_single_combined_value(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One 'SK...:secret' value splits into key and secret."""
        monkeypatch.setenv("TWILIO_API_KEY", "SKcombined:combinedsecret")
        assert twilio_phone_check._resolve_credentials(None, None, None) == (
            "SKcombined",
            "combinedsecret",
            None,
        )

    def test_no_credentials(self) -> None:
        """Without any credential shape nothing resolves."""
        assert twilio_phone_check.credentials_available() is False
        assert twilio_phone_check._resolve_credentials(None, None, None) is None
