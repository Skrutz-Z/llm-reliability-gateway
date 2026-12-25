"""Keep LLM features working through outages, slowdowns, bad output and runaway spend."""

from .gateway import Gateway, GatewayError, Result, Settings
from .types import Completion, Request

__version__ = "0.1.0"
__all__ = ["Completion", "Gateway", "GatewayError", "Request", "Result", "Settings"]
