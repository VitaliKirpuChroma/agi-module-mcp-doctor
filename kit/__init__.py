"""The module kit: the shared parts a module is built on (config, key auth,
MCP over HTTP, tools, background jobs, storage, a page of its own). This
folder is a copy of the kit: change the kit, never this copy."""

from .agi import Agi, HttpAgi, RecordingAgi
from .app import App, serve
from .config import Config
from .web import HttpError, Request, Response
from .jobs import Jobs
from .store import Store
from .tools import (Cancelled, Context, Result, Tool, ToolError, ToolRegistry,
                    array, boolean, integer, mapping, number, obj, string)

KIT_VERSION = "1.0.0"

__all__ = [
    "Agi", "App", "Cancelled", "Config", "Context", "HttpAgi", "HttpError", "Jobs",
    "KIT_VERSION", "RecordingAgi", "Request", "Response", "Result", "Store", "Tool",
    "ToolError", "ToolRegistry", "array", "boolean", "integer", "mapping", "number",
    "obj", "serve", "string",
]
