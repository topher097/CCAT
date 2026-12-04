"""Configuration models and loader for the CCAT pipeline.

The live configuration is the ``settings`` row (key ``'current'``) in
the database; the JSON file (default ``config/ccat_2026.json``) is the
seed/import format and the fallback for CLI runs before a database
exists.  A load validates into a :class:`Config` instance and fails
fast on unknown keys, missing required keys, or invalid vocabulary
references (see pipeline_architecture.md §3).
"""

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    ValidationError,
    field_validator,
    model_validator,
)

if TYPE_CHECKING:
    from ccat.services.settings import SettingsSnapshot

logger = logging.getLogger(__name__)

#: Bundled season config: the migration seed and the missing-row fallback.
DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "ccat_2026.json"
)

#: Configuration keys kept only for the legacy workbook commands.  The
#: configuration files do not carry them, and the settings tree must not
#: write them back.
DEPRECATED_CONFIG_KEYS = ("excel_file",)

#: Allowed values for a column's ``type`` declaration (§3).
COLUMN_TYPES = frozenset(
    {
        "string",
        "name",
        "email",
        "phone_us",
        "int",
        "float",
        "bool",
        "date",
        "datetime",
        "enum",
    }
)

#: Tables configured in the workbook contract (§4).
TABLE_NAMES = ("sponsor", "family", "child")


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid.

    Attributes:
        errors: Structured contract violations (``path``/``message``
            pairs) when the failure came from the configuration
            contract; empty for file-level problems.
    """

    def __init__(
        self, message: str, errors: list[dict[str, str]] | None = None
    ) -> None:
        """Initialize the error.

        Args:
            message: Human-readable failure description.
            errors: Structured contract violations, when known.
        """
        super().__init__(message)
        self.errors = errors or []


class ColumnSpec(BaseModel):
    """Declarative spec of one imported column (§3).

    Attributes:
        type: Validation type applied after cleaning.
        rename: Source Zite column name mapped onto this key, when the
            auto-normalized name differs.
        default: Value substituted for null before validation.
        values: Inline enum value list, or the name of a vocabulary in
            ``config.vocabularies``.
    """

    model_config = ConfigDict(extra="forbid")

    type: str
    rename: str | None = None
    default: Any = None
    values: str | list[str] | None = None

    @field_validator("type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        """Reject column types outside the supported set."""
        if value not in COLUMN_TYPES:
            raise ValueError(f"unknown column type {value!r}")
        return value

    @property
    def has_default(self) -> bool:
        """Whether a ``default`` key was explicitly declared (even null)."""
        return "default" in self.model_fields_set


class TableSpec(BaseModel):
    """Column specs for one Zite table."""

    model_config = ConfigDict(extra="forbid")

    columns: dict[str, ColumnSpec]


class ZiteSpec(BaseModel):
    """Zite table references consumed by ``ccat.zite.get_table_data``."""

    model_config = ConfigDict(extra="forbid")

    sponsor: str
    family: str
    child: str


class AIScreeningSpec(BaseModel):
    """AI screening settings (module 2), used via the opencode SDK.

    Attributes:
        model: Model reference (``provider/model``) used for screening.
        system_prompt: The screening system prompt.
        temperature: Sampling temperature (0.0 = deterministic).
        max_workers: Concurrent LLM requests during batch screening.
            One opencode session is created per worker thread.
        overwrite_new: Let the model's corrections overwrite the
            existing values of children whose status is still ``new``.
            Off by default, so the human-edit protection of §7.3 keeps
            holding; on, a re-screened ``new`` child takes the model's
            value even where a human already edited that field.
    """

    model_config = ConfigDict(extra="forbid")

    model: str
    system_prompt: str
    temperature: float = 0.0
    max_workers: int = 4
    overwrite_new: bool = False

    @field_validator("max_workers")
    @classmethod
    def _check_max_workers(cls, value: int) -> int:
        """Require a positive worker count."""
        if value <= 0:
            raise ValueError("ai_screening.max_workers must be positive")
        return value


class ClarifySpec(BaseModel):
    """Clarification email tool settings (module 7).

    Attributes:
        model: Model reference (``provider/model``) writing the email
            prose, via the opencode SDK (same pattern as module 2).
        system_prompt: Instructions for the email-writing model; the
            family record JSON is appended at send time.
        email_template_html_file: Jinja2 HTML template wrapping the
            model's prose fragments in paste-safe inline-CSS markup.
        output_dir: Directory receiving one ``family_<id>.html`` draft
            and its ``family_<id>.json`` companion (the editable
            subject/fragment data) per generated email.
        clarifications_csv: CSV path refreshed from the workbook on
            every ``ccat clarify-export`` run; it carries a
            ``clarification_email_file`` column referencing each
            family's saved draft when one exists.
    """

    model_config = ConfigDict(extra="forbid")

    model: str
    system_prompt: str
    email_template_html_file: str = "data/clarification_email_2026.html"
    output_dir: str = "output/clarify_emails"
    clarifications_csv: str = "output/clarifications.csv"


class ScreeningSpec(BaseModel):
    """Pre-audit screening settings (module 2, non-AI checks)."""

    model_config = ConfigDict(extra="forbid")

    #: Same-family children born at most this many days apart are
    #: recorded in ``dob_conflict_log`` (§5.6); 274 days is ~9 months.
    sibling_dob_max_gap_days: int = 274

    @field_validator("sibling_dob_max_gap_days")
    @classmethod
    def _check_gap_days(cls, value: int) -> int:
        """Require a positive day threshold."""
        if value <= 0:
            raise ValueError("sibling_dob_max_gap_days must be positive")
        return value


class EmailCheckSpec(BaseModel):
    """ZeroBounce email deliverability check settings (module 2).

    Attributes:
        enabled: Run the bulk ZeroBounce check during screening.
        workers: Fallback per-email checks run on this many worker
            threads (the bulk batch path uses one call per 100 emails).
        delay: Retained for sequential pacing; the bulk and threaded
            paths do not sleep between calls.
        api_key_env: Environment variable holding the ZeroBounce key.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    workers: int = 4
    delay: float = 0.25
    api_key_env: str = "ZEROBOUNCE_API_KEY"

    @field_validator("workers")
    @classmethod
    def _check_workers(cls, value: int) -> int:
        """Require at least one worker thread."""
        if value < 1:
            raise ValueError("workers must be positive")
        return value


class AddressCheckSpec(BaseModel):
    """Nominatim family-address validation settings (module 2).

    Attributes:
        enabled: Run the address check during screening.
        base_url: Nominatim root URL (self-hosted instances work).
        delay: Seconds between requests; the OSM usage policy caps
            Nominatim at 1 request per second.
        user_agent: Identifying User-Agent header (required by the
            OSM usage policy).
        timeout: Per-request timeout in seconds.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    base_url: str = "https://nominatim.openstreetmap.org"
    delay: float = 1.1
    user_agent: str = "ccat-angel-tree/1.0 (family address validation)"
    timeout: float = 30.0


class PhoneCheckSpec(BaseModel):
    """Twilio Lookup v2 phone validation settings (module 2).

    Attributes:
        enabled: Run the phone check during screening.  Off by
            default so unit-test configs built from the model never
            call Twilio; the deployed JSON configs enable it.
        workers: Threaded lookup worker count (I/O-bound).
        delay: Seconds slept by each worker before its call.
        line_type_intelligence: Request the paid Line Type
            Intelligence package (costs money per lookup; off).
        caller_name: Request the paid caller-name package (costs
            money per lookup; US numbers only).
        line_status: Request the paid Line Status package -- the
            active/unavailable reachability signal (costs money per
            lookup; off).
        timeout: Per-lookup timeout in seconds.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    workers: int = 4
    delay: float = 0.25
    line_type_intelligence: bool = False
    caller_name: bool = False
    line_status: bool = False
    timeout: float = 30.0

    @field_validator("workers")
    @classmethod
    def _check_workers(cls, value: int) -> int:
        """Require at least one worker thread."""
        if value < 1:
            raise ValueError("workers must be positive")
        return value


class MatchRunSpec(BaseModel):
    """Default run flags for the automatic matcher (module 4b)."""

    model_config = ConfigDict(extra="forbid")

    test: bool = False
    skip_match: bool = False

    @model_validator(mode="after")
    def _exclusive(self) -> "MatchRunSpec":
        """Reject the combination the runtime already ignores."""
        if self.test and self.skip_match:
            raise ValueError("test and skip_match cannot both be set")
        return self


class GenerateRunSpec(BaseModel):
    """Default run flags for sheet and packet generation (module 5)."""

    model_config = ConfigDict(extra="forbid")

    test: bool = False
    overwrite: bool = False
    max_workers: int = 4


class MatchmakingSpec(BaseModel):
    """Lexicographic tier weights (module 4, §8.3) and run defaults.

    Weights are sized so no lower tier can outweigh a higher one.
    """

    model_config = ConfigDict(extra="forbid")

    location_weight: int = 1000
    age_weight: int = 100
    gender_weight: int = 1
    run: MatchRunSpec = MatchRunSpec()


class GenerateSpec(BaseModel):
    """Run defaults for the generation command."""

    model_config = ConfigDict(extra="forbid")

    run: GenerateRunSpec = GenerateRunSpec()


class InfoSheetSpec(BaseModel):
    """Child info sheet generation settings (module 5).

    Attributes:
        template_file: Path to the py3o LibreOffice ``.ott`` template.
        output_dir: Directory receiving one ``AT<season>_<angel_id>.pdf``
            per sponsored child.
        soffice_binary: LibreOffice binary used for the ODT -> PDF
            conversion.
        mappings: py3o template variable (dotted, e.g.
            ``"entry.colors"``) mapped onto the column key of the
            enriched ``final_child`` row (see module 5).
        contact_placeholder_length: Number of underscore characters in
            the hand-fill placeholder rendered for missing sponsor
            contact info (§13.2).
        contact_placeholder_affiliations: Sponsor affiliations whose
            missing contact info renders the placeholder (§13.2);
            other affiliations render blank.
        max_workers: Concurrent sheet generations (py3o render +
            LibreOffice conversion); each worker thread gets its own
            temporary LibreOffice profile.  Values above the number of
            pending children are clamped.
        conversion_timeout_seconds: Hard ceiling for one headless
            LibreOffice conversion (DB-mode worker; the legacy module
            keeps its identical built-in constant).
    """

    model_config = ConfigDict(extra="forbid")

    template_file: str
    output_dir: str
    soffice_binary: str = "soffice"
    contact_placeholder_length: int = 30
    contact_placeholder_affiliations: tuple[str, ...] = ()
    mappings: dict[str, str]
    max_workers: int = 4
    conversion_timeout_seconds: float = 300.0

    @field_validator("max_workers")
    @classmethod
    def _check_max_workers(cls, value: int) -> int:
        """Require a positive worker count."""
        if value <= 0:
            raise ValueError("info_sheet.max_workers must be positive")
        return value

    @field_validator("conversion_timeout_seconds")
    @classmethod
    def _check_conversion_timeout(cls, value: float) -> float:
        """Require a positive conversion deadline."""
        if value <= 0:
            raise ValueError(
                "info_sheet.conversion_timeout_seconds must be positive"
            )
        return value

    @model_validator(mode="after")
    def _check_mappings(self) -> "InfoSheetSpec":
        """Require non-empty, well-formed variable mappings."""
        if self.contact_placeholder_length < 1:
            raise ValueError(
                "info_sheet.contact_placeholder_length must be at least 1"
            )
        if any(not label for label in self.contact_placeholder_affiliations):
            raise ValueError(
                "info_sheet.contact_placeholder_affiliations entries"
                " must be non-empty"
            )
        if not self.mappings:
            raise ValueError("info_sheet.mappings must not be empty")
        for variable, column in self.mappings.items():
            parts = variable.split(".")
            if len(parts) < 2 or not all(parts):
                raise ValueError(
                    f"info_sheet.mappings: variable {variable!r} must be a"
                    " dotted py3o path with a namespace (e.g. 'entry.colors')"
                )
            if not column:
                raise ValueError(
                    f"info_sheet.mappings: {variable!r} maps to an empty column"
                )
        return self


class ReportSpec(BaseModel):
    """Statistics report settings (module 6).

    Attributes:
        output_dir: Directory receiving the dated ``<prefix>_<date>.html``
            and ``.pdf`` report files.
        filename_prefix: Report filename prefix; the current date is
            appended (e.g. ``report_2026-11-10``).
        timezone: ``local`` (server local time, today's behavior) or an
            IANA zone key (e.g. ``America/Detroit``) used to date-stamp
            report filenames and content.
    """

    model_config = ConfigDict(extra="forbid")

    output_dir: str = "output/reports"
    filename_prefix: str = "report"
    timezone: str = "local"

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        """Require ``local`` or a resolvable IANA zone key."""
        if value == "local":
            return value
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError(
                f"report.timezone must be 'local' or a valid IANA zone"
                f" key, got {value!r}"
            ) from error
        return value


class SponsorPacketSpec(BaseModel):
    """Sponsor packet settings (module 5b).

    Attributes:
        email_template_html_file: Path to the Jinja2 HTML email
            template; rendered once per sponsor with assigned angels.
        instructions_file: PDF copied as-is into each sponsor's packet
            directory (the emailed sponsor instructions).
        output_dir: Root directory receiving one
            ``<sponsor_id>/`` packet directory per sponsor with
            assigned angels, holding the email draft
            (``<prefix>_<sponsor_id>.html``) and the combined PDF
            (``Sponsor <sponsor_id> - Child Information <season>.pdf``).
        filename_prefix: Prefix for the email draft filename inside
            each sponsor directory (e.g.
            ``sponsor_packet_<sponsor_id>.html``).
        bcc_emails: Addresses copied into every draft's BCC line
            (typically program coordinators).
    """

    model_config = ConfigDict(extra="forbid")

    email_template_html_file: str = "data/sponsor_packet_email_2026.html"
    instructions_file: str = "data/Sponsor Instruction 2026.pdf"
    output_dir: str = "output/sponsor_packets"
    filename_prefix: str = "sponsor_packet"
    bcc_emails: list[str] = []


class DispatchSpec(BaseModel):
    """Sponsor packet email dispatch settings (dispatch page).

    Attributes:
        enabled: Whether the page may send.  Off by default, so a
            deployment without an authorized mail account starts fine and
            the page says the mail is not configured.
        sender_email: The From address.  It must be the authorized
            account or a verified send-as alias.
        sender_name: The From display name sponsors see.
        reply_to: The Reply-To address, when it differs from From.
        client_file: The OAuth client secret file.  The existing Drive
            client is reused; only the token is separate.
        token_file: The Gmail token file, carrying the ``gmail.send``
            scope.
        credential_source: Where the sending credentials come from.
            ``"oauth"`` uses the Gmail token written by
            ``ccat mail-authorize``; ``"service_account"`` uses the
            base64 service account key in the ``GOOGLE_SERVICE_ACCOUNT_KEY``
            environment variable.
        service_account_subject: The Workspace user the service account
            impersonates (domain-wide delegation).  A service account owns
            no mailbox, so Gmail only accepts its sends when this names a
            user in a Workspace domain whose administrator authorized the
            service account's client id for the ``gmail.send`` scope.
        timeout_seconds: Per-request timeout for the mail provider.
        max_attachment_bytes: The largest total attachment size one
            message may carry.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    sender_email: str = ""
    sender_name: str = "The Copper Country Angel Tree Team"
    reply_to: str = ""
    client_file: str = "ccat_google_credentials.json"
    token_file: str = "ccat_google_gmail_token.json"
    credential_source: Literal["oauth", "service_account"] = "oauth"
    service_account_subject: str = ""
    timeout_seconds: float = 30.0
    max_attachment_bytes: int = 25_000_000


class StorageSpec(BaseModel):
    """Active season-storage selection (refactor decision D12).

    Attributes:
        mode: Deprecated. ``workbook`` and ``db`` are accepted, but no
            code reads it: the API and worker always use the SQLite
            repositories.  The value only records what a config was
            written for.
        database_url: Async SQLAlchemy URL for the DB mode.  The sync
            URL used by Alembic and the CLI importer is derived in
            :mod:`ccat.db.engine`.
        artifact_root: Private server-side directory holding generated
            artifacts (plan §6.3); paths are registered relative to it
            and downloads are contained within it.
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["workbook", "db"] = "db"
    database_url: str = "sqlite+aiosqlite:///./output/ccat.sqlite3"
    artifact_root: str = "output/artifacts"


class ApiSpec(BaseModel):
    """Web API server settings (refactor §5).

    Attributes:
        host: Bind address of the FastAPI server.
        port: Bind port of the FastAPI server.
        auth_mode: ``dev`` enables the no-password bootstrap accounts and
            the no-login auto identity (loopback development only);
            ``otp`` logs in by email one-time code; ``oidc`` defers to
            the real identity adapter.
        session_secret_env: Environment variable holding the cookie
            session signing secret.
        session_ttl_hours: Server-side session lifetime in hours.
        dev_users: No-password bootstrap usernames created in dev mode.
        cookie_secure: Force the session cookie's Secure flag; ``None``
            keeps the default (on whenever auth mode is not ``dev``).
        otp_sender_email: From address of the sign-in code email.
        otp_code_ttl_minutes: Sign-in code lifetime in minutes.
        otp_max_attempts: Wrong-code attempts allowed per code.
        remember_days: Session lifetime behind "remember me".
    """

    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = 8650
    # Deployment lane name surfaced to the SPA (`GET /api/v1/environment`)
    # so a dev deployment can warn its users; never used for behaviour.
    environment: str = "production"
    auth_mode: Literal["dev", "oidc", "otp"] = "dev"
    session_secret_env: str = "CCAT_SESSION_SECRET"
    session_ttl_hours: int = 12
    dev_users: tuple[str, ...] = ("cmendres", "lmboswell")
    cookie_secure: bool | None = None
    otp_sender_email: str = "coppercountryangeltree@gmail.com"
    otp_code_ttl_minutes: int = 10
    otp_max_attempts: int = 5
    remember_days: int = 30

    @field_validator("port")
    @classmethod
    def _check_port(cls, value: int) -> int:
        """Require a bindable TCP port."""
        if not 1 <= value <= 65535:
            raise ValueError("api.port must be between 1 and 65535")
        return value

    @field_validator("session_ttl_hours")
    @classmethod
    def _check_ttl(cls, value: int) -> int:
        """Require a positive session lifetime."""
        if value <= 0:
            raise ValueError("api.session_ttl_hours must be positive")
        return value

    @field_validator(
        "otp_code_ttl_minutes", "otp_max_attempts", "remember_days"
    )
    @classmethod
    def _check_positive_otp(cls, value: int) -> int:
        """Require positive one-time-code settings."""
        if value <= 0:
            raise ValueError("api otp settings must be positive")
        return value


class WorkerSpec(BaseModel):
    """Durable-job worker settings (refactor §6, decision D7).

    Attributes:
        poll_interval_seconds: Delay between job-table polls when idle.
        heartbeat_seconds: Worker heartbeat cadence on running jobs.
        lease_seconds: Job lease duration before recovery may reclaim.
        max_attempts: Default per-job attempt ceiling.
        progress_throttle_seconds: Minimum delay between persisted
            progress updates (zero disables throttling).
    """

    model_config = ConfigDict(extra="forbid")

    poll_interval_seconds: float = 2.0
    heartbeat_seconds: float = 30.0
    lease_seconds: float = 120.0
    max_attempts: int = 3
    progress_throttle_seconds: float = 1.0

    @field_validator(
        "poll_interval_seconds", "heartbeat_seconds", "lease_seconds"
    )
    @classmethod
    def _check_positive(cls, value: float) -> float:
        """Require a positive interval."""
        if value <= 0:
            raise ValueError("worker intervals must be positive")
        return value

    @field_validator("max_attempts")
    @classmethod
    def _check_attempts(cls, value: int) -> int:
        """Require a positive attempt ceiling."""
        if value <= 0:
            raise ValueError("worker.max_attempts must be positive")
        return value

    @field_validator("progress_throttle_seconds")
    @classmethod
    def _check_throttle(cls, value: float) -> float:
        """Require a non-negative throttle."""
        if value < 0:
            raise ValueError("worker.progress_throttle_seconds must be >= 0")
        return value


class Config(BaseModel):
    """Root configuration model for one pipeline run.

    Attributes:
        season: Season identifier.
        xmas_date: Christmas date, used to compute ``age_at_xmas``.
        excel_file: Deprecated. Path of the legacy Excel workbook.  The
            live store is the database; this path only reaches the
            workbook-era commands (``ccat acquire``/``screen``/``match``/
            ``generate``, ``ccat audit-migrate``) and the import/export
            commands.  Kept until the database-to-Excel export replaces
            the legacy path.
        zite: Zite table references.
        tables: Column schema per table.
        vocabularies: Allowed values per vocabulary.
        location_groups: Location groups for matching.
    """

    model_config = ConfigDict(extra="forbid")

    season: str
    xmas_date: str
    excel_file: str = ""
    zite: ZiteSpec
    tables: dict[str, TableSpec]
    vocabularies: dict[str, list[str]]
    location_groups: dict[str, list[str]]
    ai_screening: AIScreeningSpec
    screening: ScreeningSpec = ScreeningSpec()
    email_check: EmailCheckSpec = EmailCheckSpec()
    address_check: AddressCheckSpec = AddressCheckSpec()
    phone_check: PhoneCheckSpec = PhoneCheckSpec()
    clarify: ClarifySpec
    matchmaking: MatchmakingSpec
    info_sheet: InfoSheetSpec
    report: ReportSpec = ReportSpec()
    sponsor_packets: SponsorPacketSpec = SponsorPacketSpec()
    dispatch: DispatchSpec = DispatchSpec()
    generate: GenerateSpec = GenerateSpec()
    storage: StorageSpec = StorageSpec()
    api: ApiSpec = ApiSpec()
    worker: WorkerSpec = WorkerSpec()
    log_file: str
    match_report_csv: str

    @field_validator("xmas_date")
    @classmethod
    def _check_xmas_date(cls, value: str) -> str:
        """Require the documented MM/DD/YYYY format."""
        try:
            datetime.strptime(value, "%m/%d/%Y")
        except ValueError as error:
            raise ValueError(
                f"xmas_date must be MM/DD/YYYY, got {value!r}"
            ) from error
        return value

    @model_validator(mode="after")
    def _check_tables_and_vocabs(self) -> "Config":
        """Validate table set and enum vocabulary references."""
        for name in TABLE_NAMES:
            if name not in self.tables:
                raise ValueError(f"missing tables.{name} section")
        for table_name, table in self.tables.items():
            for key, spec in table.columns.items():
                if spec.type == "enum":
                    if spec.values is None:
                        raise ValueError(
                            f"tables.{table_name}.columns.{key}: enum column"
                            " requires values"
                        )
                    if isinstance(spec.values, str) and spec.values not in (
                        self.vocabularies
                    ):
                        raise ValueError(
                            f"tables.{table_name}.columns.{key}: unknown"
                            f" vocabulary {spec.values!r}"
                        )
        return self

    @property
    def xmas(self) -> date:
        """The configured Christmas date as a ``date``."""
        return datetime.strptime(self.xmas_date, "%m/%d/%Y").date()

    def enum_values(self, table_name: str, column_key: str) -> list[str]:
        """Resolve the allowed values for one enum column.

        Args:
            table_name: Table containing the column.
            column_key: The lower snake_case column key.

        Returns:
            The exact vocabulary labels allowed for the column.

        Raises:
            ConfigError: If the column is not an enum column.
        """
        spec = self.tables[table_name].columns[column_key]
        if spec.type != "enum" or spec.values is None:
            raise ConfigError(
                f"{table_name}.{column_key} is not an enum column"
            )
        if isinstance(spec.values, str):
            return self.vocabularies[spec.values]
        return spec.values


def load_config_data(path: str | Path) -> dict[str, Any]:
    """Read the raw configuration mapping without validating it.

    Args:
        path: Path to the JSON configuration file.

    Returns:
        The parsed mapping.

    Raises:
        ConfigError: If the file is missing, unparseable, or does not
            hold a JSON object.
    """
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"config file not found: {path}")
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as error:
        raise ConfigError(
            f"config file is not valid JSON: {path}: {error}"
        ) from error
    if not isinstance(data, dict):
        raise ConfigError(f"config file must hold a JSON object: {path}")
    return data


def _seed_config_path() -> Path:
    """Return the JSON file that seeds the settings row.

    Returns:
        ``CCAT_CONFIG`` when set, else the bundled season config.
    """
    return Path(os.environ.get("CCAT_CONFIG") or DEFAULT_CONFIG_PATH)


def settings_from_db() -> bool:
    """Whether a path-less load uses the database settings row.

    ``CCAT_SETTINGS_FROM=file`` is the explicit opt-out; otherwise a
    set ``CCAT_DATABASE_URL`` selects the row (the Docker image and
    compose always carry a DSN and ``CCAT_CONFIG``).  No DSN keeps the
    seed-file behavior for local runs and tests.
    """
    source = os.environ.get("CCAT_SETTINGS_FROM", "").strip().lower()
    if source == "file":
        return False
    return bool(os.environ.get("CCAT_DATABASE_URL"))


def _settings_database_url() -> str:
    """Resolve the database URL used to read or write the settings row.

    Returns:
        ``CCAT_DATABASE_URL`` when set, else the seed file's
        ``storage.database_url``, else the model default.
    """
    url = os.environ.get("CCAT_DATABASE_URL")
    if url:
        return url
    data = load_config_data(_seed_config_path())
    storage = data.get("storage")
    if isinstance(storage, dict) and storage.get("database_url"):
        return str(storage["database_url"])
    return StorageSpec().database_url


def _read_db_settings() -> "SettingsSnapshot | None":
    """Read the settings row, tolerating a missing database or table.

    Returns:
        The snapshot, or None when the row cannot be read.
    """
    from ccat.services.settings import read_settings

    return read_settings(_settings_database_url())


def _db_config_data() -> dict[str, Any] | None:
    """Return the stored settings tree, or None when it is absent/empty.

    An empty row must never brick boot; callers fall back to the seed
    file instead.
    """
    snapshot = _read_db_settings()
    if snapshot is None or not snapshot.value:
        return None
    return dict(snapshot.value)


def _config_data(path: str | Path | None) -> dict[str, Any]:
    """Read the raw configuration tree from the selected source.

    Args:
        path: Explicit JSON file path; None selects the settings row
            when the environment asks for database mode, else the seed
            file.

    Returns:
        The parsed mapping.

    Raises:
        ConfigError: When the source is missing, unparseable, or does
            not hold a JSON object.
    """
    if path is None:
        if settings_from_db():
            data = _db_config_data()
            if data is not None:
                return data
        path = _seed_config_path()
    return load_config_data(path)


def _merge(model: Any, file: Any, dropped: list[str], path: str = "") -> Any:
    """Overlay a file's values onto the model's default tree.

    Args:
        model: The model's default value for this node.
        file: The file's value for this node.
        dropped: Collects the dotted paths of file keys the model does
            not know.
        path: Dotted path of this node (for the dropped list).

    Returns:
        The merged value.
    """
    if not isinstance(model, dict):
        return file
    source = file if isinstance(file, dict) else {}
    merged: dict[str, Any] = {}
    for key, value in model.items():
        child = f"{path}.{key}" if path else key
        if key in source:
            merged[key] = _merge(value, source[key], dropped, child)
        elif isinstance(value, dict):
            merged[key] = _merge(value, {}, dropped, child)
        elif value is not None:
            merged[key] = value
    for key in source:
        if key not in model:
            dropped.append(f"{path}.{key}" if path else key)
    return merged


def effective_config(
    path: str | Path | None, fallback: Config
) -> tuple[dict[str, Any], list[str]]:
    """Return the effective configuration tree of one settings source.

    The source's own values always win; settings it does not mention
    are filled in from the model, so every known setting is visible and
    editable.  A source that no longer validates falls back to the
    running configuration's defaults, which lets an admin repair a
    broken tree through the settings UI.

    Args:
        path: Path to a JSON configuration file, or None to read the
            database settings row (seed file when the row is absent).
        fallback: The running configuration, used for the defaults when
            the source itself does not validate.

    Returns:
        The merged tree and the dotted paths of the known source keys
        the contract does not know (they are not part of the merged
        tree).
    """
    data = _config_data(path)
    try:
        cfg = Config(**data)
    except ValidationError:
        cfg = fallback
    dropped: list[str] = []
    merged = _merge(cfg.model_dump(mode="json"), data, dropped)
    for key in DEPRECATED_CONFIG_KEYS:
        if key not in data:
            merged.pop(key, None)
    return merged, dropped


def save_config(
    path: str | Path | None,
    data: Mapping[str, Any],
    *,
    seen_version: int | None = None,
    updated_by: str = "system",
) -> Config:
    """Validate a configuration mapping and store it.

    With an explicit ``path`` the write stays atomic-file based (temp
    file in the same directory, then rename).  With ``path=None`` the
    validated tree guarded-upserts the ``'current'`` settings row and
    appends one ``settings_history`` row in the same transaction; a
    missing ``CCAT_DATABASE_URL`` (or ``CCAT_SETTINGS_FROM=file``) is a
    ``ConfigError``, because there is no file to fall back to.

    Args:
        path: Path to a JSON configuration file, or None for the
            settings row.
        data: The complete configuration mapping.
        seen_version: The ``row_version`` the editor loaded; required
            in database mode.  A mismatch or a missing row raises
            :class:`ccat.db.settings.StaleSettingsError`.
        updated_by: Attribution identity of a database save.

    Returns:
        The validated configuration.

    Raises:
        ConfigError: When the data violates the configuration contract
            or the destination cannot be written.
        StaleSettingsError: When a database save is stale.
    """
    try:
        cfg = Config(**dict(data))
    except ValidationError as error:
        errors = [
            {
                "path": ".".join(str(part) for part in item["loc"]),
                "message": item["msg"],
            }
            for item in error.errors()
        ]
        summary = "; ".join(
            f"{item['path']}: {item['message']}" for item in errors
        )
        raise ConfigError(
            f"invalid configuration: {summary}", errors
        ) from error
    if path is None and settings_from_db():
        from sqlalchemy.exc import SQLAlchemyError

        from ccat.db.settings import StaleSettingsError
        from ccat.services.settings import write_settings

        try:
            write_settings(
                _settings_database_url(),
                dict(data),
                seen_version=(seen_version if seen_version is not None else -1),
                updated_by=updated_by,
            )
        except StaleSettingsError:
            raise
        except SQLAlchemyError as error:
            raise ConfigError(
                f"settings row is not writable: {error}"
            ) from error
        return _apply_env_overrides(cfg)
    if path is None:
        raise ConfigError(
            "no database is configured: set CCAT_DATABASE_URL to save"
            " the settings row"
        )
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            temp = Path(handle.name)
        temp.replace(target)
    except OSError as error:
        raise ConfigError(
            f"config file is not writable: {target}: {error}"
        ) from error
    return _apply_env_overrides(cfg)


def _apply_env_overrides(cfg: Config) -> Config:
    """Apply environment overrides to one built config.

    Keep deployment-specific values in the environment, not in the JSON
    file that lives on the config volume; the environment wins wherever a
    ``Config`` is materialized (fresh load *and* Settings-tab save, so a
    save can never swap the running app back to the file's DSN).

    - ``CCAT_DATABASE_URL`` overrides ``storage.database_url``.
    - ``CCAT_DISPATCH_ENABLED`` (when set to 1/true/yes/on) overrides
      ``dispatch.enabled``.  A dev lane must not send real sponsor mail:
      the override lets one env editor flip sending off without a second
      config file.
    - ``CCAT_ENVIRONMENT`` overrides ``api.environment`` (the lane name
      the SPA warns about; empty leaves the config value).

    A containerized process (``CCAT_CONFIG`` set, as the image and
    compose always do) must not fall back to the SQLite default when the
    environment carries no DSN: that writes a throwaway database inside
    the container.  Local and test loads keep the default.

    Raises:
        ConfigError: When a containerized config resolves to no URL.
    """
    database_url = os.environ.get("CCAT_DATABASE_URL")
    if database_url:
        cfg.storage.database_url = database_url
    elif os.environ.get("CCAT_CONFIG"):
        raise ConfigError(
            "no database URL: set CCAT_DATABASE_URL — the containerized"
            " config file carries no DSN"
        )
    dispatch_enabled = os.environ.get("CCAT_DISPATCH_ENABLED")
    # The compose file always defines the variable (empty default), so an
    # empty value must mean "no override", not "disable" — prod relies on
    # the DB settings row while dev sets an explicit false.
    if dispatch_enabled is not None and dispatch_enabled.strip():
        cfg.dispatch.enabled = dispatch_enabled.strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
    lane = os.environ.get("CCAT_ENVIRONMENT")
    if lane and lane.strip():
        cfg.api.environment = lane.strip()
    return cfg


def load_config(path: str | Path | None = None) -> Config:
    """Load and validate the pipeline configuration.

    An explicit path always reads that JSON file (the CLI's ``--config``
    override and every existing call site).  Without a path, database
    mode reads the ``'current'`` settings row whenever
    ``CCAT_DATABASE_URL`` is set and ``CCAT_SETTINGS_FROM`` is not
    ``file``; a missing or unreadable row falls back to the seed file
    named by ``CCAT_CONFIG`` (or the bundled default), so an empty
    settings table never bricks boot.  Without a DSN the seed file is
    used, keeping local runs and tests on the JSON file.

    Args:
        path: Path to the JSON configuration file, or None to select
            the source from the environment.

    Returns:
        The validated :class:`Config`; ``CCAT_DATABASE_URL``, when set,
        overrides ``storage.database_url``.

    Raises:
        ConfigError: If the source is missing, unparseable, or violates
            the configuration contract.
    """
    if path is None:
        if settings_from_db():
            data = _db_config_data()
            if data is not None:
                try:
                    cfg = Config(**data)
                except ValueError as error:
                    raise ConfigError(
                        f"invalid configuration in the settings row: {error}"
                    ) from error
                return _apply_env_overrides(cfg)
        path = _seed_config_path()
    path = Path(path)
    data = load_config_data(path)
    try:
        cfg = Config(**data)
    except ValueError as error:
        raise ConfigError(
            f"invalid configuration in {path}: {error}"
        ) from error
    # CCAT_DATABASE_URL wins over storage.database_url.
    return _apply_env_overrides(cfg)
