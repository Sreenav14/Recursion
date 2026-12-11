from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from botocore.exceptions import ClientError, EndpointConnectionError

from research.api.object_storage import ObjectRef
from research.kernel import Scope
from research.persistence.research_object_retention import (
    MinioResearchVersionDeletion,
    RetentionClaim,
    RetentionStatus,
    sweep_one_research_object,
)


def claim_for(scope, now):
    attempt = uuid4()
    digest = "a" * 64
    key = f"research-results/{scope.workspace_id}/{scope.project_id}/{attempt}/models/{digest}"
    return RetentionClaim(
        scope, attempt, uuid4(), "models",
        ObjectRef("ar-artifacts", key, "approved-v1", digest, 41),
        now - timedelta(minutes=2),
    )


class ResearchObjectRetentionTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.claim = claim_for(self.scope, self.now)
        self.metadata = Mock()
        self.metadata.claim_expired.return_value = self.claim
        self.metadata.still_active.return_value = True
        self.metadata.finish.return_value = True
        self.s3 = Mock()
        self.s3.delete_object.return_value = {
            "ResponseMetadata": {"HTTPStatusCode": 204}, "VersionId": "approved-v1",
        }
        self.delete = MinioResearchVersionDeletion(self.s3, scope=self.scope)

    def sweep(self):
        return sweep_one_research_object(self.metadata, scope=self.scope, delete_version=self.delete, now=self.now)

    def test_never_deletes_a_key_without_the_exact_approved_version(self):
        self.assertEqual(self.sweep(), RetentionStatus.REMOVED)
        self.s3.delete_object.assert_called_once_with(
            Bucket="ar-artifacts", Key=self.claim.ref.key, VersionId=self.claim.ref.version_id,
        )
        self.metadata.finish.assert_called_once_with(self.claim, RetentionStatus.REMOVED)

    def test_rejects_wrong_scope_key_channel_bucket_version_and_unexpired(self):
        ref = self.claim.ref
        for claim in (
            claim_for(Scope.parse(uuid4(), uuid4()), self.now),
            replace(self.claim, ref=replace(ref, bucket="ar-sources")),
            replace(self.claim, ref=replace(ref, version_id="null")),
            replace(self.claim, ref=replace(ref, version_id=" ")),
            replace(self.claim, ref=replace(ref, sha256="b" * 64)),
            replace(self.claim, ref=replace(ref, key=ref.key.replace("/models/", "/models/../"))),
            replace(self.claim, channel="predictions"),
            replace(self.claim, retention_until=self.now + timedelta(minutes=1)),
            replace(self.claim, retention_until=self.now.replace(tzinfo=None)),
        ):
            with self.subTest(claim=claim):
                self.metadata.claim_expired.return_value = claim
                self.assertEqual(self.sweep(), RetentionStatus.INVALID_CLAIM)
        self.s3.delete_object.assert_not_called()
        self.metadata.finish.assert_not_called()

    def test_claim_needs_a_live_fence_and_fences_settlement(self):
        self.metadata.still_active.return_value = False
        self.assertEqual(self.sweep(), RetentionStatus.LOST_CLAIM)
        self.s3.delete_object.assert_not_called()
        self.metadata.finish.assert_not_called()
        self.metadata.still_active.return_value = True
        self.metadata.finish.return_value = False
        self.assertEqual(self.sweep(), RetentionStatus.LOST_CLAIM)
        self.metadata.finish.assert_called_once_with(self.claim, RetentionStatus.REMOVED)

    def test_classifies_exact_absence_without_confusing_access_denial_or_wrong_bucket(self):
        for http, error, result in (
            (404, "NoSuchVersion", RetentionStatus.ALREADY_ABSENT),
            (404, "NoSuchBucket", RetentionStatus.UNCONFIRMED),
            (403, "AccessDenied", RetentionStatus.ACCESS_DENIED),
            (429, "SlowDown", RetentionStatus.UNAVAILABLE),
        ):
            with self.subTest(error=error):
                self.s3.delete_object.side_effect = ClientError({
                    "Error": {"Code": error}, "ResponseMetadata": {"HTTPStatusCode": http},
                }, "DeleteObject")
                self.assertEqual(self.sweep(), result)
                self.metadata.finish.assert_called_with(self.claim, result)
        self.assertEqual(self.s3.delete_object.call_count, 4)

    def test_uncertain_response_or_timeout_never_settles_as_removed(self):
        for response in (
            {},
            {"ResponseMetadata": {"HTTPStatusCode": 204}, "VersionId": "different"},
            {"ResponseMetadata": {"HTTPStatusCode": 204}, "DeleteMarker": True},
        ):
            self.s3.delete_object.return_value = response
            self.assertEqual(self.sweep(), RetentionStatus.UNCONFIRMED)
        self.s3.delete_object.side_effect = EndpointConnectionError(endpoint_url="http://unavailable.invalid")
        self.assertEqual(self.sweep(), RetentionStatus.UNAVAILABLE)
        self.metadata.finish.assert_called_with(self.claim, RetentionStatus.UNAVAILABLE)

    def test_recovered_claim_reconciles_exact_absence_after_prior_delete_lost_fence(self):
        renewed = replace(self.claim, lease_token=uuid4())
        self.metadata.claim_expired.side_effect = [self.claim, renewed, None]
        self.metadata.finish.side_effect = [False, True]
        self.s3.delete_object.side_effect = [
            self.s3.delete_object.return_value,
            ClientError({"Error": {"Code": "NoSuchVersion"},
                         "ResponseMetadata": {"HTTPStatusCode": 404}}, "DeleteObject"),
        ]

        self.assertEqual(self.sweep(), RetentionStatus.LOST_CLAIM)
        self.assertEqual(self.sweep(), RetentionStatus.ALREADY_ABSENT)
        self.assertIsNone(self.sweep())
        self.assertEqual(self.s3.delete_object.call_count, 2)
        for invocation in self.s3.delete_object.call_args_list:
            self.assertEqual(invocation.kwargs, dict(Bucket=self.claim.ref.bucket, Key=self.claim.ref.key,
                                                     VersionId=self.claim.ref.version_id))
        self.assertEqual(self.metadata.finish.call_args_list[-1].args, (renewed, RetentionStatus.ALREADY_ABSENT))

    def test_resolver_defaults_to_no_work_and_never_falls_back_to_unversioned_delete(self):
        self.metadata.claim_expired.return_value = None
        self.assertIsNone(self.sweep())
        self.s3.assert_not_called()
        self.s3.delete_object.assert_not_called()



class ResearchObjectMetadataTests(TestCase):
    def setUp(self):
        self.scope = Scope.parse(uuid4(), uuid4())
        self.now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.claim = claim_for(self.scope, self.now)
        self.job = uuid4()
        from research.persistence.research_object_retention import ObjectRetentionMetadata
        self.connection = Mock()
        self.cursor = Mock()
        self.connection.cursor.return_value = self.cursor

        from contextlib import nullcontext
        self.connection.transaction.return_value = nullcontext()
        self.connection.cursor.return_value = nullcontext(self.cursor)
        self.meta = ObjectRetentionMetadata(lambda: nullcontext(self.connection), self.scope)

    def test_runner_records_exact_ref_and_regains_metadata_when_job_fence_changes(self):
        from research.experiments.research_objects import FileReceipt

        self.cursor.fetchone.return_value = (True,)
        ref = self.claim.ref
        self.assertTrue(self.meta.reserve_put(self.job, "runner", 4, attempt=self.claim.attempt_id,
                        channel="models", receipt=FileReceipt(ref.sha256, ref.size_bytes)))
        reservation = self.cursor.execute.call_args.args
        self.assertIn("ar.reserve_research_object_put", reservation[0])
        self.assertEqual(reservation[1], (self.scope.workspace_id, self.scope.project_id, self.job,
                        "runner", 4, self.claim.attempt_id, "models", ref.sha256, ref.size_bytes))
        self.assertTrue(self.meta.record_put(self.job, "runner", 4, attempt=self.claim.attempt_id,
                        channel="models", ref=ref))
        recorded = self.cursor.execute.call_args.args
        self.assertIn("ar.record_research_object_put", recorded[0])
        self.assertEqual(recorded[1][-1].obj["version_id"], ref.version_id)
        self.assertEqual(self.cursor.execute.call_args_list[0].args, ("SET LOCAL ROLE ar_execution",))
        before_invalid = self.cursor.execute.call_count
        self.assertFalse(self.meta.record_put(self.job, "runner", 4, attempt=self.claim.attempt_id,
                         channel="models", ref=replace(ref, version_id="null")))
        self.assertEqual(self.cursor.execute.call_count, before_invalid)

    def test_control_claim_and_finish_are_bound_to_exact_scope_and_version(self):
        from dataclasses import asdict

        self.cursor.fetchone.return_value = ({
            "attempt_id": str(self.claim.attempt_id), "lease_token": str(self.claim.lease_token),
            "channel": self.claim.channel, "retention_until": self.claim.retention_until.isoformat(),
            "ref": asdict(self.claim.ref),
        },)
        self.assertIsNone(self.meta.claim_expired(Scope.parse(uuid4(), uuid4())))
        self.cursor.execute.assert_not_called()
        self.assertEqual(self.meta.claim_expired(self.scope), self.claim)
        self.assertEqual(self.cursor.execute.call_args_list[0].args, ("SET LOCAL ROLE ar_control",))
        self.cursor.fetchone.return_value = (True,)
        self.assertTrue(self.meta.still_active(self.claim))
        self.assertTrue(self.meta.finish(self.claim, RetentionStatus.ACCESS_DENIED))
        self.assertEqual(self.cursor.execute.call_args.args[1], (self.scope.workspace_id,
                         self.scope.project_id, self.claim.attempt_id, self.claim.channel,
                         self.claim.lease_token, self.claim.ref.version_id, "access_denied"))
        self.assertFalse(self.meta.finish(self.claim, RetentionStatus.LOST_CLAIM))

