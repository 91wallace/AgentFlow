"""Errors shared across process-launch adapters and runtime without package cycles."""


class SpawnFailure(OSError):
    """The operating system confirmed that no child process was created."""
