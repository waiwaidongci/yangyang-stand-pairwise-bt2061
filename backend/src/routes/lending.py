"""HTTP surface for the spare music-stand lending workflow."""
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.cache import write_allowed
from src.enums import Role
from src.security import current_user, require
from src.schemas.lending import (
    CollectInput,
    LoanItem,
    PlanSummary,
    ProbabilityReport,
    SectionInput,
    SectionItem,
    SessionInput,
    SessionItem,
    VoteBatch,
    VoteItem,
)
from src.services import lending

router = APIRouter(prefix="/stand-loans", tags=["Spare stand lending"])


def _quota(user, bucket: str, limit: int):
    if not write_allowed(f"{bucket}:{user['id']}", limit):
        from src.errors import Problem
        raise Problem(429, "lending_limited", "Lending write quota reached.")


@router.put("/sections/{section}", response_model=SectionItem)
def register_section(
    section: str,
    data: SectionInput,
    user=Depends(require(Role.ANALYST)),
):
    _quota(user, "lending-section", 30)
    if data.section != section:
        from src.errors import Problem
        raise Problem(422, "section_mismatch", "Path and body section identifiers must match.")
    return lending.register_section(data, user["id"])


@router.get("/sections", response_model=list[SectionItem])
def sections(_user=Depends(current_user)):
    return lending.list_sections()


@router.post("/votes", response_model=list[VoteItem], status_code=201)
def votes(data: VoteBatch, user=Depends(require(Role.ANALYST))):
    _quota(user, "lending-votes", 60)
    return lending.add_votes(data, user["id"])


@router.get("/votes", response_model=list[VoteItem])
def read_votes(_user=Depends(current_user)):
    return lending.list_votes()


@router.get("/probabilities", response_model=ProbabilityReport)
def probabilities(_user=Depends(current_user)):
    return lending.probability_report()


@router.post("/sessions", response_model=PlanSummary, status_code=201)
def sessions(data: SessionInput, user=Depends(require(Role.ANALYST))):
    _quota(user, "lending-session", 60)
    _session, plan = lending.register_session(data, user["id"])
    return plan


@router.get("/sessions", response_model=list[SessionItem])
def read_sessions(_user=Depends(current_user)):
    return lending.list_sessions()


@router.post("/replan", response_model=PlanSummary)
def replan(user=Depends(require(Role.ANALYST))):
    _quota(user, "lending-replan", 30)
    return lending.replan(user["id"])


@router.post("/sessions/{event_id}/collect", response_model=LoanItem)
def collect(
    event_id: str,
    data: CollectInput | None = None,
    user=Depends(require(Role.REVIEWER)),
):
    _quota(user, "lending-collect", 60)
    return lending.collect(event_id, data or CollectInput(), user["id"])


@router.post("/sessions/{event_id}/return", response_model=LoanItem)
def give_back(event_id: str, user=Depends(require(Role.REVIEWER))):
    _quota(user, "lending-return", 60)
    return lending.give_back(event_id, user["id"])


@router.get("/loans", response_model=list[LoanItem])
def loans(
    active_only: Annotated[bool, Query(description="Hide superseded and returned history.")] = False,
    _user=Depends(current_user),
):
    contracts = lending.list_loans()
    if active_only:
        contracts = [loan for loan in contracts if loan["state"] in ("provisional", "held")]
    return contracts


@router.get("/plan", response_model=PlanSummary)
def plan(_user=Depends(current_user)):
    return lending.current_plan()
