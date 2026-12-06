"""Dispatch reads through the storage seam (S3 mode, local backend).

The dispatch zip and packet-attachment reads batch their downloads into
caller-owned scratch instead of the cloudpathlib cache (plan §2.3); these
tests execute those paths with ``cloudpathlib.local`` and no network.
"""

import asyncio
import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any, cast

import pytest
from cloudpathlib.local import LocalS3Client
from conftest import load_test_cfg

from ccat import storage
from ccat.config import Config, StorageSpec
from ccat.services import db_dispatch
from ccat.storage import ArtifactPath


class _FakeRepo:
    """Repository double serving prebuilt artifact rows."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        """Keep the rows for ``artifact_rows``.

        Args:
            rows: The artifact rows to return.
        """
        self._rows = rows

    async def artifact_rows(self) -> list[dict[str, Any]]:
        """Return the prebuilt rows.

        Returns:
            The artifact rows.
        """
        return self._rows


@pytest.fixture
def s3_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Config, ArtifactPath]:
    """Build an S3-mode config and bucket root on the local backend."""
    local_root = tmp_path / "artifacts"
    local_root.mkdir()
    cfg = load_test_cfg(
        storage=StorageSpec(
            mode="db",
            database_url="sqlite+aiosqlite:///:memory:",
            artifact_root=str(local_root),
        )
    )
    monkeypatch.setenv("CCAT_S3_BUCKET", "ccat2026")
    monkeypatch.setenv("CCAT_S3_PREFIX", "dev")
    monkeypatch.setattr(
        storage,
        "_client",
        cast("Any", LocalS3Client(local_storage_dir=tmp_path / "bucket")),
    )
    return cfg, storage.artifact_root()


def _put(root: ArtifactPath, key: str, data: bytes) -> None:
    """Write one object straight into the bucket root.

    Args:
        root: The bucket root.
        key: The root-relative key.
        data: The object bytes.
    """
    target = root / key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _sheet(
    row_id: int, key: str, filename: str, sponsor_id: int
) -> dict[str, Any]:
    """Build one child-sheet artifact row.

    Args:
        row_id: The artifact id.
        key: The stored root-relative key.
        filename: The download filename.
        sponsor_id: The owning sponsor.

    Returns:
        The artifact row.
    """
    return {
        "id": row_id,
        "kind": "child_sheet",
        "path": key,
        "filename": filename,
        "meta": {"sponsor_id": sponsor_id},
    }


def test_build_sheets_zip_downloads_from_bucket(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """The zip is built from bucket objects in both sponsor scopes."""
    cfg, root = s3_store
    _put(root, "child_sheets/loc/AT1.pdf", b"one")
    _put(root, "child_sheets/loc/AT2.pdf", b"two")
    rows = [
        _sheet(1, "child_sheets/loc/AT1.pdf", "AT1.pdf", 1),
        _sheet(2, "child_sheets/loc/AT2.pdf", "AT2.pdf", 2),
    ]
    repo = cast("Any", _FakeRepo(rows))

    payload, name = asyncio.run(db_dispatch.build_sheets_zip(repo, cfg, None))
    assert name == "child_info_sheets_2026.zip"
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert archive.namelist() == ["AT1.pdf", "AT2.pdf"]
        assert archive.read("AT1.pdf") == b"one"

    scoped, scoped_name = asyncio.run(
        db_dispatch.build_sheets_zip(repo, cfg, 1)
    )
    assert scoped_name == "child_info_sheets_2026_sponsor1.zip"
    with zipfile.ZipFile(io.BytesIO(scoped)) as archive:
        assert archive.namelist() == ["AT1.pdf"]


def test_build_sheets_zip_handles_duplicate_filenames(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """Same-named sheets get distinct zip members and scratch slots."""
    cfg, root = s3_store
    _put(root, "child_sheets/a/AT1.pdf", b"first")
    _put(root, "child_sheets/b/AT1.pdf", b"second")
    rows = [
        _sheet(1, "child_sheets/a/AT1.pdf", "AT1.pdf", 1),
        _sheet(2, "child_sheets/b/AT1.pdf", "AT1.pdf", 2),
    ]

    payload, _name = asyncio.run(
        db_dispatch.build_sheets_zip(cast("Any", _FakeRepo(rows)), cfg, None)
    )
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert archive.namelist() == ["2_AT1.pdf", "AT1.pdf"]
        assert archive.read("AT1.pdf") == b"first"
        assert archive.read("2_AT1.pdf") == b"second"


def test_build_sheets_zip_skips_missing_object(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """A row whose object is absent is skipped, not fatal."""
    cfg, root = s3_store
    _put(root, "child_sheets/loc/AT1.pdf", b"one")
    rows = [
        _sheet(1, "child_sheets/loc/AT1.pdf", "AT1.pdf", 1),
        _sheet(2, "child_sheets/loc/AT9.pdf", "AT9.pdf", 1),
    ]

    payload, _name = asyncio.run(
        db_dispatch.build_sheets_zip(cast("Any", _FakeRepo(rows)), cfg, None)
    )
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert archive.namelist() == ["AT1.pdf"]


def test_read_manifest_from_bucket(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """The manifest reads through storage; a missing one is None."""
    cfg, root = s3_store
    manifest = {"sponsor_id": 7, "subject": "hi"}
    _put(
        root,
        "sponsor_packets/7/manifest.json",
        json.dumps(manifest).encode("utf-8"),
    )
    assert db_dispatch.read_manifest(cfg, 7) == manifest
    assert db_dispatch.read_manifest(cfg, 8) is None


def test_read_attachments_downloads_from_bucket(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """Packet files are fetched into scratch, hashed, and returned."""
    cfg, root = s3_store
    packet = b"%PDF-1.4 packet"
    instructions = b"%PDF-1.4 instructions"
    _put(root, "sponsor_packets/7/Packet.pdf", packet)
    _put(root, "sponsor_packets/7/Instructions.pdf", instructions)
    manifest = {
        "sponsor_id": 7,
        "items": [
            {"role": "email_html", "filename": "email.html"},
            {
                "role": "packet_pdf",
                "filename": "Packet.pdf",
                "sha256": hashlib.sha256(packet).hexdigest(),
            },
            {
                "role": "instructions_pdf",
                "filename": "Instructions.pdf",
                "sha256": hashlib.sha256(instructions).hexdigest(),
            },
        ],
    }

    attachments = asyncio.run(db_dispatch._read_attachments(cfg, manifest))

    assert [
        (role, item.filename, item.payload) for role, item in attachments
    ] == [
        ("packet_pdf", "Packet.pdf", packet),
        ("instructions_pdf", "Instructions.pdf", instructions),
    ]


def test_read_attachments_rejects_changed_object(
    s3_store: tuple[Config, ArtifactPath],
) -> None:
    """A hash mismatch is a dispatch conflict, not a silent send."""
    cfg, root = s3_store
    _put(root, "sponsor_packets/7/Packet.pdf", b"%PDF-1.4 packet")
    manifest = {
        "sponsor_id": 7,
        "items": [
            {
                "role": "packet_pdf",
                "filename": "Packet.pdf",
                "sha256": "deadbeef",
            }
        ],
    }

    with pytest.raises(db_dispatch.DispatchError) as caught:
        asyncio.run(db_dispatch._read_attachments(cfg, manifest))

    assert caught.value.code == db_dispatch.CONFLICT
    assert caught.value.context["blocker"] == "packet_changed"
