"""Standalone Code Context Graph core, vendored from CCG under Apache-2.0.

This package depends only on Python's standard library and its own modules.
AgentFlow integrations live outside this package.
"""

from .indexer import index_workspace
from .query import context, impact, imports, search, status

PUBLIC_API_VERSION = "1.0"

__all__ = ["PUBLIC_API_VERSION", "index_workspace", "search", "context", "imports", "impact", "status"]
