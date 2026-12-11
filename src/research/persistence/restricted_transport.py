"""Scoped, fenced transport for restricted comparison workers."""

import json
from contextlib import contextmanager
from hashlib import sha256

from ..experiments.restricted_decision import compile_guest_decision, decision_packet, restricted_workspace_source
from ..kernel import fingerprint


def cohort_digest(feature_names, input_sha256, labels):
    return fingerprint({"feature_names": list(feature_names), "labels": list(labels), "input_sha256": input_sha256})


class RestrictedTransport:
    def __init__(self, connect, scope):
        self._connect = connect
        self.scope = scope
        self._scope = (scope.workspace_id, scope.project_id)

    @contextmanager
    def _transaction(self, *, evaluating):
        with self._connect() as connection, connection.transaction(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE ar_evaluator" if evaluating else "SET LOCAL ROLE ar_execution")
            cursor.execute("SELECT set_config('app.workspace_id', %s, true)", (str(self._scope[0]),))
            yield cursor

    def record_readiness(self, *, evaluating: bool, ready: bool) -> bool:
        if type(evaluating) is not bool or type(ready) is not bool:
            raise ValueError("Worker role and readiness must be boolean")
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.record_restricted_readiness(uuid,uuid,boolean,boolean)') IS NOT NULL")
            row = cursor.fetchone()
            if not row or not row[0]:
                return False
            cursor.execute("SELECT ar.record_restricted_readiness(%s,%s,%s,%s)",
                           (*self._scope, evaluating, ready))
            return bool(cursor.fetchone()[0])

    def approve_next_successor(self, *, validate_python_proposal=None):
        """Independently verify one exact persisted proposal before binding its development cohort."""
        with self._transaction(evaluating=True) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.next_restricted_successor(uuid,uuid,uuid)') IS NOT NULL")
            present = cursor.fetchone()
            if not present or not present[0]:
                return False
            cursor.execute("SELECT ar.next_restricted_successor(%s,%s,NULL)", self._scope)
            record = cursor.fetchone()[0]
            if record is None:
                return False
            proposal = record["proposal"]
            version = proposal.get("version_sha256")
            if proposal.get("parent_sha256") != record["candidate_version"]:
                return False
            try:
                profile = record["execution_profile"]
                if profile == "integer-decision-v1":
                    src = restricted_workspace_source(proposal, expected_version=version)
                    program = compile_guest_decision(src, tuple(record["feature_names"]))
                    digest = sha256(program.encode()).hexdigest()
                elif profile == "python-decision-v1" and validate_python_proposal is not None:
                    digest = validate_python_proposal(proposal, version)
                else:
                    return False
            except (TypeError, ValueError):
                return False
            if digest != record["program_sha256"]:
                return False
            cursor.execute("SELECT ar.bind_restricted_successor(%s,%s,%s,%s,%s)",
                           (*self._scope, record["plan_id"], version, digest))
            return bool(cursor.fetchone()[0])
    def attach_cohort(self, plan_id, comparison_id, rows, labels):
        """Attach the evaluator-owned cohort to an immutable existing binding."""
        if type(labels) is not list or len(labels) != len(rows) or any(type(value) is not bool for value in labels):
            raise ValueError("Expected one evaluator-owned boolean label per row")
        identity = (*self._scope, plan_id, comparison_id)
        with self._transaction(evaluating=True) as cursor:
            cursor.execute("""
                SELECT feature_names,input_sha256,evaluation_sha256 FROM ar.restricted_execution_bindings
                WHERE (workspace_id,project_id,plan_id,id)=(%s,%s,%s,%s)
            """, identity)
            binding = cursor.fetchone()
            if binding is None:
                raise ValueError("Evaluation binding is not available")
            names, inputs, evaluation = binding
            if sha256(decision_packet(tuple(names), rows)).hexdigest() != inputs:
                raise ValueError("Feature rows do not match the evaluation binding")
            if cohort_digest(names, inputs, labels) != evaluation:
                raise ValueError("Evaluation labels do not match the approved cohort")
            cursor.execute("""
                INSERT INTO ar.restricted_cohorts (workspace_id,project_id,plan_id,comparison_id,rows,labels)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb)
                ON CONFLICT (workspace_id,project_id,plan_id,comparison_id) DO NOTHING
            """, (*identity, json.dumps(rows, allow_nan=False), json.dumps(labels)))
            return cursor.rowcount == 1

    def _claim(self, owner, lease_seconds, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            if not evaluating and self._native_busy(cursor, lock=True):
                return None
            cursor.execute("SELECT ar.claim_restricted_transport(%s,%s,%s,%s,%s)",
                           (*self._scope, owner, lease_seconds, evaluating))
            claim = cursor.fetchone()[0]
            if claim is None:
                return None
            names, rows, inputs = claim["feature_names"], claim["rows"], claim["input_sha256"]
            if sha256(decision_packet(tuple(names), rows)).hexdigest() != inputs:
                raise ValueError("Claimed feature rows do not match the approved inputs")
            if evaluating:
                labels = claim["labels"]
                if (type(labels) is not list or len(labels) != len(rows) or any(type(value) is not bool for value in labels)
                        or cohort_digest(names, inputs, labels) != claim["evaluation_sha256"]):
                    raise ValueError("Claimed evaluation labels do not match the approved cohort")
                for lane in ("baseline", "candidate"):
                    if fingerprint(claim["pair"][lane]) != claim[f"{lane}_receipt_sha256"]:
                        raise ValueError("Claimed receipt evidence does not match the execution result")
            elif any(key in claim for key in ("labels", "pair", "evaluation_sha256", "baseline_receipt_sha256",
                                              "candidate_receipt_sha256")):
                raise PermissionError("Evaluator-only data must not be returned to an execution worker")
            return claim

    def _native_busy(self, cursor, *, lock=False):
        cursor.execute("SELECT to_regprocedure('ar.restricted_native_busy(uuid,uuid)') IS NOT NULL")
        present = cursor.fetchone()
        if not present or present[0] is not True:
            return False
        if lock:
            cursor.execute("SELECT pg_try_advisory_xact_lock(hashtext('restricted-native:' || %s::text),hashtext(%s::text))",
                           self._scope)
            if not cursor.fetchone()[0]:
                return True
        cursor.execute("SELECT ar.restricted_native_busy(%s,%s)", self._scope)
        return bool(cursor.fetchone()[0])

    def native_busy(self):
        """Return whether this scope has an active or unreconciled native job."""
        with self._transaction(evaluating=False) as cursor:
            return self._native_busy(cursor)
    def claim_execution_cleanup(self, owner, *, lease_seconds=120):
        """Claim an interrupted native job only for deletion of its deterministic guests."""
        with self._transaction(evaluating=False) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.claim_restricted_cleanup(uuid,uuid,text,integer)') IS NOT NULL")
            row = cursor.fetchone()
            if not row or not row[0]:
                return None
            cursor.execute("SELECT ar.claim_restricted_cleanup(%s,%s,%s,%s)", (*self._scope, owner, lease_seconds))
            return cursor.fetchone()[0]

    def execution_cleanup_active(self, job_id, owner, fence):
        with self._transaction(evaluating=False) as cursor:
            cursor.execute("SELECT ar.is_restricted_cleanup_active(%s,%s,%s,%s,%s)",
                           (*self._scope, job_id, owner, fence))
            return bool(cursor.fetchone()[0])

    def finish_execution_cleanup(self, job_id, owner, fence, *, destroyed):
        if type(destroyed) is not bool:
            raise ValueError("Cleanup must explicitly report whether resources were verified absent")
        with self._transaction(evaluating=False) as cursor:
            cursor.execute("SELECT ar.finish_restricted_cleanup(%s,%s,%s,%s,%s,%s)",
                           (*self._scope, job_id, owner, fence, destroyed))
            return bool(cursor.fetchone()[0])

    def fail_expired_evaluations(self, *, limit=10):
        """Stop interrupted evaluator work without losing the native receipt pair."""
        with self._transaction(evaluating=True) as cursor:
            cursor.execute("SELECT to_regprocedure('ar.fail_expired_restricted_evaluations(uuid,uuid,integer)') IS NOT NULL")
            row = cursor.fetchone()
            if not row or not row[0]:
                return 0
            cursor.execute("SELECT ar.fail_expired_restricted_evaluations(%s,%s,%s)", (*self._scope, limit))
            return cursor.fetchone()[0]
    def claim_execution(self, owner, *, lease_seconds=600):
        return self._claim(owner, lease_seconds, evaluating=False)

    def claim_evaluation(self, owner, *, lease_seconds=600):
        return self._claim(owner, lease_seconds, evaluating=True)

    def _active(self, job_id, owner, fence, *, evaluating):
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT ar.is_restricted_transport_active(%s,%s,%s,%s,%s,%s)",
                           (*self._scope, job_id, owner, fence, evaluating))
            return bool(cursor.fetchone()[0])

    def execution_active(self, job_id, owner, fence):
        return self._active(job_id, owner, fence, evaluating=False)

    def evaluation_active(self, job_id, owner, fence):
        return self._active(job_id, owner, fence, evaluating=True)

    def _finish(self, job_id, owner, fence, result, error, *, evaluating):
        if (result is None) == (error is None):
            raise ValueError("Settle with exactly one of result or error")
        with self._transaction(evaluating=evaluating) as cursor:
            cursor.execute("SELECT ar.finish_restricted_transport(%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
                           (*self._scope, job_id, owner, fence, evaluating,
                            json.dumps(result, allow_nan=False) if result is not None else None, error))
            return bool(cursor.fetchone()[0])

    def finish_execution(self, job_id, owner, fence, *, receipts=None, error=None):
        result = None
        if receipts is not None:
            if set(receipts) != {"baseline", "candidate"}:
                raise ValueError("Expected baseline and candidate receipts")
            result = {"pair": receipts, **{f"{lane}_receipt_sha256": fingerprint(receipt)
                                          for lane, receipt in receipts.items()}}
        return self._finish(job_id, owner, fence, result, error, evaluating=False)

    def finish_evaluation(self, job_id, owner, fence, *, scores=None, error=None):
        return self._finish(job_id, owner, fence, scores, error, evaluating=True)

    @staticmethod
    def read_scores(cursor, scope, plan_id):
        """Only return published aggregate counters and evidence identifiers to control."""
        cursor.execute("SELECT ar.read_restricted_evaluation(%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id))
        return cursor.fetchone()[0]


    @staticmethod
    def read_scores_for_comparison(cursor, scope, plan_id, comparison_id):
        cursor.execute("SELECT to_regprocedure('ar.read_restricted_comparison_evaluation(uuid,uuid,uuid,uuid)') IS NOT NULL")
        row = cursor.fetchone()
        if not row or not row[0]:
            return RestrictedTransport.read_scores(cursor, scope, plan_id)
        cursor.execute("SELECT ar.read_restricted_comparison_evaluation(%s,%s,%s,%s)",
                       (scope.workspace_id, scope.project_id, plan_id, comparison_id))
        return cursor.fetchone()[0]


