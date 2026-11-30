"""Validate phone numbers with the Twilio Lookup v2 API.

The free basic lookup runs the numbering-plan check this module needs:
it returns the number in E.164 and national format plus ``valid`` and
``validation_errors`` (TOO_SHORT, TOO_LONG, INVALID_BUT_POSSIBLE,
INVALID_COUNTRY_CODE, INVALID_LENGTH, NOT_A_NUMBER).  ``valid`` means
"in a range a carrier can freely assign", not "currently reachable".
The paid Line Type Intelligence package
(``line_type_intelligence=True``) adds the line type and carrier name;
it is off by default because it bills per lookup.

Credentials come from explicit arguments first, then the environment,
in this order: ``TWILIO_ACCOUNT_SID`` + ``TWILIO_AUTH_TOKEN``;
``TWILIO_API_KEY`` (or ``TWILIO_API_SCI``, the name the deployment
uses) + ``TWILIO_API_SECRET`` (or ``TWILIO_API_CLIENT_SECRET``); or
``TWILIO_API_KEY="SKxxxx:secret"`` in one value.  A Twilio 404 ("no
such number") counts as status "invalid"; every other API failure (no
credentials, network error, auth error, 5xx) returns None so the caller
can treat the number as unchecked and retry later.
"""

import json
import os
from typing import Any, cast

import fire
from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

STATUS_MEANINGS = {
    "valid": "In a carrier-assignable range (numbering-plan check).",
    "invalid": "Failed the numbering-plan check; the errors say why.",
}

#: Lookup v2 response properties captured verbatim in ``raw_response``.
RESPONSE_FIELDS = (
    "calling_country_code",
    "country_code",
    "phone_number",
    "national_format",
    "valid",
    "validation_errors",
    "caller_name",
    "sim_swap",
    "call_forwarding",
    "line_type_intelligence",
    "line_status",
    "identity_match",
    "reassigned_number",
    "sms_pumping_risk",
    "phone_number_quality_score",
    "pre_fill",
    "url",
)


def _requested_fields(**packages: bool) -> str | None:
    """Join the requested package names into the ``fields`` argument.

    Args:
        packages: One ``package_name=flag`` entry per paid package.

    Returns:
        The comma-joined package list, or None when every flag is off
        (the free basic lookup).
    """
    requested = [name for name, wanted in packages.items() if wanted]
    return ",".join(requested) if requested else None


def _as_lookup_target(phone: Any) -> str:
    """Coerce one CLI/row value into a Lookup target string.

    fire parses a bare ``9065551234`` as an int, and consumes the
    unary plus of ``+19065551234`` the same way, so numeric CLI input
    arrives without its plus.  A digits-only value longer than the
    ten-digit US plan cannot be a default-US national number -- its
    leading digits are the country code -- so the E.164 plus is
    restored.

    Args:
        phone: The phone value as typed: an int, or a str in any
            format (loose national formats pass through untouched).

    Returns:
        The string form for the Lookup call.
    """
    text = str(phone).strip()
    if text.isdigit() and len(text) > 10:
        return f"+{text}"
    return text


def _resolve_credentials(
    api_key: str | None, api_secret: str | None, account_sid: str | None
) -> tuple[str, str, str | None] | None:
    """Resolve Twilio credentials from arguments or the environment.

    Explicit arguments win over the environment for the values they
    cover.  Environment-only resolution tries, in order: account SID +
    auth token; API key + secret (``TWILIO_API_SECRET`` or
    ``TWILIO_API_CLIENT_SECRET``); API key of the form ``SK...:secret``.

    Args:
        api_key (str | None): Explicit API key SID, or None.
        api_secret (str | None): Explicit API key secret, or None.
        account_sid (str | None): Explicit account SID, or None.

    Returns:
        tuple[str, str, str | None] | None: The (username, password,
        account_sid) triple for the SDK client -- account_sid may be
        None with API-key credentials -- or None when no credential
        shape resolves.
    """
    env_key = os.environ.get("TWILIO_API_KEY") or os.environ.get(
        "TWILIO_API_SCI"
    )
    env_secret = os.environ.get("TWILIO_API_SECRET") or os.environ.get(
        "TWILIO_API_CLIENT_SECRET"
    )
    env_sid = os.environ.get("TWILIO_ACCOUNT_SID")
    env_token = os.environ.get("TWILIO_AUTH_TOKEN")

    explicit = (api_key, api_secret, account_sid) != (None, None, None)
    if not explicit and env_sid and env_token:
        # Account SID + auth token: the username IS the account SID.
        return env_sid, env_token, env_sid

    username = api_key or env_key
    password = api_secret or env_secret
    sid = account_sid or env_sid
    if username and password:
        return username, password, sid
    if username and ":" in username:
        # One value of the form "SKxxxx:secret": split on the first ":".
        key, secret = username.split(":", 1)
        if secret:
            return key, secret, sid

    return None


def credentials_available() -> bool:
    """Report whether Twilio credentials are configured.

    Lets a caller skip the whole stage instead of paying one failed
    lookup per number.

    Returns:
        True when one of the accepted credential shapes resolves from
        the environment.
    """
    return _resolve_credentials(None, None, None) is not None


def _full_response(instance: Any) -> str:
    """Serialize the ENTIRE Lookup v2 response as JSON.

    Args:
        instance (object): The ``PhoneNumberInstance`` to serialize.

    Returns:
        str: JSON text with every documented response property
        (``default=str`` tolerates nested SDK values).
    """
    return json.dumps(
        {field: getattr(instance, field, None) for field in RESPONSE_FIELDS},
        default=str,
        sort_keys=True,
    )


def _error_response(error: TwilioRestException) -> str:
    """Serialize a failed lookup's error payload as JSON.

    Args:
        error (TwilioRestException): The exception raised by the SDK.

    Returns:
        str: JSON text carrying the Twilio error body.
    """
    return json.dumps(
        {
            "code": error.code,
            "message": error.msg,
            "method": error.method,
            "status": error.status,
            "uri": error.uri,
        },
        default=str,
        sort_keys=True,
    )


def lookup_phone(
    phone: Any = "",
    api_key: str | None = None,
    api_secret: str | None = None,
    account_sid: str | None = None,
    line_type_intelligence: bool = False,
    caller_name: bool = False,
    line_status: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any] | None:
    """Validate one phone number with Twilio Lookup v2.

    Args:
        phone (str | int): The number to check, in any format: an int
            (fire parses bare ``9065551234`` and eats the plus of
            ``+19065551234``), a quoted string with or without the
            country code, or a loose national format like
            ``(906) 555-1234`` (quote it for the shell).  Digits-only
            values longer than ten digits regain their E.164 plus.
        api_key (str | None): API key SID; defaults to the environment.
        api_secret (str | None): API key secret; defaults to the
            environment.
        account_sid (str | None): Account SID; defaults to the
            environment.  May be None with API-key credentials.
        line_type_intelligence (bool): Request the paid Line Type
            Intelligence package (bills per lookup; default off).
        caller_name (bool): Request the paid caller-name package
            (bills per lookup; US numbers only).
        line_status (bool): Request the paid Line Status package --
            "active" vs "unavailable" reachability signal (bills per
            lookup; default off).
        timeout (float): Request timeout in seconds.

    Returns:
        dict[str, Any] | None: Keys: phone (the number as passed in),
        status ("valid" | "invalid"), validation_errors (comma-joined
        Twilio codes, "" when valid), line_type and carrier_name (from
        the Line Type Intelligence package, "" without it),
        caller_name (the CNAM display name, "" without the package or
        when no name is published), line_status (the active/unavailable
        signal, "" without the package), national_format, country_code,
        and raw_response (the ENTIRE API response serialized as JSON).
        None when the API call itself failed (no credentials, network
        error, auth error, 5xx) -- the number is then unchecked and
        retried later.
    """
    credentials = _resolve_credentials(api_key, api_secret, account_sid)
    if credentials is None:
        print(
            "No Twilio credentials: pass api_key/api_secret or set "
            "TWILIO_ACCOUNT_SID + TWILIO_AUTH_TOKEN, TWILIO_API_KEY + "
            "TWILIO_API_SECRET (or TWILIO_API_CLIENT_SECRET), or "
            "TWILIO_API_KEY as 'SK...:secret'."
        )
        return None
    username, password, sid = credentials

    phone = _as_lookup_target(phone)
    fields = _requested_fields(
        line_type_intelligence=line_type_intelligence,
        caller_name=caller_name,
        line_status=line_status,
    )
    client = Client(
        username, password, sid, http_client=TwilioHttpClient(timeout=timeout)
    )
    try:
        instance = client.lookups.v2.phone_numbers(phone).fetch(fields=fields)
    except TwilioRestException as error:
        if error.status == 404:
            # 404 means "no such number": a verdict, not a call failure.
            return {
                "phone": phone,
                "status": "invalid",
                "validation_errors": "",
                "line_type": "",
                "carrier_name": "",
                "caller_name": "",
                "line_status": "",
                "national_format": "",
                "country_code": "",
                "raw_response": _error_response(error),
            }
        print(f"Twilio error looking up {phone}: {error}")
        return None
    except Exception as error:
        # Network and other transport failures: unchecked, retry later.
        print(f"Twilio lookup failed for {phone}: {error}")
        return None

    # The SDK annotates these payloads Optional[str]; the API sends dicts.
    package = cast("dict[str, Any]", instance.line_type_intelligence or {})
    name_package = cast("dict[str, Any]", instance.caller_name or {})
    # Line Status is documented as a string but arrives as a dict too.
    line_status_verdict = instance.line_status
    if isinstance(line_status_verdict, dict):
        line_status_verdict = line_status_verdict.get("status")
    return {
        "phone": phone,
        "status": "valid" if instance.valid else "invalid",
        "validation_errors": ",".join(
            str(code) for code in instance.validation_errors or []
        ),
        "line_type": str(package.get("type") or ""),
        "carrier_name": str(package.get("carrier_name") or ""),
        "caller_name": str(name_package.get("caller_name") or ""),
        "line_status": str(line_status_verdict or ""),
        "national_format": str(instance.national_format or ""),
        "country_code": str(instance.country_code or ""),
        "raw_response": _full_response(instance),
    }


def verify_phone(
    phone: Any = "",
    api_key: str | None = None,
    api_secret: str | None = None,
    account_sid: str | None = None,
    line_type_intelligence: bool = False,
    caller_name: bool = False,
    line_status: bool = False,
    full: bool = False,
    timeout: float = 30.0,
) -> bool:
    """Verify a phone number with the Twilio Lookup API.

    Args:
        phone (str | int): The number to check, in any format (int,
            quoted, or loose national format -- see :func:`lookup_phone`).
        api_key (str | None): API key SID; defaults to the environment.
        api_secret (str | None): API key secret; defaults to the
            environment.
        account_sid (str | None): Account SID; defaults to the
            environment.  May be None with API-key credentials.
        line_type_intelligence (bool): Request the paid Line Type
            Intelligence package (bills per lookup; default off).
        caller_name (bool): Request the paid caller-name package
            (bills per lookup; US numbers only).
        line_status (bool): Request the paid Line Status package
            (bills per lookup; default off).
        full (bool): Request every paid package in one lookup --
            equivalent to passing all three flags together (bills
            ~$0.025 per lookup).
        timeout (float): Request timeout in seconds.

    Returns:
        bool: True only when Twilio reports status "valid".  False for
        every other status; read the printed status to distinguish
        "confirmed invalid" from "could not check".
    """
    result = lookup_phone(
        phone,
        api_key=api_key,
        api_secret=api_secret,
        account_sid=account_sid,
        line_type_intelligence=line_type_intelligence or full,
        caller_name=caller_name or full,
        line_status=line_status or full,
        timeout=timeout,
    )
    if result is None:
        return False

    print(f"Phone: {result['phone']}")
    from ccat.domain import normalize_phone

    print(
        f"Normalized (replay key): {normalize_phone(result['phone']) or 'n/a'}"
    )
    print(
        f"Status: {result['status']} - "
        f"{STATUS_MEANINGS.get(str(result['status']), 'Unknown status.')}"
    )
    print(f"Validation errors: {result['validation_errors'] or 'none'}")
    print(f"Line type: {result['line_type'] or 'unknown'}")
    print(f"Carrier: {result['carrier_name'] or 'unknown'}")
    print(f"Caller name: {result['caller_name'] or 'unknown'}")
    print(f"Line status: {result['line_status'] or 'unknown'}")
    print(f"National format: {result['national_format'] or 'n/a'}")

    return result["status"] == "valid"


if __name__ == "__main__":
    fire.Fire({"lookup": verify_phone})
