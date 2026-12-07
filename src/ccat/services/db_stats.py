"""DB-mode statistics report service (plan §9.6, decision D15).

Runs the legacy :mod:`ccat.stats` report against the DB-era
repositories: the pure calculation and rendering helpers are reused
verbatim; only the row sourcing differs.

- Default mode reads the repo's output-eligible finals (ignore/orphan
  filters via ``eligible_output_rows``); audited status is **not**
  required (legacy behavior).  Raw (``--raw``) mode prepares the repo's
  verbatim raw snapshot ephemerally with
  :func:`ccat.preparation.prepare_rows` — reconciled against the
  existing finals through its ``existing`` parameter, so stable IDs
  stay meaningful (this is *not* identity-independent) — and applies no
  output ignore/orphan filtering and no final assignments (sponsored
  counts are zero; desired-angel counts still use prepared sponsors).
- Timezone (D15): ``report.timezone`` — ``local`` keeps today's
  ``date.today()`` behavior; an IANA key dates the chart horizon, the
  generated date, and the filename via :func:`_report_today`.
- HTML is written first, then the PDF.  A PDF failure keeps the HTML
  and registers the artifacts with explicit partial state
  (``meta.complete=False``) instead of deleting anything (§9.6).
- The matplotlib figure helpers run inside a worker thread
  (``asyncio.to_thread``) so plotting state never touches the loop.

Artifacts are written under the artifact root ``reports/`` and
registered with kind ``stats_report``.
"""

import asyncio
import logging
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import polars as pl
from jinja2 import Environment

from ccat import storage
from ccat import stats as stats_module
from ccat.audit.store import (
    as_bool,
    build_final_frame,
    eligible_output_rows,
)
from ccat.config import Config
from ccat.db.artifacts import artifact_root, register_file
from ccat.preparation import PreparationError, prepare_rows
from ccat.services.db_pipeline import _store
from ccat.services.results import StatsResult
from ccat.stats import StatsError

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_ENTITIES = ("sponsor", "family", "child")


def _report_today(cfg: Config) -> date:
    """Return the report generation day per ``report.timezone`` (D15).

    Args:
        cfg: Pipeline configuration.

    Returns:
        Today's date in the configured zone: server-local
        (``date.today()``) for ``local``, else the IANA-zone date.
    """
    key = cfg.report.timezone
    if key == "local":
        return date.today()
    return datetime.now(ZoneInfo(key)).date()


def _eligible_frame(entity: str, rows: "list[dict[str, Any]]") -> pl.DataFrame:
    """Build one typed frame from the entity's output-eligible rows.

    Args:
        entity: "child", "family", or "sponsor".
        rows: The complete final rows from the repository.

    Returns:
        The eligible population as a typed full-schema frame.
    """
    return build_final_frame(entity, eligible_output_rows(rows, entity))


def _population_frame(
    entity: str, rows: "list[dict[str, Any]]", population: str
) -> pl.DataFrame:
    """Build one typed frame for the requested population.

    "all" keeps ignored rows too (the legacy eligible-output filter
    only applies to the other populations).

    Args:
        entity: "child", "family", or "sponsor".
        rows: The population's final rows.
        population: "valid", "audit", or "all".

    Returns:
        The population as a typed full-schema frame.
    """
    if population == "all":
        return build_final_frame(entity, rows)
    return _eligible_frame(entity, rows)


def _load_enriched(
    cfg: Config,
    finals: "dict[str, list[dict[str, Any]]]",
    raw_rows: "dict[str, list[dict[str, Any]]] | None" = None,
    *,
    raw: bool = False,
    population: str = "valid",
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame, "list[str]"]:
    """Read/prepare the report populations and join them (§9.6).

    Port of the legacy ``_load_enriched`` over repository rows: the
    per-mode sourcing differs (repo finals vs ``prepare_rows`` over the
    raw snapshot reconciled against the finals), the joins/normalization
    are identical.

    Args:
        cfg: Pipeline configuration.
        finals: Complete final rows keyed by entity.
        raw_rows: Verbatim raw rows keyed by entity (raw mode only).
        raw: Prepare the raw rows ephemerally instead of reading
            eligible finals.
        population: "valid" (non-ignored), "audit" (audited-only), or
            "all" (unfiltered); final mode only.

    Returns:
        A tuple of (enriched child frame with normalized
        location/gender columns, family frame with normalized
        location, sponsor frame or an empty stand-in, ordered location
        labels).

    Raises:
        StatsError: When a source is empty/unusable or preparation
            fails.
    """
    if raw:
        try:
            preparation = prepare_rows(raw_rows or {}, cfg, finals)
        except PreparationError as error:
            raise StatsError(str(error)) from error
        child = stats_module.prepared_frame(
            preparation.rows["child"], "child", cfg
        )
        family = stats_module.prepared_frame(
            preparation.rows["family"], "family", cfg
        )
        sponsor = stats_module.prepared_frame(
            preparation.rows["sponsor"], "sponsor", cfg
        )
        child_label = "prepared child rows"
        family_label = "prepared family rows"
        sponsor_label = "prepared sponsor rows"
        prerequisite = "acquire"
    else:
        child = _population_frame("child", finals["child"], population)
        family = _population_frame("family", finals["family"], population)
        sponsor = _population_frame("sponsor", finals["sponsor"], population)
        child_label = "final_child sheet"
        family_label = "final_family sheet"
        sponsor_label = "final_sponsor sheet"
        prerequisite = "audit"
    if child.is_empty():
        raise StatsError(
            f"{child_label}: missing or empty; run `ccat {prerequisite}` first"
        )
    missing = [
        column
        for column in stats_module.CHILD_REQUIRED_COLUMNS
        if column not in child.columns
    ]
    if missing:
        raise StatsError(
            f"{child_label} lacks column(s): {missing};"
            f" run `ccat {prerequisite}` first"
        )
    child = stats_module._coerce_created(
        child, "prepared child" if raw else "final_child"
    )
    if "assigned_sponsor_id" not in child.columns:
        if not raw:
            raise StatsError(
                f"{child_label} lacks column(s): ['assigned_sponsor_id'];"
                " run `ccat audit` first"
            )
        # Ephemeral prepared rows precede matchmaking assignments.
        child = child.with_columns(
            pl.lit(None, dtype=pl.Int64).alias("assigned_sponsor_id")
        )
    family_prerequisite = "acquire" if raw else "match"
    if family.is_empty():
        raise StatsError(
            f"{family_label}: missing or empty;"
            f" run `ccat {family_prerequisite}` first"
        )
    missing_family = [
        column
        for column in stats_module.FAMILY_JOIN_COLUMNS
        if column not in family.columns
    ]
    if missing_family:
        raise StatsError(
            f"{family_label} lacks column(s): {missing_family}; run"
            f" `ccat {family_prerequisite}` first"
        )
    duplicated = family.group_by("family_id").len().filter(pl.col("len") > 1)
    if not duplicated.is_empty():
        logger.warning(
            "%s family_id is not unique; keeping the first row per family: %s",
            family_label,
            duplicated["family_id"].to_list(),
        )
        family = family.unique(subset="family_id", keep="first")
    family = family.with_columns(
        pl.col("gift_pickup_location")
        .fill_null("")
        .map_elements(stats_module._normalize_location, return_dtype=pl.String)
        .alias("gift_pickup_location"),
    )
    enriched = child.join(
        family.select(stats_module.FAMILY_JOIN_COLUMNS),
        on="family_id",
        how="left",
    ).with_columns(
        pl.col("gift_pickup_location")
        .fill_null("")
        .map_elements(stats_module._normalize_location, return_dtype=pl.String)
        .alias("gift_pickup_location"),
        pl.col("gender")
        .fill_null("")
        .map_elements(stats_module._normalize_gender, return_dtype=pl.String)
        .alias("gender_key"),
        pl.col("assigned_sponsor_id").cast(pl.Int64, strict=False),
    )
    enriched = enriched.sort(
        ["created", "zite_record_id"], nulls_last=True, maintain_order=True
    )
    sponsor = stats_module._load_sponsor(sponsor, sponsor_label)
    present = sorted(
        set(enriched["gift_pickup_location"].to_list())
        | set(family["gift_pickup_location"].to_list())
    )
    return enriched, family, sponsor, stats_module._location_order(cfg, present)


def _daily_admissions(
    enriched: pl.DataFrame,
    today: date,
    source: str = "final_child",
) -> "tuple[list[date], dict[str, list[int]]]":
    """Count children added per day per pickup location (§9.6).

    Port of the legacy calculation with the horizon end supplied by the
    caller (:func:`_report_today`) instead of a hardcoded
    ``date.today()``: every calendar day from the earliest child
    ``created`` date through ``today`` inclusive, zero-filled.

    Args:
        enriched: The enriched child frame (``created`` as Datetime).
        today: The report generation day (horizon end).
        source: Child source label used in errors.

    Returns:
        A tuple of (every calendar day on the horizon, mapping of
        location label to a per-day count aligned with that day list).

    Raises:
        StatsError: If no child has a usable ``created`` timestamp.
    """
    stamped = enriched.filter(pl.col("created").is_not_null())
    if stamped.is_empty():
        raise StatsError(
            f"{source}: no usable created timestamps for the daily"
            " admissions chart"
        )
    counts = (
        stamped.with_columns(
            pl.col("created").dt.truncate("1d").alias("day"),
        )
        .group_by(["day", "gift_pickup_location"])
        .len()
    )
    first = stamped.select(pl.col("created").dt.date().min()).item()
    # `created` dates are UTC; a submission made late in the evening in a
    # report timezone behind UTC already carries the next UTC date, so the
    # horizon must extend past `today` or those rows have no column.
    max_day = max(row["day"].date() for row in counts.iter_rows(named=True))
    end = max(today, first, max_day)
    days = [
        first + timedelta(days=offset)
        for offset in range((end - first).days + 1)
    ]
    index = {day: position for position, day in enumerate(days)}
    lookup = {
        (row["day"].date(), row["gift_pickup_location"]): row["len"]
        for row in counts.iter_rows(named=True)
    }
    locations = sorted(set(enriched["gift_pickup_location"].to_list()))
    per_location = {location: [0] * len(days) for location in locations}
    for (day, location), count in lookup.items():
        if location not in per_location:
            per_location[location] = [0] * len(days)
        per_location[location][index[day]] = count
    return days, per_location


#: Sponsor dropoff labels always present in the daily sponsor chart.
_SPONSOR_DROPOFF_LABELS = ("Hancock", "Calumet", "Walmart", "Any Location")

#: Sponsor dropoff spellings mapped to the fixed chart labels.
_SPONSOR_DROPOFF_ALIASES = {
    "hancock": "Hancock",
    "tsa (hancock)": "Hancock",
    "calumet": "Calumet",
    "ccam (calumet)": "Calumet",
    "walmart": "Walmart",
    "any location": "Any Location",
}


def _normalize_dropoff(value: Any) -> str:
    """Coerce one sponsor dropoff cell to a daily-chart label.

    Unlike :func:`ccat.stats._normalize_location`, site-less sponsors
    keep their own ``Any Location`` bucket instead of ``Unknown``.

    Args:
        value: Raw ``dropoff_location`` cell (may be null/blank).

    Returns:
        The fixed label for a known spelling, else the stripped label;
        null/blank is ``Any Location``.
    """
    if value is None:
        return "Any Location"
    text = str(value).strip()
    if not text:
        return "Any Location"
    return _SPONSOR_DROPOFF_ALIASES.get(text.lower(), text)


def _sponsor_daily(sponsor: pl.DataFrame, today: date) -> "dict[str, Any]":
    """Sum requested angels per sponsor dropoff day.

    Every calendar day from the earliest sponsor ``created`` date
    through ``today`` inclusive, zero-filled per dropoff label.

    Args:
        sponsor: The sponsor frame (``create``/``created``,
            ``num_children``, ``dropoff_location``).
        today: The report generation day (horizon end).

    Returns:
        ``{"days": [...], "series": [...]}``, empty when no sponsor has
        a usable ``created`` timestamp.
    """
    stamped = sponsor
    if "created" not in stamped.columns and "create" in stamped.columns:
        stamped = stamped.rename({"create": "created"})
    if "created" not in stamped.columns:
        return {"days": [], "series": []}
    stamped = stats_module._coerce_created(stamped, "sponsor").filter(
        pl.col("created").is_not_null()
    )
    if stamped.is_empty():
        return {"days": [], "series": []}
    totals = (
        stamped.with_columns(
            pl.col("created").dt.truncate("1d").dt.date().alias("day"),
            pl.col("dropoff_location")
            .fill_null("")
            .map_elements(_normalize_dropoff, return_dtype=pl.String)
            .alias("label"),
            pl.col("num_children")
            .cast(pl.Int64, strict=False)
            .fill_null(0)
            .alias("angels"),
        )
        .group_by(["day", "label"])
        .agg(pl.col("angels").sum())
    )
    first = stamped.select(pl.col("created").dt.date().min()).item()
    # See _daily_admissions: UTC dates can land past `today`.
    max_day = max(row["day"] for row in totals.iter_rows(named=True))
    end = max(today, first, max_day)
    days = [
        first + timedelta(days=offset)
        for offset in range((end - first).days + 1)
    ]
    index = {day: position for position, day in enumerate(days)}
    labels = list(_SPONSOR_DROPOFF_LABELS) + sorted(
        set(totals["label"].to_list()) - set(_SPONSOR_DROPOFF_LABELS)
    )
    series = {label: [0] * len(days) for label in labels}
    for row in totals.iter_rows(named=True):
        series[row["label"]][index[row["day"]]] = row["angels"]
    return {
        "days": [day.isoformat() for day in days],
        "series": [
            {"label": label, "counts": counts}
            for label, counts in series.items()
        ],
    }


def _render_html(
    cfg: Config,
    *,
    today: date,
    daily_image: str,
    distribution_image: str,
    table_rows: "list[dict[str, Any]]",
    gender_keys: "list[str]",
    gender_headers: "list[str]",
    families: int,
    sponsors: int,
) -> str:
    """Render the report HTML from the shared template (§9.6, D15).

    Port of the legacy renderer with the generated date supplied by the
    caller (:func:`_report_today`).

    Args:
        cfg: Pipeline configuration.
        today: The report generation day.
        daily_image: Base64 PNG data URI of the admissions chart.
        distribution_image: Base64 PNG data URI of the gender/age
            figure.
        table_rows: Per-location rows plus the totals row.
        gender_keys: Lowercase gender keys (column order).
        gender_headers: Display headers matching ``gender_keys``.
        families: Total family count.
        sponsors: Total sponsors with assigned angels.

    Returns:
        The complete HTML document.
    """
    environment = Environment(autoescape=True)
    template = environment.from_string(stats_module._REPORT_TEMPLATE)
    return template.render(
        title=f"CCAT {cfg.season} Season Report",
        generated_date=today.isoformat(),
        children=sum(
            row["genders"][key]
            for row in table_rows[:-1]
            for key in gender_keys
        ),
        families=families,
        sponsors=sponsors,
        daily_image=daily_image,
        daily_width=stats_module.FIGURE_WIDTH,
        daily_height=stats_module._fit_dimensions(
            daily_image, stats_module.FIGURE_WIDTH
        )[1],
        distribution_image=distribution_image,
        distribution_width=stats_module.FIGURE_WIDTH,
        distribution_height=stats_module._fit_dimensions(
            distribution_image, stats_module.FIGURE_WIDTH
        )[1],
        table_rows=[
            {**row, "total": row["label"] == "All locations"}
            for row in table_rows
        ],
        gender_keys=gender_keys,
        gender_headers=gender_headers,
    )


def _compute(
    cfg: Config,
    enriched: pl.DataFrame,
    family: pl.DataFrame,
    sponsor: pl.DataFrame,
    locations: "list[str]",
    today: date,
    source: str,
) -> str:
    """Run every calculation and render the report HTML (§9.6).

    Runs inside a worker thread: the matplotlib helpers are not
    thread-safe against the event loop (§5.3).

    Args:
        cfg: Pipeline configuration.
        enriched: The enriched child frame.
        family: The family frame (normalized location).
        sponsor: The sponsor frame (or empty stand-in).
        locations: Ordered location labels.
        today: The report generation day.
        source: Child source label used in errors.

    Returns:
        The complete HTML document.

    Raises:
        StatsError: When the sources cannot support the report.
    """
    days, per_location = _daily_admissions(enriched, today, source)
    colors = stats_module._location_colors(locations)
    gender_keys = [
        key
        for key, _header in stats_module.REPORT_GENDERS
        + stats_module.UNSPECIFIED_GENDER
        if enriched.filter(pl.col("gender_key") == key).height
    ]
    headers = dict(
        stats_module.REPORT_GENDERS + stats_module.UNSPECIFIED_GENDER
    )
    gender_headers = [headers[key] for key in gender_keys]
    table_rows = stats_module._location_table(
        enriched, family, sponsor, locations, gender_keys
    )
    gender_counts = {
        headers[key]: enriched.filter(pl.col("gender_key") == key).height
        for key in gender_keys
    }
    age_series = enriched["age_at_xmas"].drop_nulls().cast(pl.Int64)
    age_counts: dict[int, int] = {
        int(age): count
        for age, count in age_series.value_counts()
        .sort("age_at_xmas")
        .iter_rows()
    }
    daily_image = stats_module._daily_figure(days, per_location, colors)
    distribution_image = stats_module._gender_age_figure(
        gender_counts, age_counts
    )
    sponsors_count = enriched["assigned_sponsor_id"].drop_nulls().n_unique()
    return _render_html(
        cfg,
        today=today,
        daily_image=daily_image,
        distribution_image=distribution_image,
        table_rows=table_rows,
        gender_keys=gender_keys,
        gender_headers=gender_headers,
        families=family.height,
        sponsors=sponsors_count,
    )


def _stats_payload(
    enriched: pl.DataFrame,
    family: pl.DataFrame,
    sponsor: pl.DataFrame,
    locations: "list[str]",
    today: date,
    source: str,
    mode: str,
) -> "dict[str, Any]":
    """Compute the report numbers without rendering any figure (§9.6).

    Replicates the calculations in :func:`_compute` (gender columns,
    age counts, per-location table, sponsor totals) plus the chart-only
    per-gender/per-age breakdowns and the daily sponsor admissions
    (:func:`_sponsor_daily`), but skips the matplotlib figures and
    HTML/PDF rendering, so the result can be served as JSON.

    Args:
        enriched: The enriched child frame.
        family: The family frame (normalized location).
        sponsor: The sponsor frame (or empty stand-in).
        locations: Ordered location labels.
        today: The report generation day.
        source: Child source label used in errors.
        mode: "final" or "raw" (the population that was read).

    Returns:
        The payload keys shared with :class:`ccat.api.dto.StatsData`
        except ``available``/``reason``/``season``.

    Raises:
        StatsError: When the sources cannot support the report.
    """
    days, per_location = _daily_admissions(enriched, today, source)
    gender_keys = [
        key
        for key, _header in stats_module.REPORT_GENDERS
        + stats_module.UNSPECIFIED_GENDER
        if enriched.filter(pl.col("gender_key") == key).height
    ]
    headers = dict(
        stats_module.REPORT_GENDERS + stats_module.UNSPECIFIED_GENDER
    )
    table_rows = stats_module._location_table(
        enriched, family, sponsor, locations, gender_keys
    )
    # One column to the right of "Females": the site's total valid
    # children (the audited, non-ignored, non-orphan rows already
    # counted here).
    for row in table_rows:
        row["children"] = sum(row["genders"].values())
    gender_counts = {
        headers[key]: enriched.filter(pl.col("gender_key") == key).height
        for key in gender_keys
    }
    age_series = enriched["age_at_xmas"].drop_nulls().cast(pl.Int64)
    age_counts: dict[int, int] = {
        int(age): count
        for age, count in age_series.value_counts()
        .sort("age_at_xmas")
        .iter_rows()
    }
    location_labels = sorted(set(enriched["gift_pickup_location"].to_list()))
    gender_locations = {
        (row["gender_key"], row["gift_pickup_location"]): row["len"]
        for row in enriched.group_by(["gender_key", "gift_pickup_location"])
        .len()
        .iter_rows(named=True)
    }
    age_genders = {
        (row["age"], row["gender_key"]): row["len"]
        for row in enriched.filter(pl.col("age_at_xmas").is_not_null())
        .select(
            pl.col("age_at_xmas").cast(pl.Int64).alias("age"),
            pl.col("gender_key"),
        )
        .group_by(["age", "gender_key"])
        .len()
        .iter_rows(named=True)
    }
    return {
        "generated": today.isoformat(),
        "mode": mode,
        "children": sum(
            row["genders"][key]
            for row in table_rows[:-1]
            for key in gender_keys
        ),
        "families": family.height,
        "sponsors": enriched["assigned_sponsor_id"].drop_nulls().n_unique(),
        "daily": {
            "days": [day.isoformat() for day in days],
            "series": [
                {"label": location, "counts": counts}
                for location, counts in per_location.items()
            ],
        },
        "sponsor_daily": _sponsor_daily(sponsor, today),
        "genders": [
            {
                "label": label,
                "key": key,
                "count": gender_counts[label],
                "breakdown": {
                    location: gender_locations.get((key, location), 0)
                    for location in location_labels
                },
            }
            for key, label in ((key, headers[key]) for key in gender_keys)
        ],
        "ages": [
            {
                "age": age,
                "count": count,
                "breakdown": {
                    gender_key: age_genders.get((age, gender_key), 0)
                    for gender_key in headers
                },
            }
            for age, count in age_counts.items()
        ],
        "table": table_rows,
    }


def _population_rows(
    finals: "dict[str, list[dict[str, Any]]]",
    population: str,
) -> "dict[str, list[dict[str, Any]]]":
    """Filter final rows per the overview population option.

    Args:
        finals: Complete final rows keyed by entity.
        population: "valid" keeps non-ignored rows, "audit" keeps only
            audited rows, "all" keeps every row.

    Returns:
        The same mapping with the selected population per entity.
    """
    if population == "audit":
        return {
            entity: [row for row in rows if row.get("status") == "audited"]
            for entity, rows in finals.items()
        }
    if population == "all":
        return finals
    return {
        entity: [row for row in rows if not as_bool(row.get("ignore"))]
        for entity, rows in finals.items()
    }


async def stats_data(
    cfg: Config,
    actor: str,
    options: "dict[str, Any]",
    progress: "Callable[..., None]",
) -> "dict[str, Any]":
    """Compute the statistics report as JSON instead of HTML/PDF (§9.6).

    Same source modes as :func:`stats`; final mode filters rows per
    ``population`` ("valid" non-ignored, "audit" audited-only, "all"
    unfiltered).  Only the figures and artifact writing are skipped.

    Args:
        cfg: Pipeline configuration.
        actor: Requesting user/job identity.
        options: ``raw`` (ephemeral prepared mode) and ``population``
            ("valid" non-ignored, "audit" audited-only, "all" unfiltered;
            final mode only).
        progress: Progress reporter.

    Returns:
        The payload keys shared with
        :class:`ccat.api.dto.StatsData` except ``available``/``reason``.

    Raises:
        StatsError: When the sources are unusable.
    """
    raw = bool(options.get("raw"))
    population = str(options.get("population") or "valid")
    async with _store(cfg, actor) as repo:
        raw_data = (
            {table: await repo.raw_rows(table) for table in _ENTITIES}
            if raw
            else None
        )
        finals = {entity: await repo.final_rows(entity) for entity in _ENTITIES}
    if not raw:
        finals = _population_rows(finals, population)
    progress("prepare")
    enriched, family, sponsor, locations = await asyncio.to_thread(
        _load_enriched, cfg, finals, raw_data, raw=raw, population=population
    )
    source = "prepared child rows" if raw else "final_child"
    payload = await asyncio.to_thread(
        _stats_payload,
        enriched,
        family,
        sponsor,
        locations,
        _report_today(cfg),
        source,
        "raw" if raw else "final",
    )
    return {"season": cfg.season, **payload}


async def stats(
    cfg: Config,
    actor: str,
    options: "dict[str, Any]",
    progress: "Callable[..., None]",
    cancel: "Callable[[], None]",
) -> StatsResult:
    """Generate the dated statistics report (HTML and PDF) (§9.6).

    Default mode reads the repo's eligible finals; ``raw`` prepares the
    raw snapshot ephemerally (no persistence, orphans included,
    assignments zero).  HTML is written first and kept on PDF failure,
    with the artifacts registered in an explicit partial state.

    Args:
        cfg: Pipeline configuration.
        actor: Requesting user/job identity.
        options: ``raw`` (ephemeral prepared mode).
        progress: Progress reporter.
        cancel: Cooperative cancel check.

    Returns:
        The typed result; ``pdf_written`` False means the HTML was
        kept as an explicit partial artifact (``meta.complete=False``).

    Raises:
        StatsError: When the sources are unusable.
        JobCancelRequested: When cancellation was requested.
    """
    raw = bool(options.get("raw"))
    async with _store(cfg, actor) as repo:
        raw_data = (
            {table: await repo.raw_rows(table) for table in _ENTITIES}
            if raw
            else None
        )
        finals = {entity: await repo.final_rows(entity) for entity in _ENTITIES}
    progress("prepare")
    enriched, family, sponsor, locations = await asyncio.to_thread(
        _load_enriched, cfg, finals, raw_data, raw=raw
    )
    today = _report_today(cfg)
    source = "prepared child rows" if raw else "final_child"
    html = await asyncio.to_thread(
        _compute, cfg, enriched, family, sponsor, locations, today, source
    )
    cancel()
    progress("render")
    stem = f"{cfg.report.filename_prefix}_{today.isoformat()}"
    html_key = f"reports/{stem}.html"
    pdf_key = f"reports/{stem}.pdf"
    with storage.scratch(prefix="ccat-stats-") as scratch:
        root = scratch if storage.s3_mode() else artifact_root(cfg)
        out_dir = root / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        html_path = out_dir / f"{stem}.html"
        pdf_path = out_dir / f"{stem}.pdf"
        html_path.write_text(html, encoding="utf-8")
        logger.info("wrote report %s", html_path)
        html_ok = True
        pdf_ok = False
        cancel()
        try:
            await asyncio.to_thread(stats_module._render_pdf, html, pdf_path)
            pdf_ok = True
            logger.info("wrote report %s", pdf_path)
        except Exception as error:  # noqa: BLE001 - explicit partial state
            # §9.6: the HTML was written first and stays; the artifacts
            # record the partial state instead of deleting the report.
            logger.error("stats PDF rendering failed; HTML kept: %s", error)
        complete = html_ok and pdf_ok
        async with _store(cfg, actor) as repo:
            await register_file(
                repo,
                "stats_report",
                html_path,
                actor,
                meta={
                    "complete": complete,
                    "mode": "raw" if raw else "final",
                },
                root=root,
            )
            if pdf_ok:
                await register_file(
                    repo,
                    "stats_report",
                    pdf_path,
                    actor,
                    meta={"complete": True},
                    root=root,
                )
    export = storage.s3_mode()
    return StatsResult(
        html_path=str(storage.resolve(html_key)) if export else str(html_path),
        pdf_path=(
            (str(storage.resolve(pdf_key)) if export else str(pdf_path))
            if pdf_ok
            else None
        ),
        html_written=html_ok,
        pdf_written=pdf_ok,
    )


__all__ = ["_report_today", "stats", "stats_data"]
