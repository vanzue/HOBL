"""Read loss-free 64-bit Windows kernel CSwitch/PMC ETLs with inbox ETW, not the host PMU."""
import ctypes as C
import struct
import uuid
from collections import defaultdict, namedtuple


THREAD = uuid.UUID('3d6fa8d1-fe05-11d0-9dda-00c04fd7ba7c').bytes_le
PERF = uuid.UUID('ce1dbfb4-137e-4da6-87b0-3f59aa102cbc').bytes_le
U16, U32, I64, PTR = C.c_uint16, C.c_uint32, C.c_int64, C.c_void_p
Run = namedtuple('Run', 'cpu tid start end left right')


class Header(C.Structure):  # TRACE_LOGFILE_HEADER, including its legacy GUID union
    _fields_ = [('version_fields', U32 * 3), ('cpus', U32), ('end', I64), ('buffer_fields', U32 * 4),
                ('start_buffers', U32), ('pointer_size', U32), ('events_lost', U32), ('mhz', U32),
                ('names', PTR * 2), ('time_zone', C.c_byte * 172), ('boot', I64), ('frequency', I64),
                ('start', I64), ('clock', U32), ('buffers_lost', U32)]


class Logfile(C.Structure):  # EVENT_TRACE_LOGFILEW; the legacy CurrentEvent is unused
    _fields_ = [('path', C.c_wchar_p), ('logger', PTR), ('current_time', I64), ('buffers_read', U32),
                ('mode', U32), ('current_event', C.c_byte * 88), ('header', Header), ('buffer_cb', PTR),
                ('buffer_info', U32 * 3), ('event_cb', PTR), ('kernel', U32), ('context', PTR)]


class Record(C.Structure):  # EVENT_RECORD, 64-bit consumer (ARM64 or x64 controller)
    _fields_ = [('size', U16), ('type', U16), ('flags', U16), ('property', U16), ('thread', U32),
                ('process', U32), ('ts', I64), ('provider', C.c_ubyte * 16), ('id', U16), ('version', C.c_ubyte),
                ('channel', C.c_ubyte), ('level', C.c_ubyte), ('op', C.c_ubyte), ('task', U16),
                ('keyword', I64), ('cpu_time', I64), ('activity', C.c_byte * 16), ('cpu', U16),
                ('logger', U16), ('ext_count', U16), ('length', U16), ('ext', PTR), ('data', PTR), ('context', PTR)]


def snapshots(r, expected_count=None):
    vals = None
    for i in range(r.ext_count):
        _, kind, _, size, addr = struct.unpack('<4HQ', C.string_at(r.ext + 16 * i, 16))
        if kind == 8:  # EVENT_HEADER_EXT_TYPE_PMC_COUNTERS
            if vals is not None or not addr or size < 16 or size % 8 != 0:
                raise ValueError(f'Unexpected PMC snapshot layout: size={size}')
            n = size // 8
            if expected_count is not None and n != expected_count:
                raise ValueError(f'Expected {expected_count} 64-bit PMC slots, got {n}')
            vals = struct.unpack(f'<{n}Q', C.string_at(addr, size))
    return vals


def playback(path, raw, consume):
    if C.sizeof(PTR) != 8 or C.sizeof(Logfile) != 448 or C.sizeof(Record) != 112:
        raise RuntimeError('A 64-bit Windows ETW consumer is required')
    etw = C.WinDLL('advapi32', use_last_error=True)
    etw.OpenTraceW.argtypes = [C.POINTER(Logfile)]
    etw.OpenTraceW.restype = C.c_uint64
    etw.ProcessTrace.argtypes = [C.POINTER(C.c_uint64), U32, PTR, PTR]
    etw.ProcessTrace.restype = U32
    etw.CloseTrace.argtypes = [C.c_uint64]
    errors = []

    @C.WINFUNCTYPE(None, C.POINTER(Record))
    def callback(ptr):
        if not errors:
            try:
                consume(ptr.contents)
            except Exception as exc:
                errors.append(exc)  # exceptions cannot propagate across an unmanaged callback

    log = Logfile(path=str(path), mode=0x10000000 | (0x1000 if raw else 0), event_cb=C.cast(callback, PTR))
    handle = C.c_uint64(etw.OpenTraceW(C.byref(log)))
    if handle.value == 2**64 - 1:
        raise C.WinError(C.get_last_error())
    try:
        h = log.header
        if h.clock & 3 != 1 or h.events_lost or h.buffers_lost or h.frequency <= 0:
            raise ValueError(f'ETL clock/loss: clock={h.clock}, events={h.events_lost}, buffers={h.buffers_lost}')
        rc = etw.ProcessTrace(C.byref(handle), 1, None, None)
        if rc:
            raise C.WinError(rc)
        if errors:
            raise errors[0]
        return h
    finally:
        etw.CloseTrace(handle)


class Trace:
    def __init__(self, path, pid, tids, pmc=True):
        self.names, self.status = [], defaultdict(dict)
        self.runs, self.gaps = defaultdict(list), defaultdict(list)
        self.anchors = []
        self.sampled_profiles = 0
        seen, owned, running = set(), {}, {}
        for raw in (True, False):
            first = last = None
            count = 0

            def event(r):
                nonlocal first, last, count
                op = r.op
                if op not in (1, 2, 3, 4, 36, 46, 48, 49):
                    return
                provider = bytes(r.provider)
                if raw and provider == PERF and op == 46:
                    self.sampled_profiles += 1
                elif raw and provider == PERF and op == 48:
                    data = C.string_at(r.data, r.length)
                    n, = struct.unpack_from('<I', data)
                    names = data[4:].decode('utf-16-le').split('\0')
                    parsed = names[:-1]
                    if (self.names or n < 2 or names[-1] or len(parsed) != n
                            or len(set(parsed)) != n or not {'InstructionRetired', 'CycleCount'} <= set(parsed)):
                        raise ValueError(f'Unexpected/repeated ETL PMC configuration: {names}')
                    self.names = parsed
                elif raw and provider == PERF and op == 49:
                    data = C.string_at(r.data, r.length)
                    cpu, n = struct.unpack_from('<II', data)
                    if len(data) != 8 + n * 12:
                        raise ValueError('Unexpected PmcCorruptionStatus layout')
                    for source, last_good in struct.iter_unpack('<IQ', data[8:]):
                        old = self.status[cpu].get(source, 0)
                        self.status[cpu][source] = min(old, last_good) if old and last_good else old or last_good
                elif provider == THREAD and op == 36:
                    if r.length < 8:
                        raise ValueError('Short CSwitch')
                    new, prev = struct.unpack('<II', C.string_at(r.data, 8))
                    cpu = r.cpu if r.flags & 0x0200 else r.cpu & 255
                    last = (r.ts, cpu, new, prev)
                    if first is None:
                        first = last
                    count += 1
                    if not raw:
                        return
                    prior = running.get(cpu)
                    target_in = new in tids and owned.get(new) == pid
                    target_out = prev in tids and (owned.get(prev) == pid or (prior and prior[2] == prev))
                    pair = snapshots(r, len(self.names) if self.names else None) if target_in or target_out else None
                    if prior:
                        a, expected, target, left = prior
                        if prev != expected:
                            for t in {target, prev if target_out else None} - {None}:
                                self.gaps[t].append((a, r.ts))
                        elif target is not None:
                            self.runs[target].append(Run(cpu, target, a, r.ts, left, pair))
                    running[cpu] = (r.ts, new, new if target_in else None, pair)
                elif raw and provider == THREAD and op in (1, 2, 3, 4) and r.length >= 8:
                    p, t = struct.unpack('<II', C.string_at(r.data, 8))
                    if t in tids:
                        if op in (1, 3):
                            owned[t] = p
                            if p == pid:
                                seen.add(t)
                        elif owned.get(t) == p:
                            owned.pop(t)

            h = playback(path, raw, event)
            if not count:
                raise ValueError('ETL has no CSwitch records')
            self.anchors.append((first, last, count))
        (a, b, n), (c, d, m) = self.anchors
        self.offset = c[0] - a[0]  # 100-ns FILETIME minus raw QPC on this platform
        if (bool(self.names) != pmc or seen != set(tids) or h.frequency != 10_000_000 or n != m
                or a[1:] != c[1:] or b[1:] != d[1:] or d[0] - b[0] != self.offset):
            raise ValueError('ETL PMC configuration, thread ownership, or first/last QPC/UTC anchors not verified')
        self.start, self.end = h.start - self.offset, h.end - self.offset
        self.frequency = h.frequency
        self.cpus = h.cpus
        for tid, runs in self.runs.items():
            runs.sort(key=lambda r: r.start)
            if any(r.end < r.start for r in runs) or any(x.end > y.start for x, y in zip(runs, runs[1:])):
                raise ValueError(f'Nonmonotone or overlapping scheduler slices for TID {tid}')
