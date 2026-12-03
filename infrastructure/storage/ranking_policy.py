"""Print the MinIO policy for a single project ranking principal."""

import argparse
import json
from uuid import UUID


def ranking_policy(workspace: UUID, project: UUID) -> dict:
    project_prefix = f"{workspace}/{project}"
    return {"Version": "2012-10-17", "Statement": [
        {
            "Effect": "Deny",
            "Action": ["s3:GetObject", "s3:GetObjectVersion"],
            "Resource": [
                "arn:aws:s3:::ar-benchmarks/private/*/*/*/holdout/*",
                "arn:aws:s3:::ar-benchmarks/private/*/*/*/*/qrels-*",
                "arn:aws:s3:::ar-final-evidence/*",
            ],
        },
        {
            "Effect": "Allow",
            "Action": ["s3:GetObjectVersion"],
            "Resource": [
                f"arn:aws:s3:::ar-sources/{project_prefix}/*",
                f"arn:aws:s3:::ar-benchmarks/private/{project_prefix}/*/validation/queries-*",
                f"arn:aws:s3:::ar-holdout-queries/{project_prefix}/*",
            ],
        },
        {
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"],
            "Resource": [
                f"arn:aws:s3:::ar-artifacts/{project_prefix}/*/validation/*",
                f"arn:aws:s3:::ar-artifacts/{project_prefix}/*/confirmation/*",
            ],
        },
    ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=UUID)
    parser.add_argument("project", type=UUID)
    args = parser.parse_args()
    print(json.dumps(ranking_policy(args.workspace, args.project), indent=2))
