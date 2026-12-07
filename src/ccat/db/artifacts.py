"""Private artifact storage (plan §6.3, §5.2).

Generated files (match CSVs, PDFs, exports) live under one known root and
are registered in the ``artifacts`` table by root-relative key.  Local mode
keeps the historical behavior — ``cfg.storage.artifact_root`` on disk and a
plain ``pathlib`` path — while S3 mode maps the same keys into
``s3://<bucket>/<prefix>/`` through :mod:`ccat.storage`.  The download
route resolves an artifact id back to a stored file only when the key stays
inside the canonical root (no ``..`` escape, no foreign absolute path) and
serves a safe content type.
"""

import asyncio
import hashlib
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from ccat import storage
from ccat.db.errors import DbStoreError
from ccat.storage import ArtifactPath

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ccat.config import Config
    from ccat.db.repositories import SeasonStoreRepository

#: Filename suffixes served with an explicit content type; everything
#: else downloads as ``application/octet-stream`` (§6.3).
SAFE_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".html": "text/html",
}


class ArtifactError(DbStoreError):
    """An artifact path escapes the canonical root or is unusable."""


def artifact_root(cfg: "Config") -> Path:
    """Return the configured private artifact root directory.

    In S3 mode the storage layer returns the bucket root; the ``Path``
    annotation is a Phase 1 compatibility shim — service callers are ported
    to ``ArtifactPath`` alongside their S3 write/read changes.

    Args:
        cfg: Pipeline configuration (``storage.artifact_root``).

    Returns:
        The root path; not created by this function.
    """
    return cast(
        "Path", storage.artifact_root(local_root=cfg.storage.artifact_root)
    )


def content_type_for(filename: str) -> str:
    """Map one filename to its safe download content type.

    Args:
        filename: The artifact's download filename.

    Returns:
        The MIME type; unknown suffixes fall back to
        ``application/octet-stream``.
    """
    return SAFE_CONTENT_TYPES.get(
        Path(filename).suffix.lower(), "application/octet-stream"
    )


def _sha256(path: Path) -> str:
    """Hash one local file's content.

    Args:
        path: The file to hash.

    Returns:
        The hex sha256 digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def register_file(
    repo: "SeasonStoreRepository",
    kind: str,
    path: Path,
    actor: str | None = None,
    meta: "Mapping[str, Any] | None" = None,
    *,
    root: ArtifactPath | None = None,
) -> int:
    """Register one complete local file as an artifact row (§6.3).

    The file hashes are measured on local bytes.  In local mode the
    historical behavior is unchanged: a file outside ``root`` is moved into
    ``<root>/<kind>/`` first, and the row keeps the root-relative path.  In
    S3 mode the complete local file (normally scratch) is uploaded once to
    its key and then deleted locally; the row is inserted only after the
    upload succeeds.

    Args:
        repo: Season repository used to insert the artifact row.
        kind: Artifact kind (csv_export / child_sheet / ...).
        path: The complete local file, which must exist.
        actor: Creating user/job identity.
        meta: Optional JSON metadata (e.g. the owning run id).
        root: Optional storage root to relocate/upload the file into.

    Returns:
        The new artifact id.

    Raises:
        ArtifactError: When the file does not exist, or S3 mode is given a
            root that is not a local directory containing the file.
        storage.StorageError: When an S3 upload fails.
    """
    source = Path(path)
    if not source.is_file():
        raise ArtifactError(f"artifact file does not exist: {source}")
    stored = source.resolve()
    filename = source.name

    if storage.s3_mode():
        if isinstance(root, Path) and stored.is_relative_to(
            canonical := root.resolve()
        ):
            key = stored.relative_to(canonical).as_posix()
        elif root is not None:
            raise ArtifactError(
                f"cannot place artifact {filename}: root {root!r} is not a"
                " local directory containing the source file"
            )
        else:
            key = (Path(kind) / filename).as_posix()
        result = await asyncio.to_thread(
            storage.upload_atomic, source, storage.resolve(key)
        )
        source.unlink()
        return await repo.register_artifact(
            kind,
            result.key,
            filename,
            content_type_for(filename),
            result.size,
            result.sha256,
            actor,
            meta=dict(meta) if meta else None,
        )

    if root is not None:
        canonical = Path(root).resolve()
        if not stored.is_relative_to(canonical):
            target_dir = canonical / kind
            target_dir.mkdir(parents=True, exist_ok=True)
            moved = target_dir / source.name
            shutil.move(str(stored), str(moved))
            stored = moved.resolve()
        relative = Path(stored).relative_to(canonical)
    else:
        relative = stored
    return await repo.register_artifact(
        kind,
        str(relative),
        filename,
        content_type_for(filename),
        stored.stat().st_size,
        _sha256(stored),
        actor,
        meta=dict(meta) if meta else None,
    )


def _s3_key(stored: str, cfg: "Config", artifact_id: int) -> str:
    """Map one stored artifact path to a safe root-relative key.

    Legacy rows may hold a verbatim absolute path (registered without a
    root).  In S3 mode those map through the configured artifact root when
    they sit under it; anything else is refused rather than guessed at.

    Args:
        stored: The artifact row's ``path`` value.
        cfg: Pipeline configuration supplying the artifact root.
        artifact_id: The artifact id, for error messages.

    Returns:
        The root-relative POSIX key.

    Raises:
        ArtifactError: When the stored path is absolute outside the root,
            or contains a ``..`` segment.
    """
    candidate = Path(stored)
    if candidate.is_absolute():
        canonical = Path(cfg.storage.artifact_root).resolve()
        try:
            candidate = candidate.resolve().relative_to(canonical)
        except ValueError as error:
            raise ArtifactError(
                f"artifact {artifact_id} path is an absolute filesystem"
                " path outside the artifact root"
            ) from error
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ArtifactError(
            f"artifact {artifact_id} path escapes the artifact root"
        )
    return candidate.as_posix()


async def resolve_download(
    repo: "SeasonStoreRepository", artifact_id: int, cfg: "Config"
) -> tuple[ArtifactPath, str, str]:
    """Resolve one artifact id to a contained stored file (§5.2).

    Args:
        repo: Season repository to read the artifact metadata from.
        artifact_id: The artifact id.
        cfg: Pipeline configuration supplying the artifact root.

    Returns:
        A tuple of (stored path, content type, download filename).

    Raises:
        ArtifactError: When the artifact is unknown, its file is missing,
            or the stored path escapes the canonical root (§6.3).
    """
    row = await repo.artifact(artifact_id)
    if row is None:
        raise ArtifactError(f"unknown artifact {artifact_id}")
    stored = str(row.get("path") or "")

    if storage.s3_mode():
        key = _s3_key(stored, cfg, artifact_id)
        root = storage.artifact_root()
        target = storage.resolve(key)
        try:
            target.relative_to(cast("Any", root))
        except ValueError as error:
            raise ArtifactError(
                f"artifact {artifact_id} path escapes the artifact root"
            ) from error
    else:
        root = Path(artifact_root(cfg)).resolve()
        target = (root / stored).resolve()
        if not target.is_relative_to(root):
            raise ArtifactError(
                f"artifact {artifact_id} path escapes the artifact root"
            )

    if not target.is_file():
        raise ArtifactError(f"artifact {artifact_id} file is missing")
    filename = str(row.get("filename") or target.name)
    return target, content_type_for(filename), filename


__all__ = [
    "SAFE_CONTENT_TYPES",
    "ArtifactError",
    "artifact_root",
    "content_type_for",
    "register_file",
    "resolve_download",
]
