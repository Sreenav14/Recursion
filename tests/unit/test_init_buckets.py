from contextlib import redirect_stdout
from io import StringIO
import os
import unittest
from unittest.mock import Mock, call, patch

from infrastructure.storage import init_buckets


class InitBucketsTests(unittest.TestCase):
    def test_enabled_bucket_skips_redundant_read(self):
        self._verify(["Enabled"], [])

    def test_disabled_bucket_is_rechecked_after_write(self):
        self._verify(["Suspended", "Enabled"], [
            call.put_bucket_versioning(
                Bucket="test-bucket", VersioningConfiguration={"Status": "Enabled"}
            ),
            call.get_bucket_versioning(Bucket="test-bucket"),
        ])

    def test_unverified_versioning_fails_before_identity_setup(self):
        self._verify(["Suspended", "Suspended"], [
            call.put_bucket_versioning(
                Bucket="test-bucket", VersioningConfiguration={"Status": "Enabled"}
            ),
            call.get_bucket_versioning(Bucket="test-bucket"),
        ], fail=True)

    def _verify(self, statuses, expected_tail, *, fail=False):
        client = Mock()
        client.get_bucket_versioning.side_effect = [{"Status": status} for status in statuses]
        env = {
            "RECURSION_S3_ENDPOINT": "http://unused.invalid",
            "RECURSION_S3_ACCESS_KEY": "fake",
            "RECURSION_S3_SECRET_KEY": "fake-secret",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(init_buckets.boto3, "client", return_value=client),
            patch.object(init_buckets, "BUCKETS", ("test-bucket",)),
            patch.object(init_buckets, "init_api_identity") as init_identity,
            redirect_stdout(StringIO()),
        ):
            if fail:
                with self.assertRaisesRegex(RuntimeError, "versioning could not be verified"):
                    init_buckets.main()
                init_identity.assert_not_called()
            else:
                init_buckets.main()
                init_identity.assert_called_once()
        self.assertEqual(client.mock_calls, [
            call.head_bucket(Bucket="test-bucket"),
            call.get_bucket_versioning(Bucket="test-bucket"),
            *expected_tail,
        ])

