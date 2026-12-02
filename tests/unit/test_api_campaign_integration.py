"""API <-> campaign integration proofs (Slice 0, contracts C-1..C-6).

Each test pins one seam the unification had to close:
1. a campaign created via the API is the same campaign the service
   ran — same id, state, C-4 events and report fingerprint;
2. an API start actually executes (it does not just flip a status);
3. the holdout cannot be consumed twice across two service instances
   sharing one registry;
4. a typo'd candidate key fails at freeze;
5. idempotent command replay is answered before the ETag check;
6. the pagination cursor walks every record exactly once.
"""

import json
import time
import unittest
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from research.api import Hs256Verifier, create_app, sign_hs256_token
from research.campaigns import CampaignService, CampaignSpec
from research.evaluation.registry import HoldoutRegistry
from research.evaluation.smoke import load_synthetic_fixture

from .campaign_fixture import load_campaign_fixture

SECRET = "integration-secret"
ISSUER = "https://idp.local/realms/recursion"
AUDIENCE = "recursion-api"
WS, PR = uuid4(), uuid4()


def _headers(subject="alice"):
    token = sign_hs256_token(SECRET, {
        "iss": ISSUER, "aud": AUDIENCE, "sub": subject, "name": subject,
        "exp": int(time.time()) + 3600, "workspaces": []})
    return {"Authorization": f"Bearer {token}"}


def _fixture():
    fixture = load_campaign_fixture()
    labels = {q: set(ids) for q, ids in fixture["relevance"].items()}
    return fixture["documents"], fixture["questions"], labels


def _freeze_payload():
    fixture = load_synthetic_fixture()
    return {
        "documents": fixture["documents"],
        "validation_queries": fixture["questions"],
        "holdout_queries": fixture["questions"],
        "validation_labels": fixture["relevance"],
        "holdout_labels": fixture["relevance"],
        "candidates": [{"bm25_b": 0.0}, {"bm25_b": 0.75}],
    }


def _spec(**overrides):
    fields = dict(workspace_id=WS, project_id=PR, objective="Beat baseline recall",
                  hypothesis="Length normalization helps", candidate_limit=2,
                  budget_limit_micros=1_000_000, minimum_gain=0.0,
                  baseline_config={"bm25_b": 0.0})
    fields.update(overrides)
    return CampaignSpec(**fields)


class ApiCampaignIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.service = CampaignService()
        verifier = Hs256Verifier(SECRET, ISSUER, AUDIENCE)
        self.client = TestClient(create_app(verifier, service=self.service))
        self.headers = _headers()
        ws = self.client.post("/api/v1/workspaces", headers=self.headers,
                              json={"name": "ws"})
        self.ws_id = ws.json()["id"]
        pr = self.client.post(f"/api/v1/workspaces/{self.ws_id}/projects",
                              headers=self.headers, json={"name": "proj"})
        self.pr_id = pr.json()["id"]
        self.base = f"/api/v1/workspaces/{self.ws_id}/projects/{self.pr_id}"
        self.scope = {"workspace_id": UUID(self.ws_id), "project_id": UUID(self.pr_id)}

    def _create_via_api(self):
        response = self.client.post(f"{self.base}/campaigns", headers=self.headers, json={
            "objective": "Beat baseline recall",
            "hypothesis": "Length normalization helps",
            "candidate_limit": 2, "budget_limit_micros": 1000000, "minimum_gain": 0.0})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _command(self, campaign_id, command, *, key, if_match, **kwargs):
        headers = {**self.headers, "Idempotency-Key": key,
                   "If-Match": f'"{if_match}"'}
        return self.client.post(f"{self.base}/campaigns/{campaign_id}/{command}",
                                headers=headers, **kwargs)

    def _run_via_api(self):
        view = self._create_via_api()
        cid = view["id"]
        frozen = self._command(cid, "freeze", key="fz", if_match="1",
                               json=_freeze_payload())
        self.assertEqual(frozen.status_code, 202, frozen.text)
        started = self._command(cid, "start", key="st", if_match="2")
        self.assertEqual(started.status_code, 202, started.text)
        return cid, started.json()

    # 1 + 2: identity of the API and service campaign; start executes.
    def test_api_campaign_is_the_service_campaign_and_start_executes(self):
        cid, started = self._run_via_api()
        campaign_id = UUID(cid)
        self.assertIn(campaign_id, self.service.campaigns)
        campaign = self.service.campaigns[campaign_id]
        # Start actually executed: the service ran it to completion and
        # the evaluator's writer holds official records for it. (The
        # API create contract has no baseline_config, so the baseline
        # is the canonical default — the fixture's best config — and
        # the honest outcome is no_verified_improvement; the
        # verified_improvement path is proven at service level and in
        # the holdout test below.)
        self.assertEqual(campaign.status, "completed")
        self.assertEqual(started["status"], campaign.status)
        self.assertEqual(started["outcome"], "no_verified_improvement")
        evaluations = self.service.evaluation_writer.evaluations_for(
            campaign.workspace_id, campaign.project_id, campaign_id,
            campaign.candidate_experiment_ids[1])
        self.assertGreaterEqual(len(evaluations), 1)
        # Same events: the API's SSE stream is the service's C-4 log.
        response = self.client.get(f"{self.base}/campaigns/{cid}/events",
                                   headers=self.headers)
        streamed = []
        for block in response.text.strip().split("\n\n"):
            for line in block.splitlines():
                if line.startswith("data: "):
                    streamed.append(json.loads(line.removeprefix("data: ")))
        service_events = [e.to_dict() for e in self.service.events_for(
            campaign_id, **self.scope)]
        self.assertEqual(streamed, service_events)
        # Same report fingerprint via API and service.
        report = self.client.get(f"{self.base}/campaigns/{cid}/report",
                                 headers=self.headers)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.json()["fingerprint"], campaign.report.fingerprint)
        self.assertTrue(campaign.report.verify_fingerprint())

    # 3: holdout single-consumption across two service instances.
    def test_holdout_cannot_be_consumed_twice_across_service_instances(self):
        registry = HoldoutRegistry()
        documents, questions, labels = _fixture()

        def run_one():
            service = CampaignService(holdout_registry=registry)
            campaign = service.create(_spec())
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels,
                           candidates=[{"bm25_b": 0.0}, {"bm25_b": 0.75}])
            service.start(campaign.id, workspace_id=WS, project_id=PR)
            report = service.run_campaign(campaign.id, workspace_id=WS, project_id=PR,
                                          estimate_micros=100)
            return campaign, report

        first_campaign, first_report = run_one()
        self.assertEqual(first_report.outcome, "verified_improvement")
        second_campaign, second_report = run_one()
        self.assertIsNone(second_report)
        self.assertEqual(second_campaign.status, "failed")
        self.assertIsNone(second_campaign.report)
        from research.campaigns.finalization import holdout_digest
        self.assertTrue(registry.consumed(WS, holdout_digest(second_campaign)))

    # 4: typo'd candidate key fails at freeze (service and API surface).
    def test_typoed_candidate_key_fails_at_freeze(self):
        documents, questions, labels = _fixture()
        service = CampaignService()
        campaign = service.create(_spec())
        with self.assertRaises(ValidationError):
            service.freeze(campaign.id, workspace_id=WS, project_id=PR,
                           documents=documents, validation_queries=questions,
                           holdout_queries=questions, validation_labels=labels,
                           holdout_labels=labels, candidates=[{"chunk_szie": 256}])
        view = self._create_via_api()
        payload = _freeze_payload()
        payload["candidates"] = [{"chunk_szie": 256}]
        response = self._command(view["id"], "freeze", key="fz-typo", if_match="1",
                                 json=payload)
        self.assertEqual(response.status_code, 422)

    # 5: replay is answered before the ETag precondition.
    def test_idempotency_replay_precedes_etag_check(self):
        view = self._create_via_api()
        cid = view["id"]
        first = self._command(cid, "cancel", key="once", if_match="1")
        self.assertEqual(first.status_code, 202, first.text)
        campaign = self.service.campaigns[UUID(cid)]
        revision_after = campaign.revision
        # The campaign has moved on (revision bumped, state terminal):
        # with the same key, the stored response wins over the stale ETag.
        replay = self._command(cid, "cancel", key="once", if_match="1")
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(replay.json(), first.json())
        self.assertEqual(campaign.revision, revision_after)  # no re-execution
        # A different key with the stale ETag is NOT a replay: 412.
        stale = self._command(cid, "cancel", key="twice", if_match="1")
        self.assertEqual(stale.status_code, 412)

    # 6: the pagination cursor walks every record exactly once.
    def test_pagination_cursor_walks_all_records(self):
        created = [self._create_via_api()["id"] for _ in range(7)]
        seen, cursor, pages = [], None, 0
        while True:
            params = {"limit": 3}
            if cursor is not None:
                params["cursor"] = cursor
            response = self.client.get(f"{self.base}/campaigns",
                                       headers=self.headers, params=params)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            seen.extend(item["id"] for item in body["items"])
            pages += 1
            cursor = body["next_cursor"]
            if cursor is None:
                break
            self.assertLess(pages, 10)  # the walk must terminate
        self.assertEqual(pages, 3)
        self.assertEqual(seen, created)
        self.assertEqual(len(set(seen)), 7)


if __name__ == "__main__":
    unittest.main()
