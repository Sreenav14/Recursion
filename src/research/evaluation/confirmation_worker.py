"""Consume scoped private confirmation jobs under an evaluator-only lease."""

import logging

from .private_confirmation import confirm_private_campaign
from .private_validation import evaluator_cursor

logger = logging.getLogger(__name__)


class LostConfirmationLease(RuntimeError):
    pass


def work_confirmation(connection, s3, *, scope, worker_id: str, staging=None) -> bool:
    """Process one eligible job. Return False when the queue is empty."""
    scoped_ids = (scope.workspace_id, scope.project_id)
    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("SELECT * FROM ar.claim_confirmation_job(%s, %s, %s)", (*scoped_ids, worker_id))
        job = cursor.fetchone()
    if job is None:
        return False

    job_id, campaign_id, fence = job
    lease = (*scoped_ids, job_id, worker_id, fence)

    def require_lease(cursor):
        cursor.execute("SELECT ar.renew_confirmation_job(%s, %s, %s, %s, %s)", lease)
        if cursor.fetchone() != (True,):
            raise LostConfirmationLease("Evaluator job lease expired.")

    def keep_lease():
        with evaluator_cursor(connection, scope) as cursor:
            require_lease(cursor)

    try:
        confirm_private_campaign(connection, s3, scope=scope, campaign_id=campaign_id,
                                 check_lease=require_lease, keep_lease=keep_lease,
                                 **({"staging": staging} if staging is not None else {}))
    except LostConfirmationLease:
        logger.warning("Confirmation job %s lost its lease.", job_id)
        return True
    except ValueError:
        # Invalid sealed input requires an operator decision.
        logger.warning("Confirmation job %s rejected its inputs.", job_id)
        succeeded = False
    except Exception as error:
        # Keep the fence for expiry recovery when the outcome is uncertain.
        logger.warning("Confirmation job %s needs recovery (%s).", job_id, type(error).__name__)
        return True
    else:
        succeeded = True

    with evaluator_cursor(connection, scope) as cursor:
        cursor.execute("SELECT ar.finish_confirmation_job(%s, %s, %s, %s, %s, %s)", (*lease, succeeded))
        if cursor.fetchone() != (True,):
            logger.warning("Confirmation job %s lost its lease before acknowledgement.", job_id)
    return True
