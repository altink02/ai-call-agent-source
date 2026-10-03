"""tool-sdk — permissioned tool registry and the platform tool catalogue."""

from .catalogue import ALWAYS_ALLOWED, CATALOGUE, DANGEROUS_TOOLS, load_catalogue
from .registry import (
    SideEffect,
    ToolArgumentError,
    ToolCategory,
    ToolContext,
    ToolDefinition,
    ToolDenied,
    ToolImplementation,
    ToolNotFound,
    ToolRegistry,
    ToolResult,
)

__version__ = "0.1.0"

__all__ = [
    "ALWAYS_ALLOWED",
    "CATALOGUE",
    "DANGEROUS_TOOLS",
    "SideEffect",
    "ToolArgumentError",
    "ToolCategory",
    "ToolContext",
    "ToolDefinition",
    "ToolDenied",
    "ToolImplementation",
    "ToolNotFound",
    "ToolRegistry",
    "ToolResult",
    "load_catalogue",
]
