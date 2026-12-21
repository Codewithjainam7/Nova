"""Configurable presentation personas for ADA, LEON, WESKER, and DIMITRESCU (separated from permissions)."""

from backend.agents.personas.ada_persona import ADA_PERSONA, PersonaProfile
from backend.agents.personas.dimitrescu_persona import DIMITRESCU_PERSONA
from backend.agents.personas.leon_persona import LEON_PERSONA
from backend.agents.personas.wesker_persona import WESKER_PERSONA

PERSONAS = {
    "ada": ADA_PERSONA,
    "leon": LEON_PERSONA,
    "wesker": WESKER_PERSONA,
    "dimitrescu": DIMITRESCU_PERSONA,
}

__all__ = [
    "ADA_PERSONA",
    "LEON_PERSONA",
    "WESKER_PERSONA",
    "DIMITRESCU_PERSONA",
    "PERSONAS",
    "PersonaProfile",
]
