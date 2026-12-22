"""Configurable presentation personas for ADA, LEON, WESKER, DIMITRESCU, J.A.R.V.I.S., ARYA, and FRIDAY."""

from backend.agents.personas.ada_persona import ADA_PERSONA, PersonaProfile
from backend.agents.personas.arya_persona import ARYA_PERSONA
from backend.agents.personas.dimitrescu_persona import DIMITRESCU_PERSONA
from backend.agents.personas.friday_persona import FRIDAY_PERSONA
from backend.agents.personas.jarvis_persona import JARVIS_PERSONA
from backend.agents.personas.leon_persona import LEON_PERSONA
from backend.agents.personas.wesker_persona import WESKER_PERSONA

PERSONAS = {
    "ada": ADA_PERSONA,
    "leon": LEON_PERSONA,
    "wesker": WESKER_PERSONA,
    "dimitrescu": DIMITRESCU_PERSONA,
    "jarvis": JARVIS_PERSONA,
    "arya": ARYA_PERSONA,
    "friday": FRIDAY_PERSONA,
}

__all__ = [
    "ADA_PERSONA",
    "LEON_PERSONA",
    "WESKER_PERSONA",
    "DIMITRESCU_PERSONA",
    "JARVIS_PERSONA",
    "ARYA_PERSONA",
    "FRIDAY_PERSONA",
    "PERSONAS",
    "PersonaProfile",
]
