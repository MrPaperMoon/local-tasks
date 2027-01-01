"""A local, project-scoped queue and durable context for cooperating agents."""
from .model import TrackerError
from .store import Tracker
from .catalog import Catalog

__version__ = "0.2.0"
__all__ = ["Catalog", "Tracker", "TrackerError"]
