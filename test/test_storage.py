"""Storage seam tests: local mode and S3 mode on the local backend.

Every test runs twice — once as plain ``pathlib`` (the real zero-behavior-
change claim) and once as S3 mode backed by ``cloudpathlib.local`` so the
cloud code paths execute with no network and no credentials.  All files
live under ``tmp_path``.
"""

import asyncio
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, cast

import pytest
from cloudpathlib.local import LocalS3Client

from ccat import storage
from ccat.config import StorageSpec, load_config
from ccat.db import artifacts
from ccat.storage import BatchError


class _Store(NamedTuple):
    """One parameterized storage environment."""

    root: Any
    s3: bool
    local_root: Path
    cfg: Any


class _FakeRepo:
    """Minimal repository double recording artifact rows."""

    def __init__(self) -> None:
        """Start with no rows."""
        self.rows: dict[int, dict[str, Any]] = {}

    async def register_artifact(
        self,
        kind: str,
        path: str,
        filename: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        actor: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> int:
        """Record one artifact row and return its id."""
        artifact_id = len(self.rows) + 1
        self.rows[artifact_id] = {
            "id": artifact_id,
            "kind": kind,
            "path": path,
            "filename": filename,
            "content_type": content_type,
            "size_bytes": size_bytes,
            "sha256": sha256,
            "created_by": actor or "system",
            "meta": dict(meta) if meta else None,
        }
        return artifact_id

    async def artifact(self, artifact_id: int) -> dict[str, Any] | None:
        """Return one recorded row."""
        return self.rows.get(artifact_id)


@pytest.fixture(params=["local", "s3"])
def store(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> _Store:
    """Build a local-mode or S3-mode (local backend) store."""
    local_root = tmp_path / "artifacts"
    local_root.mkdir()
    seed = load_config(
        Path(__file__).resolve().parent.parent / "config" / "ccat_2026.json"
    )
    cfg = seed.model_copy(
        update={
            "storage": StorageSpec(
                mode="db",
                database_url="sqlite+aiosqlite:///:memory:",
                artifact_root=str(local_root),
            )
        }
    )
    if request.param == "local":
        monkeypatch.delenv("CCAT_S3_BUCKET", raising=False)
        monkeypatch.setattr(storage, "_client", None)
        return _Store(root=local_root, s3=False, local_root=local_root, cfg=cfg)
    monkeypatch.setenv("CCAT_S3_BUCKET", "ccat2026")
    monkeypatch.setenv("CCAT_S3_PREFIX", "dev")
    client = LocalS3Client(local_storage_dir=tmp_path / "bucket")
    monkeypatch.setattr(storage, "_client", cast("Any", client))
    return _Store(
        root=storage.artifact_root(), s3=True, local_root=local_root, cfg=cfg
    )


def _write(path: Path, data: bytes) -> Path:
    """Write bytes under tmp_path and return the path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_resolve_joins_key_under_root(store: _Store) -> None:
    """Resolve keeps a key under the storage root."""
    resolved = storage.resolve("child_sheet/x.pdf")
    assert str(resolved).endswith("/child_sheet/x.pdf")


def test_scratch_is_outside_artifact_root(store: _Store) -> None:
    """Scratch directories live in the system temp dir and are removed."""
    with storage.scratch() as directory:
        assert directory.is_dir()
        assert not directory.is_relative_to(store.local_root)
    assert not directory.exists()


def test_upload_atomic_records_key_hash_size(
    store: _Store, tmp_path: Path
) -> None:
    """One upload returns the key, digest and size actually stored."""
    data = b"%PDF-1.4 fake sheet" * 100
    local = _write(tmp_path / "sheet.pdf", data)
    dest = store.root / "child_sheet" / "sheet.pdf"
    result = storage.upload_atomic(local, dest)
    assert result.sha256 == hashlib.sha256(data).hexdigest()
    assert result.size == len(data)
    if store.s3:
        assert result.key == "child_sheet/sheet.pdf"
        assert dest.is_file()
    else:
        assert Path(result.key) == dest
        assert dest.read_bytes() == data


def test_register_file_round_trip(store: _Store, tmp_path: Path) -> None:
    """Registering records the relative key, digest and size in both modes."""
    data = b"%PDF-1.4 registered sheet"
    if store.s3:
        # Production S3 callers pass a local staging root whose layout
        # mirrors the key; the S3 root itself is not a Path.
        root = tmp_path / "stage"
        source = _write(root / "child_sheet" / "AT1.pdf", data)
    else:
        root = store.root
        source = _write(tmp_path / "scratch" / "AT1.pdf", data)
    repo = _FakeRepo()
    artifact_id = asyncio.run(
        artifacts.register_file(
            cast("Any", repo), "child_sheet", source, "tester", root=root
        )
    )
    row = repo.rows[artifact_id]
    assert row["path"] == "child_sheet/AT1.pdf"
    assert row["filename"] == "AT1.pdf"
    assert row["sha256"] == hashlib.sha256(data).hexdigest()
    assert row["size_bytes"] == len(data)
    if store.s3:
        assert not source.exists()
        assert (store.root / row["path"]).read_bytes() == data
    else:
        assert not source.exists()
        assert (store.local_root / row["path"]).read_bytes() == data


def test_resolve_download_round_trip(store: _Store, tmp_path: Path) -> None:
    """A registered artifact resolves back to its bytes and metadata."""
    data = b"%PDF-1.4 downloadable"
    if store.s3:
        root = tmp_path / "stage"
        source = _write(root / "child_sheet" / "AT2.pdf", data)
    else:
        root = store.root
        source = _write(tmp_path / "scratch" / "AT2.pdf", data)
    repo = _FakeRepo()
    artifact_id = asyncio.run(
        artifacts.register_file(
            cast("Any", repo), "child_sheet", source, root=root
        )
    )
    path, content_type, filename = asyncio.run(
        artifacts.resolve_download(cast("Any", repo), artifact_id, store.cfg)
    )
    assert path.read_bytes() == data
    assert content_type == "application/pdf"
    assert filename == "AT2.pdf"


@pytest.mark.parametrize(
    "stored",
    ["../escape.pdf", "/etc/passwd", "child/../../escape.pdf"],
)
def test_resolve_download_rejects_traversal(store: _Store, stored: str) -> None:
    """`..` and foreign absolute paths are refused in both modes."""
    repo = _FakeRepo()
    repo.rows[1] = {
        "id": 1,
        "kind": "child_sheet",
        "path": stored,
        "filename": "escape.pdf",
    }
    with pytest.raises(artifacts.ArtifactError):
        asyncio.run(artifacts.resolve_download(cast("Any", repo), 1, store.cfg))


def test_resolve_download_accepts_legacy_absolute_under_root(
    store: _Store,
) -> None:
    """Verbatim absolute rows under the configured root stay resolvable."""
    key = "child_sheet/legacy.pdf"
    absolute = store.local_root / key
    if store.s3:
        (store.root / key).write_bytes(b"legacy")
    else:
        _write(absolute, b"legacy")
    repo = _FakeRepo()
    repo.rows[1] = {
        "id": 1,
        "kind": "child_sheet",
        "path": str(absolute),
        "filename": "legacy.pdf",
    }
    path, _, _ = asyncio.run(
        artifacts.resolve_download(cast("Any", repo), 1, store.cfg)
    )
    assert path.read_bytes() == b"legacy"


def test_download_many_order_and_failure_collection(
    store: _Store, tmp_path: Path
) -> None:
    """Batch downloads keep input order and report all failures together."""
    names = ("b.pdf", "a.pdf", "c.pdf")
    for name in names:
        target = store.root / "child_sheet" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(name.encode())

    paths = [store.root / "child_sheet" / name for name in reversed(names)]
    got = storage.download_many(paths, tmp_path / "out", workers=2)
    assert [path.name for path in got] == ["c.pdf", "a.pdf", "b.pdf"]
    assert [path.read_bytes() for path in got] == [
        b"c.pdf",
        b"a.pdf",
        b"b.pdf",
    ]

    missing = store.root / "child_sheet" / "missing.pdf"
    with pytest.raises(BatchError):
        storage.download_many([paths[0], missing], tmp_path / "out2")


def test_presigned_get_argument_shape(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Presigning carries the bucket, key, filename and expiry."""
    if not store.s3:
        pytest.skip("presigned URLs are S3-only")

    class _Signer:
        """Capture the boto3 presign call."""

        def __init__(self) -> None:
            """Start with no calls."""
            self.operation = ""
            self.params: dict[str, str] = {}
            self.expires = 0

        def generate_presigned_url(
            self,
            operation: str,
            *,
            Params: dict[str, str],  # noqa: N803 - boto3 keyword
            ExpiresIn: int,  # noqa: N803 - boto3 keyword
        ) -> str:
            """Record the request and return a fake URL."""
            self.operation = operation
            self.params = Params
            self.expires = ExpiresIn
            return f"https://signed.test/{Params['Key']}"

    signer = _Signer()
    client = cast("Any", storage._client)
    monkeypatch.setattr(client, "client", signer, raising=False)
    url = storage.presigned_get(
        store.root / "child_sheet" / "sheet.pdf",
        filename="sheet.pdf",
        expires=600,
    )
    assert url == "https://signed.test/dev/child_sheet/sheet.pdf"
    assert signer.operation == "get_object"
    assert signer.params["Bucket"] == "ccat2026"
    assert signer.params["Key"] == "dev/child_sheet/sheet.pdf"
    assert signer.params["ResponseContentDisposition"] == (
        'attachment; filename="sheet.pdf"'
    )
    assert signer.expires == 600

    storage.presigned_get(
        store.root / "child_sheet" / "sheet.pdf",
        filename='AT "1".pdf',
        disposition="inline",
    )
    assert signer.params["ResponseContentDisposition"] == (
        'inline; filename="AT%20%221%22.pdf"'
    )


def test_probe_writes_reads_and_removes_marker(store: _Store) -> None:
    """The readiness probe round-trips its per-process marker object."""
    assert storage.probe() is True
    assert not (store.root / "_health" / f"readyz-probe-{os.getpid()}").exists()


def test_probe_removes_marker_when_read_fails(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read failure still unlinks the marker (no leftover probe object)."""
    marker = store.root / "_health" / f"readyz-probe-{os.getpid()}"

    def _fail(*args: Any, **kwargs: Any) -> str:
        raise OSError("read failed")

    monkeypatch.setattr(type(marker), "read_text", _fail)
    assert storage.probe() is False
    assert not marker.exists()


def test_upload_atomic_wraps_storage_failure(
    store: _Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing upload surfaces as StorageError with its cause kept."""
    if not store.s3:
        pytest.skip("upload_from is S3-only")
    local = _write(tmp_path / "sheet.pdf", b"%PDF-1.4 sheet")
    dest = store.root / "child_sheet" / "sheet.pdf"

    def _fail(*args: Any, **kwargs: Any) -> None:
        raise OSError("bucket unreachable")

    monkeypatch.setattr(type(dest), "upload_from", _fail)
    with pytest.raises(storage.StorageError) as raised:
        storage.upload_atomic(local, dest)
    assert isinstance(raised.value.__cause__, OSError)


def test_resolve_download_wraps_storage_failure(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing HEAD check surfaces as StorageError, not ArtifactError."""
    if not store.s3:
        pytest.skip("the is_file HEAD only runs in S3 mode")
    repo = _FakeRepo()
    repo.rows[1] = {
        "id": 1,
        "kind": "child_sheet",
        "path": "child_sheet/AT1.pdf",
        "filename": "AT1.pdf",
    }

    def _fail(*args: Any, **kwargs: Any) -> bool:
        raise OSError("bucket unreachable")

    monkeypatch.setattr(type(store.root), "is_file", _fail)
    with pytest.raises(storage.StorageError):
        asyncio.run(artifacts.resolve_download(cast("Any", repo), 1, store.cfg))


def test_client_sizes_pool_for_batch_workers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both boto3 clients get a pool sized to twice the batch workers."""
    monkeypatch.setenv("CCAT_S3_BUCKET", "ccat2026")
    monkeypatch.setenv("CCAT_S3_MAX_WORKERS", "3")
    monkeypatch.setattr(storage, "_client", None)
    client = storage.get_client()
    assert client.client.meta.config.max_pool_connections == 6
    assert client.s3.meta.client.meta.config.max_pool_connections == 6


def test_register_file_rejects_foreign_root_in_s3_mode(
    store: _Store, tmp_path: Path
) -> None:
    """A non-local or non-containing root is refused, not flattened (R7)."""
    if not store.s3:
        pytest.skip("the root fallback only exists in the S3 branch")
    source = _write(tmp_path / "scratch" / "AT3.pdf", b"%PDF foreign")
    repo = _FakeRepo()
    foreign = tmp_path / "other-root"
    foreign.mkdir()
    with pytest.raises(artifacts.ArtifactError, match="not a local directory"):
        asyncio.run(
            artifacts.register_file(
                cast("Any", repo), "child_sheet", source, root=foreign
            )
        )
    # A non-local root object (e.g. the S3 root) is refused the same way.
    with pytest.raises(artifacts.ArtifactError, match="not a local directory"):
        asyncio.run(
            artifacts.register_file(
                cast("Any", repo), "child_sheet", source, root=store.root
            )
        )
    assert source.exists()  # nothing was uploaded or deleted


@pytest.mark.integration
@pytest.mark.skipif(
    not os.environ.get("CCAT_S3_BUCKET"),
    reason="needs CCAT_S3_* pointing at a live bucket",
)
def test_real_bucket_round_trip() -> None:
    """Put/get/delete one object against the configured live bucket."""
    key = "_health/pytest-probe.txt"
    with storage.scratch() as directory:
        local = _write(directory / "probe.txt", b"ok")
        dest = storage.resolve(key)
        try:
            result = storage.upload_atomic(local, dest)
            assert result.key == key
            assert dest.read_text(encoding="utf-8") == "ok"
        finally:
            dest.unlink(missing_ok=True)
