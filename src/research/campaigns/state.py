"""The one campaign lifecycle (contract C-1).

States and transitions follow TARGET-ARCHITECTURE §C-1 and the handbook
ch.04 §11.1 state table. Two things are deliberately NOT states:

- ``frozen`` — freezing is an event on a draft campaign plus a property
  of its frozen protocol (study CR-02), not a state.
- quota wait — a campaign waiting on quota stays ``running`` with a
  persisted ``wait_reason``; it is not a state.

``outcome`` is a separate field on the campaign, set exactly once when
the campaign completes; it is never a state. Terminal states accept no
commands. Only CampaignService moves a campaign through this machine,
and every transition appends exactly one C-4 event in the same step.
"""

STATES = (
    "draft", "queued", "running", "pausing", "paused", "awaiting_approval",
    "finalizing", "cancelling", "cancelled", "completed", "failed",
)

TERMINAL_STATES = frozenset({"cancelled", "completed", "failed"})
ACTIVE_STATES = frozenset({
    "queued", "running", "pausing", "paused", "awaiting_approval",
    "finalizing", "cancelling",
})

# action -> {from_state: to_state}. Guards beyond the state itself (for
# example "start requires a frozen protocol") live in CampaignService.
TRANSITIONS: dict[str, dict[str, str]] = {
    # Freeze is an event on a draft; the state does not change.
    "freeze": {"draft": "draft"},
    "start": {"draft": "queued"},
    "claim": {"queued": "running"},
    "pause": {"running": "pausing"},
    "reconcile_pause": {"pausing": "paused"},
    "resume": {"paused": "queued"},
    "request_approval": {"running": "awaiting_approval"},
    "approve": {"awaiting_approval": "queued"},
    "reject_approval": {"awaiting_approval": "paused"},
    "finalize": {"running": "finalizing"},
    "complete": {"finalizing": "completed"},
    # Any nonterminal state before sealed finalization may cancel.
    "cancel": {state: "cancelling" for state in STATES
               if state not in TERMINAL_STATES and state != "cancelling"},
    "settle_cancel": {"cancelling": "cancelled"},
    # Any active state may fail on an unrecoverable error.
    "fail": {state: "failed" for state in ACTIVE_STATES},
}

# The C-4 event each action appends in the same step as the transition.
EVENT_TYPES: dict[str, str] = {
    "freeze": "campaign.frozen",
    "start": "campaign.queued",
    "claim": "campaign.started",
    "pause": "campaign.pausing",
    "reconcile_pause": "campaign.paused",
    "resume": "campaign.resumed",
    "request_approval": "campaign.approval_requested",
    "approve": "campaign.approval_decided",
    "reject_approval": "campaign.approval_decided",
    "finalize": "campaign.finalizing",
    "complete": "campaign.completed",
    "cancel": "campaign.cancelling",
    "settle_cancel": "campaign.cancelled",
    "fail": "campaign.failed",
}


class InvalidTransition(RuntimeError):
    """The requested action is not allowed from the campaign's state."""


def next_state(state: str, action: str) -> str:
    """The state ``action`` moves ``state`` to, or InvalidTransition."""
    try:
        return TRANSITIONS[action][state]
    except KeyError:
        raise InvalidTransition(
            f"campaign cannot perform {action!r} from state {state!r}") from None
