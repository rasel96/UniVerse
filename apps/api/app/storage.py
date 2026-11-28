"""
Pluggable file storage supporting 3 zero-friction backends:

  * ``local``    — Local filesystem (default for local dev under ``uploads/``)
  * ``postgres`` — Stores binary blobs in ``stored_files`` inside Neon/PostgreSQL
                   so uploads survive Render Free restarts with 0 extra accounts
  * ``s3``       — Cloudflare R2, Supabase Storage S3, Backblaze B2, or AWS S3
                   (via lazily-imported ``boto3``, with fast presigned downloads)
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from app.config import UPLOAD_ROOT, settings
from app.db import get_pool

_SAFE_KEY = re.compile(r"^[0-9a-fA-F-]{36}/[A-Za-z0-9._-]{1,80}$")


class StorageError(Exception):
    pass


def _validate_key(key: str) -> str:
    if not _SAFE_KEY.match(key):
        raise StorageError(f"Invalid storage key: {key!r}")
    return key


class LocalStorage:
    """Filesystem storage for local development."""

    def __init__(self, root: Path = UPLOAD_ROOT) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        _validate_key(key)
        target = (self.root / key).resolve()
        if self.root.resolve() not in target.parents:
            raise StorageError("Path traversal detected")
        return target

    def save(self, key: str, data: bytes) -> str:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return key

    def read(self, key: str) -> bytes:
        target = self._resolve(key)
        if not target.exists():
            raise StorageError("File not found")
        return target.read_bytes()

    def path(self, key: str) -> Path:
        target = self._resolve(key)
        if not target.exists():
            raise StorageError("File not found")
        return target

    def delete(self, key: str) -> None:
        target = self._resolve(key)
        if target.exists():
            target.unlink()

    def exists(self, key: str) -> bool:
        try:
            return self._resolve(key).exists()
        except StorageError:
            return False


class CloudAwareStorage:
    """
    Unified storage facade dispatching to ``local``, ``postgres``, or ``s3``
    based on ``settings.storage_backend``.
    """

    def __init__(self, *, namespace: str, local_root: Path) -> None:
        self.namespace = namespace
        self._local = LocalStorage(root=local_root)
        self._s3_client: Any = None

    @property
    def backend(self) -> str:
        return (settings.storage_backend or "local").strip().lower()

    def _s3_key(self, key: str) -> str:
        _validate_key(key)
        prefix = (settings.s3_prefix or "").strip("/")
        parts = [p for p in (prefix, self.namespace, key) if p]
        return "/".join(parts)

    def _get_s3(self):
        if self._s3_client is not None:
            return self._s3_client
        try:
            import boto3  # type: ignore
            from botocore.config import Config  # type: ignore
        except ImportError as exc:
            raise StorageError(
                "STORAGE_BACKEND=s3 requires boto3. Install requirements-prod.txt."
            ) from exc

        if not settings.s3_bucket or not settings.s3_access_key_id or not settings.s3_secret_access_key:
            raise StorageError(
                "STORAGE_BACKEND=s3 requires S3_BUCKET, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY."
            )

        kwargs: dict[str, Any] = {
            "service_name": "s3",
            "region_name": settings.s3_region or "auto",
            "aws_access_key_id": settings.s3_access_key_id,
            "aws_secret_access_key": settings.s3_secret_access_key,
            "config": Config(signature_version="s3v4"),
        }
        if settings.s3_endpoint_url:
            kwargs["endpoint_url"] = settings.s3_endpoint_url
        self._s3_client = boto3.client(**kwargs)
        return self._s3_client

    # --- Sync passthroughs (for local dev & existing unit tests) ------------

    def save(self, key: str, data: bytes) -> str:
        return self._local.save(key, data)

    def read(self, key: str) -> bytes:
        return self._local.read(key)

    def path(self, key: str) -> Path:
        return self._local.path(key)

    def delete(self, key: str) -> None:
        self._local.delete(key)

    def exists(self, key: str) -> bool:
        return self._local.exists(key)

    # --- Async cloud-aware interface ----------------------------------------

    async def asave(self, key: str, data: bytes) -> str:
        _validate_key(key)
        mode = self.backend
        if mode == "postgres":
            pool = get_pool()
            await pool.execute(
                """
                INSERT INTO stored_files (namespace, storage_key, content, size_bytes)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (namespace, storage_key) DO UPDATE
                SET content = EXCLUDED.content,
                    size_bytes = EXCLUDED.size_bytes
                """,
                self.namespace,
                key,
                data,
                len(data),
            )
            return key
        if mode == "s3":
            s3_key = self._s3_key(key)

            def _put() -> None:
                self._get_s3().put_object(
                    Bucket=settings.s3_bucket, Key=s3_key, Body=data
                )

            try:
                await asyncio.to_thread(_put)
            except StorageError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise StorageError(f"S3 upload failed: {exc}") from exc
            return key
        return await asyncio.to_thread(self._local.save, key, data)

    async def aread(self, key: str) -> bytes:
        _validate_key(key)
        mode = self.backend
        if mode == "postgres":
            pool = get_pool()
            data = await pool.fetchval(
                "SELECT content FROM stored_files WHERE namespace = $1 AND storage_key = $2",
                self.namespace,
                key,
            )
            if data is None:
                raise StorageError("File not found")
            return bytes(data)
        if mode == "s3":
            s3_key = self._s3_key(key)

            def _get() -> bytes:
                obj = self._get_s3().get_object(Bucket=settings.s3_bucket, Key=s3_key)
                return obj["Body"].read()

            try:
                return await asyncio.to_thread(_get)
            except StorageError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise StorageError(f"S3 read failed: {exc}") from exc
        return await asyncio.to_thread(self._local.read, key)

    async def adelete(self, key: str) -> None:
        _validate_key(key)
        mode = self.backend
        if mode == "postgres":
            pool = get_pool()
            await pool.execute(
                "DELETE FROM stored_files WHERE namespace = $1 AND storage_key = $2",
                self.namespace,
                key,
            )
            return
        if mode == "s3":
            s3_key = self._s3_key(key)

            def _del() -> None:
                self._get_s3().delete_object(Bucket=settings.s3_bucket, Key=s3_key)

            try:
                await asyncio.to_thread(_del)
            except Exception:  # noqa: BLE001
                pass
            return
        await asyncio.to_thread(self._local.delete, key)

    async def apresigned_url(
        self,
        key: str,
        *,
        expires_in: int = 300,
        filename: str | None = None,
        media_type: str | None = None,
        inline: bool = True,
    ) -> str | None:
        """Return a fast CDN/edge presigned URL when using S3/R2; None for local/postgres."""
        if self.backend != "s3":
            return None
        s3_key = self._s3_key(key)
        params: dict[str, Any] = {"Bucket": settings.s3_bucket, "Key": s3_key}
        if media_type:
            params["ResponseContentType"] = media_type
        if filename:
            disp = "inline" if inline else "attachment"
            safe = filename.replace('"', "")
            params["ResponseContentDisposition"] = f'{disp}; filename="{safe}"'

        def _sign() -> str:
            return str(
                self._get_s3().generate_presigned_url(
                    "get_object", Params=params, ExpiresIn=expires_in
                )
            )

        try:
            return await asyncio.to_thread(_sign)
        except Exception:  # noqa: BLE001
            return None


storage = CloudAwareStorage(namespace="documents", local_root=UPLOAD_ROOT)
dm_storage = CloudAwareStorage(namespace="dm", local_root=UPLOAD_ROOT / "dm")
