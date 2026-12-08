from typing import Any

import boto3
from botocore.exceptions import ClientError

from justif_api.config import get_settings


def s3_client() -> Any:
    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=s.s3_endpoint,
        aws_access_key_id=s.s3_access_key,
        aws_secret_access_key=s.s3_secret_key,
        region_name="us-east-1",
    )


def ensure_bucket() -> None:
    bucket = get_settings().s3_bucket
    client = s3_client()
    try:
        client.head_bucket(Bucket=bucket)
    except ClientError:
        client.create_bucket(Bucket=bucket)


def bucket_reachable() -> bool:
    try:
        s3_client().head_bucket(Bucket=get_settings().s3_bucket)
    except Exception:
        return False
    return True


def put_object(key: str, data: bytes, content_type: str) -> None:
    s3_client().put_object(
        Bucket=get_settings().s3_bucket, Key=key, Body=data, ContentType=content_type
    )


def get_object(key: str) -> bytes:
    body = s3_client().get_object(Bucket=get_settings().s3_bucket, Key=key)["Body"]
    return bytes(body.read())


def delete_prefix(prefix: str) -> None:
    client = s3_client()
    bucket = get_settings().s3_bucket
    listing = client.list_objects_v2(Bucket=bucket, Prefix=prefix)
    for obj in listing.get("Contents", []):
        client.delete_object(Bucket=bucket, Key=obj["Key"])
