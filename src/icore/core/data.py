"""Data model: descriptors, headers, packets and loss accounting.

This module is pure data and pure functions. It knows nothing about
threads, components or connections, so it can be used by writers,
analysis tools and remote transports alike.

Conventions
-----------
Every item of a *counter stream* has an acquisition id; every item of a
*time stream* has a timestamp. The accounting invariant of a counter
header, checked at every emit and every delivery, is::

    number_of_acquisitions == n_items + n_stripped
                              + count(lost) + count(rejected)

``lost``
    Never delivered (driver overrun, connection drop, incomplete
    group, ...).
``rejected``
    Acquired but removed by a processing step.
``n_stripped``
    Present but invalid, removed by a connection that does not
    forward invalid data.
``invalid``
    Spans the producer marked invalid. Informational: items still
    present in the payload remain flagged by these spans.

Units of :class:`Gap` and :class:`Span`: domains ``"acquisition"`` and
``"trigger"`` count ids. In domain ``"time"`` a Gap has ``first`` = ns
timestamp of its first item and ``count`` = number of items, while a
Span has ``first`` = start in ns and ``count`` = duration in ns.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping

import numpy as np


class AccountingError(ValueError):
    """A header or packet violates the accounting invariants."""


# ----------------------------------------------------------------- ranges
@dataclass(frozen=True)
class _Range:
    """Common shape of :class:`Gap` and :class:`Span`.

    Attributes:
        first: First id (or ns timestamp, see module docs).
        count: Number of ids (or items / ns, see module docs).
        domain: ``"acquisition"``, ``"trigger"`` or ``"time"``.
        cause: Short machine-readable reason, e.g. ``"driver_overrun"``.
    """

    first: int
    count: int
    domain: str
    cause: str


class Gap(_Range):
    """Items that exist in the index span but were never delivered."""


class Span(_Range):
    """A range marked invalid: data delivered but not to be used."""


def count(ranges) -> int:
    """Return the summed ``count`` of an iterable of gaps or spans."""
    return sum(r.count for r in ranges)


def runs(sorted_ints) -> list[tuple[int, int]]:
    """Collapse sorted integers into ``(first, count)`` runs.

    Args:
        sorted_ints: Increasing integers.

    Returns:
        One ``(first, count)`` tuple per run of consecutive values.
    """
    out: list[tuple[int, int]] = []
    for v in sorted_ints:
        v = int(v)
        if out and out[-1][0] + out[-1][1] == v:
            out[-1] = (out[-1][0], out[-1][1] + 1)
        else:
            out.append((v, 1))
    return out


@dataclass(frozen=True)
class SegmentMark:
    """A context change inside a stream, e.g. a new scan position.

    Attributes:
        at: Trigger id, acquisition id or ns, according to ``domain``.
        domain: Unit of ``at``.
        context: Free-form description of the new segment.
    """

    at: int
    domain: str
    context: Mapping = field(default_factory=dict)


# <<-- needed?
@dataclass(frozen=True)
class ProcRecord:
    """One processing step recorded in a header's provenance."""

    name: str
    info: Mapping = field(default_factory=dict)


# ---------------------------------------------------------------- triggers
@dataclass(frozen=True)
class TriggerMap:
    """Relation between a stream's acquisition ids and trigger ids.

    Acquisition ``a`` happens on trigger
    ``phase + stride * (a // per_trigger)``.

    Attributes:
        domain: Name of the trigger domain (one trigger controller).
        stride: One acquisition every ``stride`` triggers.
        phase: Index of the used trigger within the stride.
        per_trigger: Acquisitions following a single trigger (bursts).
    """

    domain: str
    stride: int = 1
    phase: int = 0
    per_trigger: int = 1

    def trigger_of(self, a: int) -> int:
        """Return the trigger id of acquisition ``a``."""
        return self.phase + self.stride * (int(a) // self.per_trigger)

    def sub_of(self, a: int) -> int:
        """Return the index of acquisition ``a`` within its trigger."""
        return int(a) % self.per_trigger


# -------------------------------------------------------------- timestamps
@dataclass(frozen=True, eq=False)
class Timestamps:
    """Event times of the items of one packet.

    Use the constructors :meth:`uniform`, :meth:`explicit` and
    :meth:`none` instead of the plain initializer.

    Attributes:
        kind: ``"uniform"``, ``"explicit"`` or ``"none"``.
        t0: First timestamp (uniform), int64 ns since the UTC epoch.
        dt: Spacing in ns (uniform).
        t: One timestamp per item (explicit).
        source: ``"device"``, ``"host_read"`` or ``"host_arrival"``.
        clock_id: Informational id of the clock, e.g. ``"host:pc1"``.
    """

    kind: str = "none"
    t0: int | None = None
    dt: int | None = None
    t: np.ndarray | None = None
    source: str = "host_read"
    clock_id: str | None = None

    @classmethod
    def uniform(cls, t0, dt, **kw) -> "Timestamps":
        """Equidistant items starting at ``t0`` ns with spacing ``dt``."""
        return cls("uniform", t0=int(t0), dt=int(dt), **kw)

    @classmethod
    def explicit(cls, t, **kw) -> "Timestamps":
        """One timestamp (ns) per item."""
        return cls("explicit", t=np.asarray(t, dtype=np.int64), **kw)

    @classmethod
    def none(cls) -> "Timestamps":
        """No timestamps (only allowed in counter streams)."""
        return cls("none")

    def values(self, n: int) -> np.ndarray:
        """Return the timestamps of ``n`` items as an int64 array."""
        if self.kind == "uniform":
            return self.t0 + self.dt * np.arange(n, dtype=np.int64)
        if self.kind == "explicit":
            return self.t
        raise AccountingError("header carries no timestamps")

    def take(self, mask: np.ndarray, n: int) -> "Timestamps":
        """Return explicit timestamps of the items selected by ``mask``."""
        if self.kind == "none":
            return self
        return Timestamps.explicit(self.values(n)[mask],
                                   source=self.source,
                                   clock_id=self.clock_id)


# ------------------------------------------------------------------ index
@dataclass(frozen=True, eq=False)
class CounterIndex:
    """Index of a counter stream: spans of triggers and acquisitions.

    Both spans are half-open ranges that describe what the packet
    *covers*, not only what it contains.

    Attributes:
        first_trigger: First trigger id covered, or None.
        number_of_triggers: Length of the trigger span.
        first_acquisition: First acquisition id covered.
        number_of_acquisitions: Length of the acquisition span.
        lost: Gaps that were never delivered.
        rejected: Gaps removed by processing.
        ids: Explicit ids of the present items if the span has holes.
    """

    first_trigger: int | None
    number_of_triggers: int
    first_acquisition: int
    number_of_acquisitions: int
    lost: tuple = ()
    rejected: tuple = ()
    ids: np.ndarray | None = None


@dataclass(frozen=True, eq=False)
class TimeIndex:
    """Index of a time stream. Time itself is the key.

    Attributes:
        gaps: Known silences or drops, in domain ``"time"``.
    """

    gaps: tuple = ()


# ------------------------------------------------------- descriptor / spec
@dataclass(frozen=True)
class ChannelSpec:
    """Logical description of one channel of a stream.

    Attributes:
        dims: Dimension names without the batch axis, e.g.
            ``("pixel",)``; ``()`` for scalars.
        dtype: Numpy dtype name.
        unit: Physical unit.
        encoding: ``"scalar"``, ``"ndarray"`` or ``"blob:<id>"``.
        #axes: Coordinates per dimension (free-form for now).
    """

    dims: tuple[str, ...]
    dtype: str
    unit: str = ""
    encoding: str = "ndarray"
    #axes: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class StreamDescriptor:
    """Everything that stays constant during one stream.

    It is sent once, in band, as the first item of a stream.

    Attributes:
        stream_id: Unique id of this stream.
        source: Name of the producing component.
        run_id: Id of the experiment run.
        channels: Mapping channel name -> :class:`ChannelSpec`.
        index_kind: ``"counter"`` or ``"time"``.
        trigger_map: Relation to the trigger domain, if any.
        domain: Name of the trigger domain, if any.
        time_source: Where timestamps come from.
        clock_id: Informational id of the clock.
        nominal_period: Expected spacing in s (time streams).
        meta: Device configuration snapshot, driver version, ...
    """

    stream_id: str
    source: str
    run_id: str
    channels: Mapping[str, ChannelSpec]
    index_kind: str
    trigger_map: TriggerMap | None = None
    domain: str | None = None
    time_source: str = "host_read"
    clock_id: str | None = None
    nominal_period: float | None = None
    meta: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class Blob:
    """Opaque payload. The framework only knows the item count.

    Attributes:
        buffer: Any buffer-protocol object.
        n_items: Number of items inside.
        item_nbytes: Fixed item size, if known (enables slicing later).
    """

    buffer: Any
    n_items: int
    item_nbytes: int | None = None


# ------------------------------------------------------------------ header
@dataclass(frozen=True, eq=False)
class Header:
    """Framework-readable part of a packet.

    Attributes:
        stream_id: Id of the stream this packet belongs to.
        n_items: Items actually present in the payload.
        time: Timestamps of the present items.
        index: :class:`CounterIndex` or :class:`TimeIndex`.
        invalid: Spans the producer flagged as invalid.
        segments: Context changes inside this packet.
        n_stripped: Invalid items removed by a connection.
        context: Free-form, never interpreted by the framework.
        provenance: Processing steps applied so far.
    """

    stream_id: str
    n_items: int
    time: Timestamps
    index: CounterIndex | TimeIndex
    invalid: tuple = ()
    segments: tuple = ()
    n_stripped: int = 0
    context: Mapping = field(default_factory=dict)
    provenance: tuple = ()

    @property
    def kind(self) -> str:
        """``"counter"`` or ``"time"``."""
        if isinstance(self.index, CounterIndex):
            return "counter"
        return "time"

    def sort_key(self) -> int:
        """Return a monotonic key: first acquisition id or first time."""
        if self.kind == "counter":
            return self.index.first_acquisition
        return int(self.time.values(self.n_items)[0])

    def item_ids(self) -> np.ndarray:
        """Return the acquisition ids of the present items."""
        idx = self.index
        if idx.ids is not None:
            return idx.ids
        first = idx.first_acquisition
        return np.arange(first, first + self.n_items, dtype=np.int64)

    def invalid_mask(self) -> np.ndarray:
        """Return a boolean mask: True for invalid, present items."""
        mask = np.zeros(self.n_items, dtype=bool)
        if self.n_items == 0 or not self.invalid:
            return mask
        if self.kind == "counter":
            key, dom = self.item_ids(), "acquisition"
        else:
            key, dom = self.time.values(self.n_items), "time"
        for s in self.invalid:
            if s.domain == dom:
                mask |= (key >= s.first) & (key < s.first + s.count)
        return mask


def validate_header(h: Header, desc: StreamDescriptor | None = None):
    """Check a header against the accounting rules.

    Args:
        h: Header to check.
        desc: Stream descriptor; enables the trigger-map check.

    Raises:
        AccountingError: If any invariant is violated.
    """
    idx = h.index
    if h.n_items < 0 or h.n_stripped < 0:
        raise AccountingError("negative item count")
    if h.time.kind == "explicit" and len(h.time.t) != h.n_items:
        raise AccountingError("explicit timestamps do not match n_items")
    if isinstance(idx, CounterIndex):
        _validate_counter(h, idx, desc)
        return
    if h.time.kind == "none" and h.n_items > 0:
        raise AccountingError("time streams need timestamps")
    if any(g.domain != "time" for g in idx.gaps):
        raise AccountingError("time stream gaps must use domain 'time'")
    if any(s.domain != "time" for s in h.invalid):
        raise AccountingError("time stream invalid spans need domain "
                              "'time'")


def _validate_counter(h: Header, idx: CounterIndex, desc):
    """Counter-stream part of :func:`validate_header`."""
    n_acq = idx.number_of_acquisitions
    expected = (h.n_items + h.n_stripped + count(idx.lost)
                + count(idx.rejected))
    if n_acq != expected:
        raise AccountingError(
            f"number_of_acquisitions={n_acq} but n_items={h.n_items} + "
            f"stripped={h.n_stripped} + lost={count(idx.lost)} + "
            f"rejected={count(idx.rejected)} = {expected}")
    holes = h.n_items != n_acq
    if holes and h.n_items > 0:
        if idx.ids is None or len(idx.ids) != h.n_items:
            raise AccountingError(
                "span has holes: explicit ids of length n_items needed")
    if idx.ids is not None:
        if len(idx.ids) != h.n_items:
            raise AccountingError("ids length != n_items")
        if h.n_items:
            lo = idx.first_acquisition
            hi = lo + n_acq
            if (idx.ids.min() < lo or idx.ids.max() >= hi
                    or np.any(np.diff(idx.ids) <= 0)):
                raise AccountingError("ids not increasing or outside span")
    if h.time.kind == "uniform" and holes:
        raise AccountingError("uniform timestamps need a hole-free packet")
    if any(g.domain != "acquisition" for g in idx.lost + idx.rejected):
        raise AccountingError("lost/rejected gaps need domain "
                              "'acquisition'")
    if any(s.domain != "acquisition" for s in h.invalid):
        raise AccountingError("counter stream invalid spans need domain "
                              "'acquisition'")
    tm = desc.trigger_map if desc else None
    if tm is not None and n_acq > 0:
        if idx.first_trigger is None:
            raise AccountingError("trigger map set: first_trigger needed")
        t_first = tm.trigger_of(idx.first_acquisition)
        t_last = tm.trigger_of(idx.first_acquisition + n_acq - 1)
        end = idx.first_trigger + idx.number_of_triggers
        if not (idx.first_trigger <= t_first and t_last < end):
            raise AccountingError(
                f"trigger span [{idx.first_trigger}, {end}) does not "
                f"cover triggers {t_first}..{t_last} of the trigger map")


# ------------------------------------------------------------------ packet
class RefCount:
    """Reference count of a payload buffer.

    The count starts at one (the creator). ``on_zero`` fires when the
    last holder releases, which is how borrowed driver buffers are
    returned. Thread-safe.

    Args:
        on_zero: Optional callable invoked once when the count hits 0.
    """

    def __init__(self, on_zero=None):
        import threading
        self.n = 1
        self._cb = on_zero
        self._lock = threading.Lock()

    def retain(self):
        """Add one holder."""
        with self._lock:
            self.n += 1

    def release(self):
        """Remove one holder; fire ``on_zero`` when none is left."""
        with self._lock:
            self.n -= 1
            if self.n < 0:
                raise RuntimeError("payload released too often")
            fire = self.n == 0 and self._cb is not None
        if fire:
            self._cb()


@dataclass(frozen=True, eq=False)
class Packet:
    """One batch of data: a header and the payload per channel.

    Attributes:
        header: :class:`Header`.
        payload: Channel name -> read-only ndarray with leading batch
            axis, or :class:`Blob`.
        rc: Reference count of the underlying buffers.
    """

    header: Header
    payload: Mapping[str, Any]
    rc: RefCount = field(default_factory=RefCount, repr=False)

    def retain(self):
        """Add a holder of the payload buffers."""
        self.rc.retain()

    def release(self):
        """Release one hold of the payload buffers."""
        self.rc.release()

    def copied(self) -> "Packet":
        """Return an independent copy in framework-owned memory."""
        pl = {}
        for k, v in self.payload.items():
            if isinstance(v, Blob):
                data = bytes(memoryview(v.buffer))
                pl[k] = Blob(data, v.n_items, v.item_nbytes)
            else:
                c = v.copy()
                c.flags.writeable = False
                pl[k] = c
        return Packet(self.header, pl, RefCount())


def check_payload(desc: StreamDescriptor, payload: Mapping[str, Any]) -> int:
    """Check a payload against a descriptor and return its item count.

    Raises:
        AccountingError: On wrong channels, dtypes, shapes or
            inconsistent item counts.
    """
    if set(payload) != set(desc.channels):
        raise AccountingError(
            f"payload channels {sorted(payload)} != stream channels "
            f"{sorted(desc.channels)}")
    n = None
    for name, pl in payload.items():
        spec = desc.channels[name]
        blob_spec = spec.encoding.startswith("blob:")
        if isinstance(pl, Blob):
            if not blob_spec:
                raise AccountingError(f"{name}: blob for non-blob channel")
            cn = pl.n_items
        else:
            if blob_spec:
                raise AccountingError(f"{name}: ndarray for blob channel")
            ndim = 1 if spec.encoding == "scalar" else len(spec.dims) + 1
            if pl.ndim != ndim:
                raise AccountingError(
                    f"{name}: expected {ndim} dims (leading batch axis), "
                    f"got shape {pl.shape}")
            if pl.dtype != np.dtype(spec.dtype):
                raise AccountingError(
                    f"{name}: dtype {pl.dtype} != {spec.dtype}")
            cn = pl.shape[0]
        if n is None:
            n = cn
        elif n != cn:
            raise AccountingError("channels differ in item count")
    return n or 0


def empty_payload(desc: StreamDescriptor) -> dict:
    """Return an item-free payload matching ``desc``."""
    out = {}
    for name, spec in desc.channels.items():
        if spec.encoding.startswith("blob:"):
            out[name] = Blob(b"", 0)
        else:
            ndim = 1 if spec.encoding == "scalar" else len(spec.dims) + 1
            a = np.empty((0,) * ndim, dtype=spec.dtype)
            a.flags.writeable = False
            out[name] = a
    return out


# --------------------------------------------- loss / strip / absorb logic
def to_accounting(h: Header, dropped: bool) -> Header:
    """Reduce a header to an item-free record for later merging.

    Args:
        h: Header of a packet that is not delivered.
        dropped: True if its items were discarded (they become
            ``connection_drop`` gaps); False if the packet is already
            empty, e.g. everything was stripped.

    Returns:
        A header with ``n_items == 0`` that satisfies the invariant.
    """
    n_drop = h.n_items if dropped else 0
    idx = h.index
    extra: tuple = ()
    if isinstance(idx, CounterIndex):
        if n_drop:
            if idx.ids is not None:
                pieces = runs(h.item_ids())
            else:
                pieces = [(idx.first_acquisition, n_drop)]
            extra = tuple(Gap(f, c, "acquisition", "connection_drop")
                          for f, c in pieces)
        new_idx = replace(idx, lost=idx.lost + extra, ids=None)
    else:
        if n_drop:
            t_first = int(h.time.values(h.n_items)[0])
            extra = (Gap(t_first, n_drop, "time", "connection_drop"),)
        new_idx = TimeIndex(idx.gaps + extra)
    return replace(h, n_items=0, index=new_idx,
                   time=Timestamps.explicit([]))


def absorb(recv: Header, accts: list[Header]) -> Header:
    """Merge item-free accounting headers into the next real header.

    Args:
        recv: Header of the packet that will be delivered.
        accts: Accounting headers (see :func:`to_accounting`) of
            earlier, undelivered packets.

    Returns:
        ``recv`` with widened spans and the extra gaps, segments,
        invalid spans and stripped counts of ``accts``.
    """
    if not accts:
        return recv
    segs = tuple(s for a in accts for s in a.segments) + recv.segments
    inv = tuple(s for a in accts for s in a.invalid) + recv.invalid
    n_stripped = recv.n_stripped + sum(a.n_stripped for a in accts)
    if recv.kind != "counter":
        gaps = tuple(g for a in accts for g in a.index.gaps)
        index = TimeIndex(gaps + recv.index.gaps)
        return replace(recv, index=index, invalid=inv, segments=segs,
                       n_stripped=n_stripped)
    hs = [a.index for a in accts] + [recv.index]
    first = min(i.first_acquisition for i in hs)
    end = max(i.first_acquisition + i.number_of_acquisitions for i in hs)
    with_t = [i for i in hs if i.first_trigger is not None]
    if with_t:
        ft = min(i.first_trigger for i in with_t)
        et = max(i.first_trigger + i.number_of_triggers for i in with_t)
    else:
        ft, et = None, 0
    ids, time = recv.index.ids, recv.time
    if recv.n_items != end - first:                  # span now has holes
        ids = recv.item_ids()
        if time.kind == "uniform":
            time = Timestamps.explicit(time.values(recv.n_items),
                                       source=time.source,
                                       clock_id=time.clock_id)
    index = CounterIndex(
        ft, (et - ft) if with_t else 0, first, end - first,
        tuple(g for i in hs for g in i.lost),
        tuple(g for i in hs for g in i.rejected), ids)
    return replace(recv, index=index, time=time, invalid=inv,
                   segments=segs, n_stripped=n_stripped)


def strip_invalid(pkt: Packet) -> Packet:
    """Remove invalid items from a packet.

    Blob payloads are passed whole: the hardware-specific companion
    applies ``header.invalid`` itself.

    Returns:
        The same packet if nothing is invalid, otherwise a new packet
        with explicit ids, explicit timestamps and ``n_stripped`` set.
    """
    h = pkt.header
    if h.n_items == 0 or not h.invalid:
        return pkt
    if any(isinstance(p, Blob) for p in pkt.payload.values()):
        return pkt
    bad = h.invalid_mask()
    if not bad.any():
        return pkt
    keep = ~bad
    idx = h.index
    if isinstance(idx, CounterIndex):
        idx = replace(idx, ids=h.item_ids()[keep])
    nh = replace(h, n_items=int(keep.sum()),
                 n_stripped=h.n_stripped + int(bad.sum()),
                 time=h.time.take(keep, h.n_items), index=idx)
    payload = {}
    for k, v in pkt.payload.items():
        a = v[keep]
        a.flags.writeable = False
        payload[k] = a
    return Packet(nh, payload, RefCount())
