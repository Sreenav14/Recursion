"""Campaigns: the one campaign lifecycle and its service (C-1..C-6).

Layout: state (the C-1 machine), events (the C-4 log), budget (C-5
ledger), jobs (scoped queue), service (CampaignService, the only state
writer), finalization (execution, scoring via the evaluator's writer,
holdout via the shared registry), reporting (the immutable report).
"""

from .budget import BudgetDenied, BudgetLedger, Reservation
from .events import CampaignEvent
from .finalization import Ranker
from .jobs import Job, JobQueue
from .reporting import CampaignReport, Outcome
from .service import Campaign, CampaignService, CampaignSpec, UnknownCampaign
from .state import InvalidTransition

__all__ = [
    "BudgetDenied", "BudgetLedger", "Reservation", "CampaignEvent", "Ranker",
    "Job", "JobQueue", "CampaignReport", "Outcome", "Campaign",
    "CampaignService", "CampaignSpec", "UnknownCampaign", "InvalidTransition",
]
