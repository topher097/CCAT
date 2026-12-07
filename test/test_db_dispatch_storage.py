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


def test_read_attachments_maps_vanished_download_to_conflict(
    s3_store: tuple[Config, ArtifactPath],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An object vanishing between the check and the download is a 409."""
    cfg, root = s3_store
    packet = b"%PDF-1.4 packet"
    _put(root, "sponsor_packets/7/Packet.pdf", packet)
    manifest = {
        "sponsor_id": 7,
        "items": [
            {
                "role": "packet_pdf",
                "filename": "Packet.pdf",
                "sha256": hashlib.sha256(packet).hexdigest(),
            }
        ],
    }

    def fail(
        paths: list[ArtifactPath], dest_dir: Path, *, workers: int | None = None
    ) -> list[Path]:
        raise storage.BatchError([(paths[0], FileNotFoundError("gone"))])

    monkeypatch.setattr(storage, "download_many", fail)

    with pytest.raises(db_dispatch.DispatchError) as caught:
        asyncio.run(db_dispatch._read_attachments(cfg, manifest))

    assert caught.value.code == db_dispatch.CONFLICT
    assert caught.value.context["blocker"] == "packet_changed"


def test_build_sheets_zip_maps_vanished_download_to_conflict(
    s3_store: tuple[Config, ArtifactPath],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sheet vanishing between the check and the download is a 409."""
    cfg, root = s3_store
    _put(root, "child_sheets/loc/AT1.pdf", b"one")
    rows = [_sheet(1, "child_sheets/loc/AT1.pdf", "AT1.pdf", 1)]

    def fail(
        paths: list[ArtifactPath], dest_dir: Path, *, workers: int | None = None
    ) -> list[Path]:
        raise storage.BatchError([(paths[0], FileNotFoundError("gone"))])

    monkeypatch.setattr(storage, "download_many", fail)

    with pytest.raises(db_dispatch.DispatchError) as caught:
        asyncio.run(
            db_dispatch.build_sheets_zip(
                cast("Any", _FakeRepo(rows)), cfg, None
            )
        )

    assert caught.value.code == db_dispatch.CONFLICT
    assert caught.value.context["blocker"] == "packet_changed"


def _child(sponsor_id: int, angel_id: str) -> dict[str, Any]:
    """Build one assigned child row.

    Args:
        sponsor_id: The sponsor the child is placed with.
        angel_id: The child's angel id.

    Returns:
        The child row.
    """
    return {
        "zite_record_id": f"z{angel_id}",
        "family_id": 1,
        "assigned_sponsor_id": sponsor_id,
        "angel_id": angel_id,
        "generated_info_sheet": True,
        "ignore": False,
    }


def _sponsor(sponsor_id: int) -> dict[str, Any]:
    """Build one sponsor row.

    Args:
        sponsor_id: The sponsor's key.

    Returns:
        The sponsor row.
    """
    return {
        "sponsor_id": sponsor_id,
        "email": f"sponsor{sponsor_id}@example.com",
        "num_children": 1,
        "ignore": False,
    }


def _manifest(sponsor_id: int, angel_id: str) -> dict[str, Any]:
    """Build a manifest matching one assigned child.

    Args:
        sponsor_id: The sponsor's key.
        angel_id: The child's angel id.

    Returns:
        The manifest payload.
    """
    return {
        "sponsor_id": sponsor_id,
        "build_id": "build",
        "children": [{"child_id": f"z{angel_id}", "angel_id": angel_id}],
        "items": [],
    }


class _ListRepo:
    """Repository double for ``list_rows``."""

    def __init__(
        self,
        children: list[dict[str, Any]],
        sponsors: list[dict[str, Any]],
    ) -> None:
        """Keep the child and sponsor stores.

        Args:
            children: The eligible child rows.
            sponsors: The eligible sponsor rows.
        """
        self._children = children
        self._sponsors = sponsors

    async def final_rows(self, entity: str) -> list[dict[str, Any]]:
        """Return one final store.

        Args:
            entity: ``child``, ``family`` or ``sponsor``.

        Returns:
            The store's rows.
        """
        stores = {
            "child": self._children,
            "family": [],
            "sponsor": self._sponsors,
        }
        return stores[entity]

    async def artifact_rows(self) -> list[dict[str, Any]]:
        """Return no packet artifacts.

        Returns:
            An empty artifact list.
        """
        return []

    async def sponsor_draft(self, sponsor_id: int) -> None:
        """Return no draft.

        Args:
            sponsor_id: The sponsor's key.

        Returns:
            None.
        """
        return None

    async def sponsor_send_attempts(
        self, sponsor_id: int, limit: int
    ) -> list[dict[str, Any]]:
        """Return no send attempts.

        Args:
            sponsor_id: The sponsor's key.
            limit: The maximum attempts to return.

        Returns:
            An empty attempt list.
        """
        return []


def test_list_rows_uses_one_listing_for_manifests(
    s3_store: tuple[Config, ArtifactPath],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two manifests are found with one listing; a missing one is marked."""
    cfg, root = s3_store
    _put(
        root,
        "sponsor_packets/1/manifest.json",
        json.dumps(_manifest(1, "A1")).encode("utf-8"),
    )
    _put(
        root,
        "sponsor_packets/2/manifest.json",
        json.dumps(_manifest(2, "A2")).encode("utf-8"),
    )
    calls: list[str] = []
    original = LocalS3Client._list_dir

    def counting(
        self: LocalS3Client,
        cloud_path: Any,
        recursive: bool = False,
    ) -> Any:
        calls.append(str(cloud_path))
        return original(self, cloud_path, recursive)

    monkeypatch.setattr(LocalS3Client, "_list_dir", counting)
    repo = cast(
        "Any",
        _ListRepo(
            [_child(1, "A1"), _child(2, "A2"), _child(3, "A3")],
            [_sponsor(1), _sponsor(2), _sponsor(3)],
        ),
    )

    view = asyncio.run(db_dispatch.list_rows(repo, cfg))

    assert {
        row["sponsor_id"]: row["packet_status"] for row in view["rows"]
    } == {1: "ready", 2: "ready", 3: "missing"}
    assert len(calls) == 1


def test_list_rows_uses_read_manifest_in_local_mode(
    s3_store: tuple[Config, ArtifactPath],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local mode keeps the per-sponsor manifest read."""
    cfg, _root = s3_store
    monkeypatch.delenv("CCAT_S3_BUCKET")
    calls: list[int] = []

    def fake_read_manifest(
        config: Config, sponsor_id: int
    ) -> dict[str, Any] | None:
        calls.append(sponsor_id)
        return _manifest(sponsor_id, f"A{sponsor_id}")

    monkeypatch.setattr(db_dispatch, "read_manifest", fake_read_manifest)
    repo = cast(
        "Any",
        _ListRepo(
            [_child(1, "A1"), _child(2, "A2")],
            [_sponsor(1), _sponsor(2)],
        ),
    )

    view = asyncio.run(db_dispatch.list_rows(repo, cfg))

    assert calls == [1, 2]
    assert all(row["packet_status"] == "ready" for row in view["rows"])
