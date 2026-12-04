from enum import StrEnum


class State(StrEnum):
    """Lifecycle states of a component."""

    UNINITIALISED = "UNINITIALISED"
    INITIALISING = "INITIALISING"
    IDLE = "IDLE"
    CONFIGURING = "CONFIGURING"
    READY = "READY"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    ERROR = "ERROR"
    DISCONNECTED = "DISCONNECTED"


#: Allowed state transitions. Only the framework changes states.
TRANSITIONS = {
    S.UNINITIALISED: {S.INITIALISING},
    S.INITIALISING: {S.IDLE, S.ERROR},
    S.IDLE: {S.CONFIGURING, S.ERROR, S.DISCONNECTED},
    S.CONFIGURING: {S.READY, S.IDLE, S.ERROR},
    S.READY: {S.RUNNING, S.STOPPING, S.ERROR, S.DISCONNECTED},
    S.RUNNING: {S.STOPPING, S.ERROR, S.DISCONNECTED},
    S.STOPPING: {S.IDLE, S.ERROR},
    S.ERROR: {S.INITIALISING, S.DISCONNECTED},
    S.DISCONNECTED: {S.INITIALISING},
}


class IllegalTransition(RuntimeError):
    """A state change that is not in :data:`TRANSITIONS`."""
