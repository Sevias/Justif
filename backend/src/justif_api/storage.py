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
