"""Subagents: the four small specialists the agent loop delegates to."""

from __future__ import annotations

from agent_kit.subagents.erp_consultant import ERPAnswer, ERPConsultant
from agent_kit.subagents.follow_up import FollowUpBuilder, FollowUpOutcome
from agent_kit.subagents.qualifier import (
    LeadQualifier,
    QualificationModel,
    Qualifier,
    qualify_from_text,
)
from agent_kit.subagents.scheduler import AppointmentScheduler, SlotQuery

__all__ = [
    "AppointmentScheduler",
    "ERPAnswer",
    "ERPConsultant",
    "FollowUpBuilder",
    "FollowUpOutcome",
    "LeadQualifier",
    "QualificationModel",
    "Qualifier",
    "SlotQuery",
    "qualify_from_text",
]
