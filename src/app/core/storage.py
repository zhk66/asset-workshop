from urllib.parse import quote

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import get_settings


class ObjectStorage:
    """S3/MinIO client issuing presigned URLs so browsers stream directly without taxing FastAPI."""

    def __init__(self) -> None:
        s = get_settings()
        self.bucket = s.s3_bucket
        self._internal = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            aws_access_key_id=s.s3_access_key,
            aws_secret_access_key=s.s3_secret_key,
            region_name=s.s3_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )
        self._public = boto3.client(
            "s3",
            endpoint_url=s.s3_public_endpoint_url,
            aws_access_key_id=s.s3_access_key,
            aws_secret_access_key=s.s3_secret_key,
            region_name=s.s3_region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def check_health(self) -> bool:
        try:
            self._internal.head_bucket(Bucket=self.bucket)
            return True
        except ClientError:
            return False

    def generate_upload_url(
        self,
        object_key: str,
        content_type: str = "video/mp4",
        expires_in: int = 1800,
    ) -> str:
        return self._public.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self.bucket,
                "Key": object_key,
                "ContentType": content_type,
            },
            ExpiresIn=expires_in,
        )

    def generate_preview_url(
        self,
        object_key: str,
        expires_in: int = 3600,
        download_filename: str | None = None,
    ) -> str:
        params: dict = {
            "Bucket": self.bucket,
            "Key": object_key,
        }
        if download_filename:
            encoded = quote(download_filename)
            params["ResponseContentDisposition"] = f"attachment; filename*=UTF-8''{encoded}"
        return self._public.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expires_in,
        )

    def put_bytes(
        self,
        object_key: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        self._internal.put_object(
            Bucket=self.bucket,
            Key=object_key,
            Body=data,
            ContentType=content_type,
        )

    def download_to_file(self, object_key: str, local_path: str) -> None:
        self._internal.download_file(self.bucket, object_key, local_path)

    def object_exists(self, object_key: str) -> bool:
        try:
            self._internal.head_object(Bucket=self.bucket, Key=object_key)
            return True
        except ClientError:
            return False

    def get_bytes_if_exists(self, object_key: str, max_bytes: int = 80 * 1024 * 1024) -> bytes | None:
        try:
            head = self._internal.head_object(Bucket=self.bucket, Key=object_key)
            if int(head.get("ContentLength") or 0) > max_bytes:
                return None
            obj = self._internal.get_object(Bucket=self.bucket, Key=object_key)
            return obj["Body"].read()
        except ClientError:
            return None

    def upload_file(
        self,
        local_path: str,
        object_key: str,
        content_type: str = "application/octet-stream",
    ) -> None:
        self._internal.upload_file(
            local_path,
            self.bucket,
            object_key,
            ExtraArgs={"ContentType": content_type},
        )


storage = ObjectStorage()
