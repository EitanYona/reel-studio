"""Files in an S3-compatible bucket (AWS S3, Cloudflare R2, Garage, SeaweedFS, MinIO).

Keys are the same relative POSIX paths LocalStorage takes, stored under an optional prefix.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

import boto3
from boto3.exceptions import S3UploadFailedError
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionError as BotoConnectionError,
    HTTPClientError,
    NoCredentialsError,
    PartialCredentialsError,
)

from studio.contracts import ProviderError

_NOT_FOUND = {"404", "NoSuchKey", "NotFound"}
_AUTH = {"403", "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch",
         "InvalidToken", "ExpiredToken", "AuthorizationHeaderMalformed", "Forbidden"}
_RETRYABLE = {"429", "SlowDown", "RequestTimeout", "InternalError", "ServiceUnavailable",
              "RequestTimeTooSkewed"}


def _s(conf: dict[str, Any], key: str) -> str:
    return str(conf.get(key) or "").strip()


def make_config(addressing_style: str = "path") -> Config:
    # boto3 >= 1.36 adds CRC32 checksums to every upload and validates them on download by
    # default. Cloudflare R2, Garage, SeaweedFS and older MinIO reject or mishandle those
    # headers ("not implemented" / signature errors), so only send checksums when an operation
    # requires them. Path-style addressing works everywhere; virtual-host style needs DNS per
    # bucket, which self-hosted servers usually lack.
    return Config(
        signature_version="s3v4",
        s3={"addressing_style": addressing_style or "path"},
        retries={"max_attempts": 5, "mode": "standard"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
    )


class S3Storage:
    def __init__(self, conf: dict[str, Any], client: Any = None):
        self.endpoint = _s(conf, "endpoint")
        self.bucket = _s(conf, "bucket")
        if not self.bucket:
            raise ProviderError("storage.s3.bucket is empty: set S3_BUCKET", retryable=False)
        self.region = _s(conf, "region") or ("auto" if self.endpoint else "us-east-1")
        prefix = _s(conf, "prefix").strip("/")
        self.prefix = f"{prefix}/" if prefix else ""
        if client is None:
            kwargs: dict[str, Any] = {"region_name": self.region,
                                      "config": make_config(_s(conf, "addressing_style") or "path")}
            if self.endpoint:
                kwargs["endpoint_url"] = self.endpoint
            key_id, secret = _s(conf, "access_key_id"), _s(conf, "secret_access_key")
            if key_id and secret:   # otherwise boto3's default chain (env, ~/.aws, instance role)
                kwargs["aws_access_key_id"] = key_id
                kwargs["aws_secret_access_key"] = secret
            client = boto3.client("s3", **kwargs)
        self.client = client

    def _key(self, key: str) -> str:
        p = PurePosixPath(key)
        if not key or p.is_absolute() or "\\" in key or ".." in p.parts:
            raise ValueError(f"bad storage key {key!r}: must be a relative path without '..'")
        return self.prefix + p.as_posix()

    def _where(self) -> str:
        return f"s3 bucket '{self.bucket}' at {self.endpoint or 'AWS ' + self.region}"

    def _error(self, exc: Exception, what: str) -> ProviderError:
        """Translate a boto error. Messages carry codes and names only, never credentials."""
        if isinstance(exc, S3UploadFailedError) and isinstance(exc.__context__, ClientError):
            exc = exc.__context__
        if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
            return ProviderError(f"{what}: no S3 credentials (set S3_ACCESS_KEY_ID and "
                                 "S3_SECRET_ACCESS_KEY)", retryable=False)
        if isinstance(exc, (BotoConnectionError, HTTPClientError)):
            return ProviderError(f"{what}: cannot reach {self.endpoint or 'AWS S3'} "
                                 f"({type(exc).__name__})", retryable=True)
        if isinstance(exc, ClientError):
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 0)
            if code == "NoSuchBucket":
                return ProviderError(f"{what}: bucket '{self.bucket}' does not exist", retryable=False)
            if code in _AUTH:
                return ProviderError(f"{what}: access denied ({code}); check the S3 key and its "
                                     f"permissions on bucket '{self.bucket}'", retryable=False)
            retry = code in _RETRYABLE or status >= 500
            return ProviderError(f"{what}: S3 error {code or status}", retryable=retry)
        return ProviderError(f"{what}: {type(exc).__name__}", retryable=True)

    def put(self, key: str, local_path: Path) -> None:
        k = self._key(key)
        try:
            self.client.upload_file(str(local_path), self.bucket, k)
        except (BotoCoreError, ClientError, S3UploadFailedError) as exc:
            raise self._error(exc, f"put {k}") from None

    def get(self, key: str, local_path: Path) -> None:
        k = self._key(key)
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            self.client.download_file(self.bucket, k, str(local_path))
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code", "")) in _NOT_FOUND:
                raise FileNotFoundError(f"no such storage key: {key}") from None
            raise self._error(exc, f"get {k}") from None
        except BotoCoreError as exc:
            raise self._error(exc, f"get {k}") from None

    def exists(self, key: str) -> bool:
        k = self._key(key)
        try:
            self.client.head_object(Bucket=self.bucket, Key=k)
            return True
        except ClientError as exc:
            if str(exc.response.get("Error", {}).get("Code", "")) in _NOT_FOUND:
                return False
            raise self._error(exc, f"exists {k}") from None
        except BotoCoreError as exc:
            raise self._error(exc, f"exists {k}") from None

    def check(self) -> str:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            # head_bucket has no body, so a missing bucket shows up as a bare 404.
            if str(exc.response.get("Error", {}).get("Code", "")) in _NOT_FOUND | {"NoSuchBucket"}:
                raise ProviderError(f"bucket '{self.bucket}' does not exist at "
                                    f"{self.endpoint or 'AWS'}", retryable=False) from None
            err = self._error(exc, "check")
            err.retryable = False
            raise err from None
        except BotoCoreError as exc:
            err = self._error(exc, "check")
            err.retryable = False
            raise err from None
        return self._where() + (f" (prefix '{self.prefix}')" if self.prefix else "")
