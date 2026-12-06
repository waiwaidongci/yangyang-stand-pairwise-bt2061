"""Request and response contracts for the spare-stand lending workflow."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_ID = r"^[A-Za-z0-9._-]+$"


class SectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    section: str = Field(min_length=1, max_length=32, pattern=_ID)
    standard_stand: str = Field(min_length=1, max_length=32, pattern=_ID)


class SectionItem(SectionInput):
    created_at: datetime


class VoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    section: str = Field(min_length=1, max_length=32, pattern=_ID)
    left_stand: str = Field(min_length=1, max_length=32, pattern=_ID)
    right_stand: str = Field(min_length=1, max_length=32, pattern=_ID)
    left_wins: int = Field(ge=0, le=1)


class VoteItem(VoteInput):
    id: int
    created_at: datetime


class VoteBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    votes: list[VoteInput] = Field(min_length=1, max_length=2000)


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    event_id: str = Field(min_length=1, max_length=48, pattern=_ID)
    section: str = Field(min_length=1, max_length=32, pattern=_ID)
    time_slot: str = Field(min_length=1, max_length=48, pattern=_ID)
    promised: bool = False


class SessionItem(SessionInput):
    created_at: datetime


class ProbabilityRow(BaseModel):
    section: str
    stand_id: str
    probability: float


class ProbabilityReport(BaseModel):
    shrinkage: float
    rows: list[ProbabilityRow]


class LoanItem(BaseModel):
    id: int
    event_id: str
    time_slot: str
    stand_id: str
    section: str
    probability: float
    state: Literal["provisional", "held", "returned", "superseded"]
    version: int
    created_at: datetime
    decided_at: datetime
    returned_at: datetime | None = None


class CollectInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_stand: str | None = Field(default=None, min_length=1, max_length=32, pattern=_ID)
    expected_version: int | None = Field(default=None, ge=1)


class PlanSummary(BaseModel):
    total_probability: float
    assignments: list[LoanItem]
    unmatched_event_ids: list[str]
