import asyncio
import re
from urllib.parse import quote

from botocore.exceptions import ClientError

from app.config import settings


_s3_client = None
_NAMESPACE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")


def current_namespace() -> str:
    namespace = settings.OBJECT_STORAGE_NAMESPACE.strip()
    if not _NAMESPACE_PATTERN.fullmatch(namespace):
        raise RuntimeError("OBJECT_STORAGE_NAMESPACE is missing or invalid")
    return namespace


def object_key(category: str, *parts: object) -> str:
    """Build a key owned by this database generation."""
    if category not in {"audio", "reflection", "result-packages"}:
        raise ValueError("unsupported object-storage category")
    clean_parts = []
    for part in parts:
        value = str(part).strip("/")
        if not value or value in {".", ".."} or "/" in value or "\\" in value:
            raise ValueError("invalid object-key component")
        clean_parts.append(value)
    return "/".join((current_namespace(), category, *clean_parts))


def object_prefix(category: str, *parts: object) -> str:
    return object_key(category, *parts) + "/"


def is_current_object_key(key: str, category: str) -> bool:
    try:
        prefix = f"{current_namespace()}/{category}/"
    except RuntimeError:
        return False
    return bool(key) and key.startswith(prefix)


def is_current_owned_key(key: str) -> bool:
    return any(
        is_current_object_key(key, category)
        for category in ("audio", "reflection", "result-packages")
    )


def _require_current_owned_key(key: str) -> None:
    if not is_current_owned_key(key):
        raise ValueError("object key is outside OBJECT_STORAGE_NAMESPACE")


def _get_client():
    global _s3_client
    if _s3_client is None:
        # Keep the optional storage SDK out of app/test import paths until an
        # object operation is actually requested.
        import boto3
        from botocore.config import Config

        _s3_client = boto3.client(
            "s3",
            endpoint_url=settings.OCI_ENDPOINT_URL,
            aws_access_key_id=settings.OCI_ACCESS_KEY_ID,
            aws_secret_access_key=settings.OCI_SECRET_ACCESS_KEY,
            region_name=settings.OCI_REGION,
            # boto3>=1.36 adds CRC checksums to every upload by default, which
            # S3-compatible stores such as OCI may reject. Keep the pre-1.36
            # behaviour: send checksums only when an operation requires them.
            config=Config(
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
    return _s3_client


def upload_file(
    key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    *,
    cache_control: str | None = None,
    content_disposition: str | None = None,
) -> str:
    """
    Upload bytes to OCI Object Storage.
    Returns the object key.
    """
    _require_current_owned_key(key)
    client = _get_client()
    params = dict(
        Bucket=settings.OCI_BUCKET_NAME,
        Key=key,
        Body=data,
        ContentType=content_type,
    )
    if cache_control:
        params["CacheControl"] = cache_control
    if content_disposition:
        params["ContentDisposition"] = content_disposition
    client.put_object(**params)
    return key


def generate_presigned_url(
    key: str,
    expiration: int = 300,
    *,
    download_filename: str | None = None,
    inline_filename: str | None = None,
    response_content_type: str | None = None,
) -> str:
    """
    Generate a pre-signed URL for temporary access to a private object.
    """
    _require_current_owned_key(key)
    client = _get_client()
    try:
        params = {"Bucket": settings.OCI_BUCKET_NAME, "Key": key}
        if download_filename:
            safe_filename = download_filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
            params["ResponseContentDisposition"] = (
                f"attachment; filename*=UTF-8''{quote(safe_filename)}"
            )
        elif inline_filename:
            safe_filename = inline_filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
            params["ResponseContentDisposition"] = f"inline; filename*=UTF-8''{quote(safe_filename)}"
            params["ResponseCacheControl"] = "private, no-store"
        if response_content_type:
            params["ResponseContentType"] = response_content_type
        url = client.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expiration,
        )
        return url
    except ClientError as e:
        raise RuntimeError(f"Could not generate presigned URL: {e}") from e


def download_file(key: str) -> bytes:
    """
    Download and return bytes for an object.
    """
    _require_current_owned_key(key)
    client = _get_client()
    response = client.get_object(Bucket=settings.OCI_BUCKET_NAME, Key=key)
    return response["Body"].read()


def object_size(key: str) -> int:
    """Return the trusted storage-side object length without downloading it."""
    _require_current_owned_key(key)
    response = _get_client().head_object(Bucket=settings.OCI_BUCKET_NAME, Key=key)
    size = int(response.get("ContentLength", -1))
    if size < 0:
        raise RuntimeError("Object Storage did not return a valid ContentLength")
    return size


def object_exists(key: str) -> bool:
    _require_current_owned_key(key)
    try:
        _get_client().head_object(Bucket=settings.OCI_BUCKET_NAME, Key=key)
        return True
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise


def delete_file(key: str) -> None:
    """Delete a private object by key."""
    _require_current_owned_key(key)
    _get_client().delete_object(Bucket=settings.OCI_BUCKET_NAME, Key=key)


def list_objects_with_prefix(prefix: str) -> list:
    """
    List all object keys under a prefix.
    """
    _require_current_owned_key(prefix)
    client = _get_client()
    paginator = client.get_paginator("list_objects_v2")
    keys = []
    for page in paginator.paginate(Bucket=settings.OCI_BUCKET_NAME, Prefix=prefix):
        for obj in page.get("Contents", []):
            keys.append(obj["Key"])
    return keys


async def upload_file_async(
    key: str,
    data: bytes,
    content_type: str = "application/octet-stream",
    **kwargs,
) -> str:
    return await asyncio.to_thread(upload_file, key, data, content_type, **kwargs)


async def delete_file_async(key: str) -> None:
    await asyncio.to_thread(delete_file, key)
