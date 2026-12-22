# Import every model here so Alembic autogenerate and the test setup can see them.
from app.models.agent_execution import AgentExecution, AgentExecutionEvent
from app.models.audio_session import AudioSession
from app.models.conversation import (
    AgentConversation,
    AgentMessage,
    AgentPreference,
    AgentRun,
    AgentRunEvent,
)
from app.models.item import Item
from app.models.mastering import MasteringCandidate, MasteringExport, MasteringSession
from app.models.project import Project
from app.models.render import Render
from app.models.track import Track
from app.models.user import User

__all__ = [
    "AgentConversation",
    "AgentExecution",
    "AgentExecutionEvent",
    "AgentMessage",
    "AgentPreference",
    "AgentRun",
    "AgentRunEvent",
    "AudioSession",
    "Item",
    "MasteringCandidate",
    "MasteringExport",
    "MasteringSession",
    "Project",
    "Render",
    "Track",
    "User",
]
