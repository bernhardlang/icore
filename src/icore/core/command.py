from dataclass import dataclass


@dataclass(frozen=True)
class CommandStatus:
    """The status of a command having been submitted.

    'submitted': The command has been send to the corresponding component.
    'accepted': The command has been received and been verified by the
                corresponding component.
    'completed': The corresponding operation has terminated. The outcome
                 may be queried.

    To be discussed: do we need this in the present form or would be an event
    telling the outcome be enough?
    """

    status: str=""

    @classmethod
    def submitted(cls):
        return cls("submitted")

    @classmethod
    def accepted(cls):
        return cls("accepted")

    @classmethod
    def completed(cls):
        return cls("completed")


@dataclass(frozen=True)
class CommandOutcome:
    """After a command has been completed, its outcome can be queried, returning
    one of the following outcomes.

    'ok': Command completed as expected.
    'target_reached': For actuators, actual value within given tolerance to the
                      target.
    'failed': An error occured.
    'cancelled': The execution of the command was cancelled by a user or program
                 interaction.
    'timed_out': No response from the device or target not reached within the
                 time-out limit.
    """

    outcome: str = ""
    @classmethod
    def ok(cls):
        return cls("ok")

    @classmethod
    def target_reached(cls):
        return cls("target_reached")

    @classmethod
    def failed(cls):
        return cls("failed")

    @classmethod
    def cancelled(cls):
        return cls("cancelled")

    @classmethod
    def timed_out(cls):
        return cls("timed_out")


@dataclass(frozen=True)
class AcquisitionRequest:
    request_id: UUID
    count: int=1
    trigger: TriggerConfig|None=None
    parameters: dict = field(default_factory=dict)


class CommandDef:
    """Declaration produced by :func:`command` and :func:`streaming`.

    Accessed on a component instance it yields a callable that submits
    the command and returns a :class:`Status`; the decorated function
    itself runs later, in the worker thread.
    """

    def __init__(self, fn, *, states, verify, timeout, priority,
                 kind="command", output=None, channels=None):
        self.fn       = fn
        self.effect   = effect
        self.states   = frozenset(states)
        self.verify   = verify
        self.timeout  = timeout
        self.kind     = kind
        self.output   = output
        self.channels = channels
        params = list(inspect.signature(fn).parameters)
        self.wants_ctx = "ctx" in params
        self.argnames = [p for p in params[1:] if p != "ctx"]
        self.priority = priority
        self.name = fn.__name__

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, inst, owner=None):
        if inst is None:
            return self

        def call(*args, origin=None, **kw):
            named = dict(zip(self.argnames, args))
            named.update(kw)
            return inst.submit(self.name, named, origin=origin)
        call.__name__ = self.name
        call.__doc__ = self.fn.__doc__
        return call


def command(*, states=("IDLE",), verify=Verify.ack(), timeout=None,
            priority=100):
    """Declare a method as a command.

    The method runs in the component's worker thread. It may return a
    value, a :class:`Deferred`, or raise. If it has a parameter named
    ``ctx`` it receives a :class:`Context`.

    Args:
        states: Lifecycle states in which the command is allowed.
        verify: Verification policy.
        timeout: Default timeout in seconds.
        priority: Mailbox priority (0 = most urgent);
    """
    def deco(fn):
        return CommandDef(fn, states=states, verify=verify, timeout=timeout,
                          priority=priority)
    return deco


def streaming(*, output=None, channels=None, states=("IDLE",)):
    """Declare a generator method as a streaming acquisition.

    The handler has the signature ``fn(self, req, ctx)``. It arms the
    device, then ``yield``\\ s once (the component becomes READY). Each
    further ``yield`` ends one short step: emit data through
    ``ctx.stream.emit(...)`` and yield. ``yield <seconds>`` tells the
    worker it may sleep that long if nothing happens. Returning ends a
    finite acquisition.

    Args:
        output: Name of the :class:`~icore.streams.Output` used.
        channels: Channels the handler can deliver.
        states: Lifecycle states in which it may be started.
    """
    def deco(fn):
        return CommandDef(fn, states=states, verify=Verify.ack(), timeout=None,
                          priority=None,  output=output, channels=channels)
    return deco


@dataclass(frozen=True)
class Origin:
    """Who issues a command.

    Attributes:
        kind: ``"sequence"``, ``"manual"``, ``"api"`` or ``"system"``.
        token: Reservation token of the issuer, if any.
    """

    kind: str = "api"
    token: str | None = None


@dataclass
class CommandSpec:
    """Serializable description of a command (what a remote node gets).

    Attributes:
        id: Unique command id.
        target: Name of the target component.
        name: Command or parameter-set name.
        args: Arguments.
        origin: Issuer, see :class:`Origin`.
        priority: Mailbox priority, 0 = most urgent.
        timeout: Timeout in seconds, if any.
    """

    id: str
    target: str
    name: str
    args: dict
    origin: Origin
    priority: int = 1
    timeout: float | None = None


@dataclass
class ParamResult:
    """Per-parameter result of a (batched) ``set``.

    Attributes:
        outcome: ``OK``, ``TARGET_REACHED``, ``FAILED``, ``TIMEOUT``
            or ``REJECTED``.
        cause: Human-readable reason if not successful.
        value: Read-back value, if available.
    """

    outcome: str
    cause: str | None = None
    value: Any = None


class CommandFailed(Exception):
    """Raised by ``await status`` / ``status.result()`` on failure.

    Attributes:
        status: The failed :class:`Status` (carries per-parameter
            results in ``status.value`` for batched sets).
    """

    def __init__(self, status: "Status"):
        self.status = status
        sp = status.spec
        super().__init__(f"{sp.target}.{sp.name}: {status.outcome} "
                         f"({status.cause})")


class Status:
    """Handle on a submitted command; awaitable.

    Progress is ``SUBMITTED -> ACCEPTED -> RUNNING -> COMPLETED``. At
    ``COMPLETED`` the ``outcome`` is one of ``OK``, ``TARGET_REACHED``,
    ``FAILED``, ``TIMEOUT``, ``CANCELLED`` or ``REJECTED``. A rejected
    command goes ``SUBMITTED -> COMPLETED`` without side effects.

    ``await status`` and :meth:`result` raise :class:`CommandFailed`
    for any outcome other than ``OK`` / ``TARGET_REACHED``;
    :meth:`settle` and :meth:`settled` never raise.

    Attributes:
        spec: The :class:`CommandSpec`.
        state: Current progress state.
        outcome: Final outcome, None until completed.
        cause: Reason for a non-OK outcome.
        value: Return value (or per-parameter results for ``set``).
        progress: Last progress report, 0..1.
        t: Wall-clock time of each state transition.
        stream: :class:`~icore.data.StreamDescriptor` for acquisitions.
        armed_flag: True once an acquisition is armed.
    """

    def __init__(self, spec: CommandSpec, runtime: "Runtime | None"):
        self.spec = spec
        self.state = "SUBMITTED"
        self.outcome: str | None = None
        self.cause: str | None = None
        self.value: Any = None
        self.progress: float | None = None
        self.t = {"SUBMITTED": time.time()}
        self.stream: StreamDescriptor | None = None
        self.armed_flag = False
        self._rt = runtime
        self._cbs: list[Callable] = []
        self._effect = "configure"
        self._lock = threading.Lock()
        self._cancel_requested = False

    def __repr__(self):
        sp = self.spec
        return (f"<Status {sp.target}.{sp.name} "
                f"{self.state}/{self.outcome}>")

    # ---- framework side
    def _to(self, state):
        self.state = state
        self.t[state] = time.time()

    def _complete(self, outcome, cause=None, value=None):
        """Finish the command (first call wins, thread-safe)."""
        with self._lock:
            if self.state == "COMPLETED":
                return
            self.outcome, self.cause = outcome, cause
            if value is not None:
                self.value = value
            self._to("COMPLETED")

    def _progress(self, x):
        self.progress = x
        for cb in self._cbs:
            cb(x)

    # ---- caller side
    @property
    def done(self) -> bool:
        """True once the command is ``COMPLETED``."""
        return self.state == "COMPLETED"

    @property
    def ok(self) -> bool:
        """True if completed with ``OK`` or ``TARGET_REACHED``."""
        return self.done and self.outcome in OK_OUTCOMES

    def on_progress(self, cb: Callable[[float], None]):
        """Register ``cb(progress)``; called from the worker thread."""
        self._cbs.append(cb)

    def cancel(self):
        """Request cancellation (thread-safe).

        A queued command is cancelled at once; a running one is told
        to stop at its next step.
        """
        self._rt.components[self.spec.target]._cancel(self)

    def result(self, timeout: float = 10.0):
        """Wait (blocking) and return ``value``.

        Raises:
            CommandFailed: Unless the outcome is OK / TARGET_REACHED.
            TimeoutError: If not completed within ``timeout`` s.
        """
        self._rt.run_until(lambda: self.done, timeout)
        if not self.ok:
            raise CommandFailed(self)
        return self.value

    def settle(self, timeout: float = 10.0) -> "Status":
        """Wait (blocking) until completed; never raises on failure."""
        self._rt.run_until(lambda: self.done, timeout)
        return self

    async def _wait(self, pred):
        rt = self._rt
        while not pred():
            if rt.threaded:
                await asyncio.sleep(0.0005)
            elif not rt.step():
                await asyncio.sleep(0.0005)
            else:
                await asyncio.sleep(0)

    async def settled(self) -> "Status":
        """Await completion without raising on failure."""
        await self._wait(lambda: self.done)
        return self

    async def armed(self) -> "Status":
        """Await the armed state of an acquisition (or completion)."""
        await self._wait(lambda: self.armed_flag or self.done)
        return self

    async def _await_ok(self):
        await self._wait(lambda: self.done)
        if not self.ok:
            raise CommandFailed(self)
        return self.value

    def __await__(self):
        return self._await_ok().__await__()


class Context:
    """Handed to command and acquisition handlers.

    Attributes:
        status: Status of the running command.
        stream: :class:`~icore.streams.StreamWriter` (acquisitions).
        request: The :class:`AcquireRequest` (acquisitions).
    """

    def __init__(self, status: Status, stream: StreamWriter | None = None,
                 request=None, abort: threading.Event | None = None):
        self.status, self.stream, self.request = status, stream, request
        self._abort = abort

    def progress(self, x: float):
        """Report progress (0..1) to the status."""
        self.status._progress(x)

    @property
    def cancelled(self) -> bool:
        """True if the command was cancelled or the component halted."""
        return (self.status._cancel_requested or self.status.done
                or (self._abort is not None and self._abort.is_set()))
