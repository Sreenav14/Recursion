"""Workspace owner and campaign approval commands for PostgreSQL projects."""

import json
from uuid import NAMESPACE_URL, uuid5

from ..campaigns.service import BUDGET_CHANGE_STATES, DEFAULT_BUDGET_INCREASE_HARD_CAP_MICROS
from ..kernel import Problem, fingerprint
from .contracts import ApprovalView, BudgetView, MembershipView


def require_owner(cursor, workspace, actor):
    cursor.execute("SELECT role FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s) FOR SHARE",
                   (workspace, actor))
    if cursor.fetchone() != ("owner",):
        raise Problem(403, "FORBIDDEN", "Forbidden", "A workspace owner is required.")


class PostgresAdministration:
    def __init__(self, authorize):
        self._authorize = authorize

    def memberships(self, workspace, who):
        with self._authorize(workspace, who) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            require_owner(cursor, workspace, actor)
            cursor.execute("SET LOCAL ROLE ar_identity")
            cursor.execute("""
                SELECT m.id, u.subject, m.role, m.revision FROM ar.memberships m
                JOIN ar.users u ON u.id = m.user_id
                WHERE m.workspace_id = %s AND u.issuer = %s ORDER BY m.id
            """, (workspace, who.issuer))
            return [MembershipView(id=ident, user_id=subject, role=role, revision=revision)
                    for ident, subject, role, revision in cursor.fetchall()]

    def membership_command(self, workspace, who, subject, *, role=None, match=None):
        with self._authorize(workspace, who) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            cursor.execute("SELECT id FROM ar.workspaces WHERE id = %s AND status = 'active' FOR UPDATE", (workspace,))
            if cursor.fetchone() is None:
                return None
            require_owner(cursor, workspace, actor)
            cursor.execute("SET LOCAL ROLE ar_identity")
            cursor.execute("""
                SELECT id FROM ar.users WHERE (issuer, subject) = (%s, %s) AND (%s OR disabled_at IS NULL)
            """, (who.issuer, subject, role is None))
            user = cursor.fetchone()
            cursor.execute("SET LOCAL ROLE ar_control")
            if user is None:
                return None
            keys = workspace, user[0]
            cursor.execute("SELECT id, role, revision FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s)",
                           keys)
            member = cursor.fetchone()
            if role is None:
                if member is None:
                    return None
                if match is None:
                    raise Problem(428, "PRECONDITION_REQUIRED", "Precondition Required",
                                  "Membership removal requires an If-Match header.")
                if match != f'"{member[2]}"':
                    raise Problem(412, "ETAG_MISMATCH", "Precondition Failed", "The membership revision changed.")
            if member is not None and member[1] == "owner" and role != "owner":
                cursor.execute("SELECT count(*) FROM ar.memberships WHERE workspace_id = %s AND role = 'owner'",
                               (workspace,))
                if cursor.fetchone() == (1,):
                    raise Problem(409, "LAST_WORKSPACE_OWNER", "Conflict", "A workspace must retain an owner.")
            if role is None:
                cursor.execute("DELETE FROM ar.memberships WHERE (workspace_id, user_id) = (%s, %s)", keys)
                return True
            if member is None or member[1] != role:
                cursor.execute("""
                    INSERT INTO ar.memberships (workspace_id, user_id, role) VALUES (%s, %s, %s)
                    ON CONFLICT (workspace_id, user_id) DO UPDATE
                    SET role = EXCLUDED.role, revision = gen_random_uuid()
                    RETURNING id, role, revision
                """, (*keys, role))
                result = cursor.fetchone()
            else:
                result = member
            return MembershipView(id=result[0], user_id=subject, role=result[1], revision=result[2]), member is None

    def budget(self, scope, who, campaign):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("""
                SELECT budget_limit_micros, spent_micros, reserved_micros FROM ar.campaigns
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, identity)
            row = cursor.fetchone()
            if not row:
                return None
            cursor.execute("""
                SELECT coalesce(sum(reserved_amount_micros), 0) FROM ar.budget_reservations
                WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s) AND status = 'uncertain'
            """, identity)
            limit, spent, reserved = row
            return BudgetView(limit_micros=str(limit), spent_micros=str(spent), reserved_micros=str(reserved),
                              remaining_micros=str(max(0, limit - spent - reserved)),
                              uncertain_micros=str(cursor.fetchone()[0]))

    @staticmethod
    def _approval_rows(cursor, identity, approval=None):
        cursor.execute("""
            SELECT id, action_payload, action_sha256, expires_at,
                CASE WHEN status = 'consumed' THEN 'approved'
                     WHEN status = 'pending' AND expires_at <= clock_timestamp() THEN 'expired'
                     ELSE status END, decided_by, decision_reason
            FROM ar.approvals WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                AND action_type = 'increase_campaign_budget' AND (%s::uuid IS NULL OR id = %s)
            ORDER BY id
        """, (*identity, approval, approval))
        return [ApprovalView(id=ident, base_budget_limit_micros=str(data["base"]),
                             proposed_budget_limit_micros=str(data["proposed"]), reason=data["reason"],
                             requested_by=data["requested_by"], action_sha256=digest, expires_at=expires,
                             status=status, decided_by=str(decider) if decider else None, decision_reason=reason)
                for ident, data, digest, expires, status, decider, reason in cursor.fetchall()]

    def approvals(self, scope, who, campaign):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who) as authorized:
            if authorized is None:
                return None
            cursor, _ = authorized
            cursor.execute("SELECT 1 FROM ar.campaigns WHERE (workspace_id, project_id, id) = (%s, %s, %s)", identity)
            if cursor.fetchone() is None:
                return None
            return self._approval_rows(cursor, identity)

    def budget_command(self, scope, who, campaign, body, key, *, approval_id=None):
        identity = scope.workspace_id, scope.project_id, campaign
        with self._authorize(scope.workspace_id, who, write=True) as authorized:
            if authorized is None:
                return None
            cursor, actor = authorized
            if approval_id:
                require_owner(cursor, scope.workspace_id, actor)
            cursor.execute("""
                SELECT status FROM ar.projects WHERE (workspace_id, id) = (%s, %s) FOR SHARE
            """, identity[:2])
            project = cursor.fetchone()
            if project is None:
                return None
            cursor.execute("""
                SELECT status, budget_limit_micros FROM ar.campaigns
                WHERE (workspace_id, project_id, id) = (%s, %s, %s) FOR UPDATE
            """, identity)
            campaign_row = cursor.fetchone()
            if campaign_row is None:
                return None
            if approval_id:
                return self._decide(cursor, identity, actor, body, key, approval_id, project[0], campaign_row)
            proposed = body.proposed_budget_limit_micros
            ident = uuid5(NAMESPACE_URL, fingerprint([*map(str, identity), str(actor), key]))
            previous = self._approval_rows(cursor, identity, ident)
            if previous:
                if (previous[0].proposed_budget_limit_micros, previous[0].reason) != (str(proposed), body.reason):
                    raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict", "The key belongs to a different request.")
                return previous[0]
            status, cap = campaign_row
            self._check_budget_state(project[0], status)
            if not cap < proposed <= DEFAULT_BUDGET_INCREASE_HARD_CAP_MICROS:
                raise Problem(422, "INVALID_BUDGET_LIMIT", "Validation Failed",
                              "The requested limit must increase the cap and stay within the approval ceiling.")
            if any(row.status == "pending" for row in self._approval_rows(cursor, identity)):
                raise Problem(409, "BUDGET_APPROVAL_PENDING", "Conflict", "Decide the pending request first.")
            action = {"base": cap, "proposed": proposed, "reason": body.reason, "requested_by": who.subject}
            cursor.execute("SELECT clock_timestamp() + interval '24 hours'")
            expires = cursor.fetchone()[0]
            digest = fingerprint([*map(str, identity), str(ident), action, expires.isoformat()])
            cursor.execute("""
                INSERT INTO ar.approvals (workspace_id, project_id, campaign_id, id,
                    requested_by, action_type, action_sha256, action_payload, status, expires_at)
                VALUES (%s, %s, %s, %s, %s, 'increase_campaign_budget', %s, %s::jsonb, 'pending', %s)
            """, (*identity, ident, actor, digest, json.dumps(action), expires))
            self._approval_event(cursor, identity, "budget.increase_requested")
            return self._approval_rows(cursor, identity, ident)[0]

    @staticmethod
    def _check_budget_state(project, campaign):
        if project != "active" or campaign not in BUDGET_CHANGE_STATES:
            raise Problem(409, "CAMPAIGN_STATE_CONFLICT", "Conflict", "Budget changes require an active draft or pause.")

    def _decide(self, cursor, identity, actor, body, key, approval, project, campaign):
        digest = fingerprint([str(approval), body.model_dump(mode="json")])
        receipt_key = (*identity, actor, "budget_decision", key)
        cursor.execute("""
            SELECT request_sha256, snapshot FROM ar.campaign_control_requests
            WHERE (workspace_id, project_id, campaign_id, actor_id, command, request_key) = (%s, %s, %s, %s, %s, %s)
        """, receipt_key)
        receipt = cursor.fetchone()
        if receipt:
            if receipt[0] != digest:
                raise Problem(409, "IDEMPOTENCY_MISMATCH", "Conflict", "The key belongs to a different decision.")
            return ApprovalView.model_validate_json(json.dumps(receipt[1]))
        rows = self._approval_rows(cursor, identity, approval)
        if not rows:
            return None
        current = rows[0]
        self._check_budget_state(project, campaign[0])
        if (current.status != "pending" or current.action_sha256 != body.action_sha256
                or current.base_budget_limit_micros != str(campaign[1])):
            raise Problem(409, "APPROVAL_CONFLICT", "Conflict", "The pending approval changed or expired.")
        approved = body.decision == "approved"
        if approved:
            cursor.execute("""
                UPDATE ar.campaigns SET budget_limit_micros = %s, row_version = row_version + 1,
                    updated_at = clock_timestamp()
                WHERE (workspace_id, project_id, id) = (%s, %s, %s)
            """, (int(current.proposed_budget_limit_micros), *identity))
            if campaign[0] == "draft":
                cursor.execute("""
                    UPDATE ar.draft_research SET status = 'running', stop_reason = NULL
                    WHERE (workspace_id, project_id, campaign_id) = (%s, %s, %s)
                        AND status = 'failed' AND stop_reason = 'campaign_budget_exhausted'
                """, identity)
        cursor.execute("""
            UPDATE ar.approvals SET status = %s, decided_by = %s, decided_at = clock_timestamp(),
                decision_reason = %s, consumed_at = CASE WHEN %s THEN clock_timestamp() END
            WHERE (workspace_id, project_id, campaign_id, id) = (%s, %s, %s, %s)
        """, ("consumed" if approved else "denied", actor, body.reason, approved, *identity, approval))
        self._approval_event(cursor, identity, "budget.increase_decided")
        result = self._approval_rows(cursor, identity, approval)[0]
        cursor.execute("""
            INSERT INTO ar.campaign_control_requests (workspace_id, project_id, campaign_id, actor_id,
                command, request_key, request_sha256, snapshot) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        """, (*receipt_key, digest, result.model_dump_json()))
        return result

    @staticmethod
    def _approval_event(cursor, identity, kind):
        cursor.execute("""
            UPDATE ar.campaigns SET event_sequence = event_sequence + 1
            WHERE (workspace_id, project_id, id) = (%s, %s, %s) RETURNING event_sequence
        """, identity)
        sequence = cursor.fetchone()[0]
        cursor.execute("""
            INSERT INTO ar.campaign_events (workspace_id, project_id, campaign_id, sequence, event_type, schema_version)
            VALUES (%s, %s, %s, %s, %s, 1)
        """, (*identity, sequence, kind))
