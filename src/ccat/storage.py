"""S3-backed artifact storage via cloudpathlib (plan §2–§3).

S3 mode is on iff ``CCAT_S3_BUCKET`` is set; otherwise the same API serves
plain local paths so tests and local dev need no credentials.  Local mode
never touches cloudpathlib, keeping today's pathlib semantics exact.

Every generated file the web backend stores or serves goes through this
module.  Nothing else in the codebase imports boto3 or cloudpathlib.
"""

import hashlib
import os
import shutil
import tempfile
import threading
from collections.abc import Generator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple, cast

from cloudpathlib import S3Client, S3Path

#: A stored artifact: plain local path in local mode, cloud path in S3 mode.
type ArtifactPath = Path | S3Path

#: One mebibyte, for the multipart transfer thresholds.
MB = 1024 * 1024

_DEFAULT_WORKERS = 8
_DEFAULT_REGION = "us-east-1"


class StorageError(Exception):
    """A storage operation failed."""


class BatchError(StorageError):
    """One or more jobs in a batch failed after all others finished.

    Attributes:
        failures: The failed (target, exception) pairs, in job order.
    """

    def __init__(
        self, failures: list[tuple[ArtifactPath, BaseException]]
    ) -> None:
        """Store the collected failures.

        Args:
            failures: The failed (target, exception) pairs.
        """
        self.failures = failures
        targets = ", ".join(str(target) for target, _ in failures)
        super().__init__(f"{len(failures)} storage job(s) failed: {targets}")


class UploadResult(NamedTuple):
    """What one upload recorded: the root-relative key, digest and size."""

    key: str
    sha256: str
    size: int


_client_lock = threading.Lock()
_client: S3Client | None = None


def _env(name: str) -> str:
    """Read one environment variable, trimmed; empty means unset.

    Args:
        name: The variable name.

    Returns:
        The stripped value, or an empty string.
    """
    return os.environ.get(name, "").strip()


def s3_mode() -> bool:
    """Whether S3 storage is configured.

    Returns:
        True when ``CCAT_S3_BUCKET`` is set.
    """
    return bool(_env("CCAT_S3_BUCKET"))


def _bucket() -> str:
    """Return the configured bucket name.

    Returns:
        The ``CCAT_S3_BUCKET`` value.
    """
    bucket = _env("CCAT_S3_BUCKET")
    if not bucket:
        raise StorageError("CCAT_S3_BUCKET is not set")
    return bucket


def _prefix() -> str:
    """Return the lane prefix without surrounding slashes.

    Returns:
        The ``CCAT_S3_PREFIX`` value, e.g. ``prod``; may be empty.
    """
    return _env("CCAT_S3_PREFIX").strip("/")


def _build_client() -> S3Client:
    """Build the one S3 client from environment configuration.

    boto3 sessions are not thread-safe to create, so this runs only inside
    the :func:`get_client` lock.  The resulting client is safe to share.

    Returns:
        The configured client, registered as cloudpathlib's default.
    """
    import boto3
    from boto3.s3.transfer import TransferConfig

    session = boto3.Session(
        aws_access_key_id=_env("CCAT_S3_ACCESS_KEY_ID") or None,
        aws_secret_access_key=_env("CCAT_S3_SECRET_ACCESS_KEY") or None,
        region_name=_env("CCAT_S3_REGION") or _DEFAULT_REGION,
    )
    client = S3Client(
        boto3_session=session,
        endpoint_url=_env("CCAT_S3_ENDPOINT") or None,
        boto3_transfer_config=TransferConfig(
            multipart_threshold=8 * MB,
            multipart_chunksize=8 * MB,
            use_threads=True,
            max_concurrency=10,
        ),
    )
    client.set_as_default_client()
    return client


def get_client() -> S3Client:
    """Return the process-wide S3 client, building it once.

    Returns:
        The shared client.
    """
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = _build_client()
    return _client


def _local_root(local_root: str | Path | None = None) -> Path:
    """Resolve the configured local artifact root.

    Args:
        local_root: Explicit root, or None to read the configuration.

    Returns:
        The resolved root directory.
    """
    if local_root is None:
        from ccat.config import load_config

        local_root = load_config().storage.artifact_root
    return Path(local_root).resolve()


def artifact_root(*, local_root: str | Path | None = None) -> ArtifactPath:
    """Return the artifact storage root.

    In S3 mode this is ``s3://<bucket>/<prefix>/``; the configured local
    root is then unused.  In local mode it is the configured directory.

    Args:
        local_root: Local-mode root override; defaults to the configuration.

    Returns:
        The root path.
    """
    if not s3_mode():
        return _local_root(local_root)
    base = f"s3://{_bucket()}/"
    prefix = _prefix()
    return get_client().CloudPath(f"{base}{prefix}/" if prefix else base)


def to_key(
    abs_path: Path | str, *, local_root: str | Path | None = None
) -> str:
    """Map a configured path to its root-relative bucket key (plan §2.1).

    Any path under the configured artifact root maps to the same
    root-relative key; artifact rows store exactly that key.

    Args:
        abs_path: An absolute path under the artifact root.
        local_root: Local-mode root override; defaults to the configuration.

    Returns:
        The root-relative POSIX key.

    Raises:
        StorageError: When the path is not under the artifact root.
    """
    root = _local_root(local_root)
    try:
        return Path(abs_path).resolve().relative_to(root).as_posix()
    except ValueError as error:
        raise StorageError(
            f"{abs_path} is not under the artifact root {root}"
        ) from error


def resolve(rel: str, *, local_root: str | Path | None = None) -> ArtifactPath:
    """Resolve a root-relative key to a storage path.

    Args:
        rel: The root-relative key (or a root-absolute path in local mode).
        local_root: Local-mode root override; defaults to the configuration.

    Returns:
        The resolved artifact path.
    """
    return artifact_root(local_root=local_root) / rel


@contextmanager
def scratch(prefix: str = "ccat-") -> Generator[Path]:
    """Yield a local scratch directory outside the artifact root.

    Args:
        prefix: Directory-name prefix.

    Yields:
        A freshly created temporary directory, removed on exit.
    """
    directory = Path(tempfile.mkdtemp(prefix=prefix, dir=tempfile.gettempdir()))
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _sha256(path: Path) -> str:
    """Hash one local file.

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


def _relative_key(dest: ArtifactPath) -> str:
    """Return the root-relative key of an upload destination.

    Args:
        dest: The destination path.

    Returns:
        The root-relative POSIX key.
    """
    if isinstance(dest, Path):
        return dest.as_posix()
    return dest.relative_to(cast("S3Path", artifact_root())).as_posix()


def upload_atomic(local: Path, dest: ArtifactPath) -> UploadResult:
    """Publish one complete local file at ``dest`` atomically (plan §3.3).

    The digest and size are measured on the local bytes before publishing,
    so the destination never holds a partial file and the returned values
    describe exactly what was stored.

    Args:
        local: The complete local file (usually in a scratch directory).
        dest: The final destination key/path.

    Returns:
        The root-relative key, sha256 digest and byte size.
    """
    digest = _sha256(local)
    size = local.stat().st_size
    if isinstance(dest, Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        temporary = dest.with_name(f".{dest.name}.tmp")
        shutil.copyfile(local, temporary)
        os.replace(temporary, dest)
        return UploadResult(dest.as_posix(), digest, size)
    dest.upload_from(str(local), force_overwrite_to_cloud=True)
    return UploadResult(_relative_key(dest), digest, size)


def _max_workers(workers: int | None) -> int:
    """Return the batch pool size.

    Args:
        workers: Explicit size, or None to use ``CCAT_S3_MAX_WORKERS``.

    Returns:
        A positive worker count.
    """
    if workers is not None:
        return max(1, workers)
    raw = _env("CCAT_S3_MAX_WORKERS")
    try:
        return max(1, int(raw)) if raw else _DEFAULT_WORKERS
    except ValueError:
        return _DEFAULT_WORKERS


def _raise_failures(
    failures: list[tuple[ArtifactPath, BaseException]],
) -> None:
    """Raise the combined batch error when any job failed.

    Args:
        failures: The collected failures.

    Raises:
        BatchError: When the list is non-empty.
    """
    if failures:
        raise BatchError(failures)


def upload_many(
    jobs: Sequence[tuple[Path, ArtifactPath]], *, workers: int | None = None
) -> list[UploadResult]:
    """Upload several files concurrently, preserving input order.

    Args:
        jobs: (local file, destination) pairs.
        workers: Pool size; defaults to ``CCAT_S3_MAX_WORKERS`` (8).

    Returns:
        One result per job, in input order.

    Raises:
        BatchError: When any job failed, after all jobs finish.
    """
    results: list[UploadResult] = []
    failures: list[tuple[ArtifactPath, BaseException]] = []
    with ThreadPoolExecutor(max_workers=_max_workers(workers)) as pool:
        futures = [
            (dest, pool.submit(upload_atomic, local, dest))
            for local, dest in jobs
        ]
        for dest, future in futures:
            try:
                results.append(future.result())
            except BaseException as error:  # noqa: BLE001 - collected
                failures.append((dest, error))
    _raise_failures(failures)
    return results


def download_many(
    paths: Sequence[ArtifactPath],
    dest_dir: Path,
    *,
    workers: int | None = None,
) -> list[Path]:
    """Download several artifacts into a caller-owned directory.

    Bypasses cloudpathlib's shared cache, which races on concurrent reads
    of the same key (plan §2.3).

    Args:
        paths: The artifacts to fetch.
        dest_dir: Directory to download into; created when missing.
        workers: Pool size; defaults to ``CCAT_S3_MAX_WORKERS`` (8).

    Returns:
        One local path per input, in input order.

    Raises:
        BatchError: When any job failed, after all jobs finish.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)

    def fetch(path: ArtifactPath) -> Path:
        target = dest_dir / path.name
        if isinstance(path, Path):
            shutil.copyfile(path, target)
        else:
            path.download_to(str(target))
        return target

    results: list[Path] = []
    failures: list[tuple[ArtifactPath, BaseException]] = []
    with ThreadPoolExecutor(max_workers=_max_workers(workers)) as pool:
        futures = [(path, pool.submit(fetch, path)) for path in paths]
        for path, future in futures:
            try:
                results.append(future.result())
            except BaseException as error:  # noqa: BLE001 - collected
                failures.append((path, error))
    _raise_failures(failures)
    return results


def stream(path: ArtifactPath) -> Iterator[bytes]:
    """Yield an artifact's bytes without the cloudpathlib cache.

    Args:
        path: The artifact to stream.

    Yields:
        The file's bytes in chunks.
    """
    if isinstance(path, Path):
        with path.open("rb") as handle:
            yield from iter(lambda: handle.read(65536), b"")
        return
    boto_client = getattr(path.client, "client", None)
    if boto_client is None:  # local test backend has no boto3 client
        with path.open("rb") as handle:
            yield from iter(lambda: handle.read(65536), b"")
        return
    response = boto_client.get_object(Bucket=path.bucket, Key=path.key)
    body = response["Body"]
    try:
        yield from iter(lambda: body.read(65536), b"")
    finally:
        body.close()


def presigned_get(
    path: ArtifactPath, *, filename: str, expires: int = 3600
) -> str:
    """Mint a time-limited download URL for one artifact (plan §3.5).

    Args:
        path: The S3 artifact to sign.
        filename: Download filename carried in the content disposition.
        expires: URL lifetime in seconds.

    Returns:
        The presigned GET URL.

    Raises:
        StorageError: For a local path or a client without boto3.
    """
    if isinstance(path, Path):
        raise StorageError("presigned_get requires an S3 artifact path")
    boto_client = getattr(path.client, "client", None)
    if boto_client is None:
        raise StorageError("storage client does not support presigning")
    return boto_client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": path.bucket,
            "Key": path.key,
            "ResponseContentDisposition": (
                f'attachment; filename="{filename}"'
            ),
        },
        ExpiresIn=expires,
    )


def probe() -> bool:
    """Check that artifact storage is reachable and writable.

    HeadBucket plus a PUT/GET/DELETE of ``_health/readyz-probe`` (plan
    §5.11).  Never raises; a failed deploy gate is what the caller needs.

    Returns:
        True when every step succeeded.
    """
    try:
        if s3_mode():
            boto_client = getattr(get_client(), "client", None)
            if boto_client is not None:
                boto_client.head_bucket(Bucket=_bucket())
        target = artifact_root() / "_health" / "readyz-probe"
        if isinstance(target, Path):
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("ok", encoding="utf-8")
        ok = target.read_text(encoding="utf-8") == "ok"
        target.unlink(missing_ok=True)
        return ok
    except Exception:  # noqa: BLE001 - probe reports, never raises
        return False


__all__ = [
    "ArtifactPath",
    "BatchError",
    "StorageError",
    "UploadResult",
    "artifact_root",
    "download_many",
    "get_client",
    "presigned_get",
    "probe",
    "resolve",
    "s3_mode",
    "scratch",
    "stream",
    "to_key",
    "upload_atomic",
    "upload_many",
]
