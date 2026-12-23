"""Хранилище файлов: локальная папка (по умолчанию) или S3-совместимое (MinIO)."""
from pathlib import Path

from .config import settings

USE_S3 = settings.storage_backend == "s3"
_client = None


# ---------- локальное хранилище ----------
class _FileBody:
    def __init__(self, path: Path):
        self.path = path

    def iter_chunks(self, size: int = 65536):
        with open(self.path, "rb") as f:
            while chunk := f.read(size):
                yield chunk


def _local(key: str) -> Path:
    root = Path(settings.local_path).resolve()
    path = (root / key).resolve()
    if root not in path.parents:  # защита от выхода за пределы папки
        raise ValueError("bad key")
    return path


# ---------- S3 ----------
def client():
    global _client
    if _client is None:
        import boto3
        from botocore.client import Config
        _client = boto3.client(
            "s3", endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4"), region_name="us-east-1")
    return _client


# ---------- общий интерфейс ----------
def ensure_bucket() -> None:
    if USE_S3:
        from botocore.exceptions import ClientError
        try:
            client().head_bucket(Bucket=settings.s3_bucket)
        except ClientError:
            client().create_bucket(Bucket=settings.s3_bucket)
    else:
        Path(settings.local_path).mkdir(parents=True, exist_ok=True)


def put(key: str, data: bytes) -> None:
    if USE_S3:
        client().put_object(Bucket=settings.s3_bucket, Key=key, Body=data, ContentType="model/gltf-binary")
    else:
        path = _local(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def get(key: str):
    if USE_S3:
        return client().get_object(Bucket=settings.s3_bucket, Key=key)
    return {"Body": _FileBody(_local(key))}


def delete(key: str) -> None:
    if USE_S3:
        client().delete_object(Bucket=settings.s3_bucket, Key=key)
    else:
        _local(key).unlink(missing_ok=True)
