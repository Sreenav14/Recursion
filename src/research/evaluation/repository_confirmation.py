"""Claim and publish registered repository confirmation as the scoped evaluator."""

import json

from .private_validation import evaluator_cursor
from .repository_fixtures import FIXTURES


def work_repository_confirmation(connection, *, scope, worker_id):
    identity = (scope.workspace_id, scope.project_id)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("SELECT ar.expire_research_work(%s, %s, 'repository_fixture_confirmation')", identity)
        cursor.execute("SELECT * FROM ar.claim_repository_confirmation(%s, %s, %s)", (*identity, worker_id))
        claim = cursor.fetchone()
        if claim and claim[4] is None and claim[5]:
            cursor.execute("SELECT ar.adaptive_repository_candidate(%s, %s, %s, %s, %s)",
                           (*identity, claim[0], worker_id, claim[1]))
            claim = (*claim[:4], cursor.fetchone()[0], claim[5])
    if claim is None:
        return False
    job, fence, digest, fixture_id, candidate, active = claim
    receipt, error = None, None
    try:
        fixture = FIXTURES.get(fixture_id)
        if not active:
            error = "project_unavailable"
        elif fixture is None or fixture.confirm is None or digest != fixture.fingerprint():
            error = "fixture_scope_or_version_changed"
        else:
            receipt = json.dumps(fixture.confirm(candidate), allow_nan=False)
    except Exception:
        error = "fixture_operation_failed"
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("SELECT ar.expire_research_work(%s, %s, 'repository_fixture_confirmation')", identity)
        cursor.execute("SELECT ar.finish_repository_confirmation(%s, %s, %s, %s, %s, %s, %s::jsonb)",
                       (*identity, job, worker_id, fence, error, receipt))
    return True
