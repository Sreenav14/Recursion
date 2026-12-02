"""Compatibility shim: the campaign implementation now lives in the
state / events / budget / jobs / service / finalization / reporting
modules of this package. Import from ``research.campaigns`` (or the
owning module) in new code.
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
