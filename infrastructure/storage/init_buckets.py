"""Initialize the local versioned S3 buckets for M1, M2 and M5."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

# Bucket set from the data architecture's private-bucket table:
# ar-reports (campaign reports; migration 0001's bucket CHECK names it)
# and ar-final-evidence (evaluator writes, trusted finalizer reads)
# join the original M1/M2 three.
BUCKETS = ("ar-sources", "ar-artifacts", "ar-benchmarks", "ar-reports", "ar-final-evidence", "ar-holdout-queries")
API_BUCKETS = ("ar-sources", "ar-artifacts", "ar-reports")
API_POLICY = "recursion-api-objects"


def init_api_identity(endpoint: str, access: str, secret: str,
                      api_access: str, api_secret: str) -> None:
    if not api_access and not api_secret:
        return
    if not api_access or not api_secret or api_access == access or api_secret == secret:
        raise SystemExit("Configure a dedicated API MinIO access key and secret.")
    with TemporaryDirectory() as directory:
        policy_path = Path(directory) / "policy.json"
        policy_path.write_text(json.dumps({
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"],
                "Resource": [f"arn:aws:s3:::{bucket}/*" for bucket in API_BUCKETS],
            }, {
                "Effect": "Allow",
                "Action": ["s3:GetBucketVersioning"],
                "Resource": [f"arn:aws:s3:::{bucket}" for bucket in API_BUCKETS],
            }],
        }), encoding="utf-8")
        commands = (
            ("alias setup", "alias", "set", "local", endpoint, access, secret, "--api", "S3v4", "--path", "on"),
            ("user creation", "admin", "user", "add", "local", api_access, api_secret),
            ("policy creation", "admin", "policy", "create", "local", API_POLICY, str(policy_path)),
            ("policy attachment", "admin", "policy", "attach", "local", API_POLICY, "--user", api_access),
        )
        for label, *command in commands:
            try:
                result = subprocess.run(
                    ["mc", "--config-dir", directory, *command],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, check=False)
            except (OSError, subprocess.TimeoutExpired):
                raise SystemExit(f"MinIO API identity provisioning failed during {label}.") from None
            if result.returncode:
                raise SystemExit(f"MinIO API identity provisioning failed during {label}.")
    print("Configured the scoped MinIO API identity.")


def main() -> None:
    endpoint = os.environ["RECURSION_S3_ENDPOINT"]
    access = os.environ["RECURSION_S3_ACCESS_KEY"]
    secret = os.environ["RECURSION_S3_SECRET_KEY"]
    client = boto3.client(
        "s3", endpoint_url=endpoint, region_name="us-east-1",
        aws_access_key_id=access, aws_secret_access_key=secret,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, connect_timeout=5, read_timeout=10),
    )
    for bucket in BUCKETS:
        try:
            client.head_bucket(Bucket=bucket)
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            try:
                client.create_bucket(Bucket=bucket)
            except ClientError as create_error:
                if create_error.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                    raise
        status = client.get_bucket_versioning(Bucket=bucket).get("Status")
        if status != "Enabled":
            client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
            status = client.get_bucket_versioning(Bucket=bucket).get("Status")
        if status != "Enabled":
            raise RuntimeError(f"versioning could not be verified for {bucket}")
        print(f"Verified S3 access and versioning for {bucket}")
    init_api_identity(endpoint, access, secret,
                      os.environ.get("RECURSION_API_S3_ACCESS_KEY", ""),
                      os.environ.get("RECURSION_API_S3_SECRET_KEY", ""))


if __name__ == "__main__":
    main()
