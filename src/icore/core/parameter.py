from dataclass import dataclass
from enum import StrEnum
from .state import State


@dataclass(frozen=True)
class Verify:
    """Verification policy: how success of a parameter set or an actuator action
    is established.

    Use the constructors; the framework evaluates the policy after the
    driver call returned (and keeps polling / waiting for actuators).

    Attributes:
        kind: ``none``, ``ack``, ``readback``, ``equality``,
            ``tolerance``, ``hw_event`` or ``custom``.
        abs_tol: Absolute tolerance (readback / tolerance).
        rel_tol: Relative tolerance (readback / tolerance).
        event: Hardware event name (``hw_event``).
        fn: Callable ``fn(component, value) -> bool`` (``custom``).

    Discussion: toleraance should be adjustable.
    """

    kind: str = "ack"
    abs_tol: float = 0.0
    rel_tol: float = 0.0
    event: str | None = None
    fn: Callable | None = None

    @classmethod
    def none(cls) -> "Verify":
        """Trust the call, no check at all."""
        return cls("none")

    @classmethod
    def ack(cls) -> "Verify":
        """The driver call returning without error is success."""
        return cls("ack")

    @classmethod
    def readback(cls, abs=0.0, rel=0.0) -> "Verify":
        """Read the value back and compare (default: exact)."""
        return cls("readback", abs, rel)

    @classmethod
    def equality(cls) -> "Verify":
        """Read back and require exact equality."""
        return cls("equality")

    @classmethod
    def tolerance(cls, abs=0.0, rel=0.0) -> "Verify":
        """Read back and require ``|rb - v| <= abs + rel * |v|``."""
        return cls("tolerance", abs, rel)

    @classmethod
    def hw_event(cls, name: str) -> "Verify":
        """Wait for a hardware event reported by ``hw_event()``."""
        return cls("hw_event", event=name)

    @classmethod
    def custom(cls, fn: Callable) -> "Verify":
        """Call ``fn(component, value)``; a falsy result is failure."""
        return cls("custom", fn=fn)


@dataclass(frozen=True)
class ParameterType:
    """The way a parameter is handled:
    Attribute:
        mode: ``volatile'', ``persistent'', ``actuator''

    volatile: to be initialized at initialization of the component.
    persistent: stored in the persistent momory on the device, to be queried
      at initialization of the component.
    actuator: reaching the value may take time.
    """

    mode: str

    @classmethod
    def volatile(cls):
        return cls("volatile")

    @classmethod
    def persistent(cls):
        return cls("persistent")

    @classmethod
    def actuator(cls):
        return cls("actuator")


class Parameter:
    """A typed, validated parameter of a component.

    Reading it on an instance returns the last known value; writing
    goes through ``component.set(name=value)`` so that the command
    pipeline (admission, verification, reservation) always applies.
    The driver implements ``write_<name>(value)`` and, if verification
    needs it, ``read_<name>()``.

    Args:
        type: Python type used to convert and check values.
        unit: Physical unit (documentation, GUI).
        range: ``(low, high)`` limits.
        choices: Allowed values.
        default: Initial value.
        kind: ``"volatile"`` (pushed by software at every
            initialisation), ``"persistent"`` (lives on the device,
            read at initialisation, never silently overwritten) or
            ``"actuator"`` (needs time; may fail to reach the target).
        verify: A :class:`Verify` policy.
        timeout: Seconds to wait for an actuator to settle.
        effect: Effect class used by admission (``"configure"``,
            ``"disturbs"``, ...).
        states: Lifecycle states in which the parameter may be set.
    """

    def __init__(self, type, *, unit: str|None=None, range=None,
                 choices=None, default=None, kind: str="volatile",
                 verify: Verify=Verify.ack(),
                 timeout: float|None=None, effect: str="configure",
                 states=("IDLE",), read=True, write=True):
        if kind not in ("volatile", "persistent", "actuator"):
            raise ValueError(kind)
        self.type = type
        self.unit = unit
        self.range = range
        self.choices = choices
        self.default = default
        self.read = read
        self.write = write
        self.kind = kind if write else ParameterType.persistent())
        self.verify = verify
        self.timeout = timeout
        self.effect = effect
        self.states = frozenset(states)
        self.name = None

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, inst, owner=None):
        if inst is None:
            return self
        return inst._values.get(self.name, self.default)

    def __set__(self, inst, value):
        raise AttributeError(
            f"use component.set({self.name}=...) so the command "
            f"pipeline applies")

    def validate(self, v):
        """Convert and check a value.

        Returns:
            The converted value.

        Raises:
            ValueError: If conversion, range or choices check fails.
        """
        try:
            v = self.type(v)
        except (TypeError, ValueError):
            raise ValueError(f"{self.name}: cannot convert {v!r} to "
                             f"{self.type.__name__}")
        if self.range is not None and not (
                self.range[0] <= v <= self.range[1]):
            raise ValueError(f"{self.name}={v} outside "
                             f"{tuple(self.range)}")
        if self.choices is not None and v not in self.choices:
            raise ValueError(f"{self.name}={v!r} not in "
                             f"{tuple(self.choices)}")
        return v
