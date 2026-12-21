"""Specialist agent implementations supervised by ADA."""

from backend.agents.specialists.base import BaseSpecialistAgent
from backend.agents.specialists.dimitrescu import DIMITRESCUSpecialist
from backend.agents.specialists.leon import LEONSpecialist
from backend.agents.specialists.wesker import WESKERSpecialist

__all__ = ["BaseSpecialistAgent", "DIMITRESCUSpecialist", "LEONSpecialist", "WESKERSpecialist"]
