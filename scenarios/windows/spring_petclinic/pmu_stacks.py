"""Join periodic IPs to classic x64/ARM64 StackWalk records in a loss-free kernel ETL."""
import bisect
import ctypes
import struct
import uuid
from collections import defaultdict

if __package__:
    from .pmu_etl import PERF, playback
else:
    from pmu_etl import PERF, playback

STACK = uuid.UUID('def2fe46-7bd6-4b80-bd94-f57fe20d0ce3').bytes_le
IMAGE = uuid.UUID('2cb15d1d-5fc1-11d2-abe1-00a0c911f518').bytes_le
IMAGE_ID = uuid.UUID('b3e675d7-2554-4f18-830b-2762732560de').bytes_le


def collect(path, pid, windows, trace):
    """windows: (label, TID, start QPC, end QPC); never use the sampling ISR's header PID."""
    by_tid = defaultdict(list)
    for label, tid, lo, hi in windows:
        by_tid[tid].append((label, lo, hi))
    samples, stacks, images, pdbs = defaultdict(list), defaultdict(list), set(), defaultdict(set)

    def event(r):
        if r.op not in (3, 10, 32, 36, 46):
            return
        provider = bytes(r.provider)
        if provider == PERF and r.op == 46 and r.length >= 16:
            pc, tid, count, _ = struct.unpack('<QIHH', ctypes.string_at(r.data, 16))
            for label, a, b in by_tid.get(tid, ()):
                if a <= r.ts < b:
                    cpu = r.cpu if r.flags & 0x0200 else r.cpu & 255
                    samples[r.ts, tid].append((label, pc, cpu, count))
        elif provider == STACK and r.op == 32 and r.length >= 24:
            ts, owner, tid = struct.unpack('<QII', ctypes.string_at(r.data, 16))
            if owner == pid and any(a <= ts < b for _, a, b in by_tid.get(tid, ())):
                if (r.length - 16) % 8:
                    raise ValueError('Non-64-bit stack in ARM64 trace')
                stacks[ts, tid].append(struct.unpack(f'<{(r.length-16)//8}Q',
                                       ctypes.string_at(r.data + 16, r.length - 16)))
        elif provider == IMAGE and r.version == 3 and r.op in (3, 10) and r.length >= 58:
            data = ctypes.string_at(r.data, r.length)
            base, size, owner, checksum, stamp = struct.unpack_from('<QQIII', data)
            if owner == pid and data[56:].decode('utf-16-le').rstrip('\0').lower().endswith('\\jvm.dll'):
                images.add((base, size, checksum, stamp))
        elif provider == IMAGE_ID and r.version == 2 and r.op == 36 and r.length > 32:
            data = ctypes.string_at(r.data, r.length)
            base, owner = struct.unpack_from('<QI', data)
            if owner == pid:
                pdbs[base].add((str(uuid.UUID(bytes_le=data[12:28])), struct.unpack_from('<I', data, 28)[0],
                                data[32:].split(b'\0')[0].decode('utf-8', errors='replace')))

    playback(path, True, event)
    starts = {tid: [r.start for r in trace.runs[tid]] for tid in by_tid}
    rows = []
    for (ts, tid), hits in sorted(samples.items()):
        i = bisect.bisect_right(starts[tid], ts) - 1
        for label, pc, cpu, count in hits:
            run = trace.runs[tid][i] if i >= 0 else None
            on_cpu = run is not None and run.cpu == cpu and ts < run.end
            pieces = [s for s in stacks[ts, tid] if s[0] == pc]
            verified = count == 1 and len(hits) == 1 and on_cpu and len(pieces) == 1 and len(pieces[0]) > 1
            # Keep only the segment verified by the sampled leaf. No guess at a kernel/user stitch.
            rows.append(dict(window=label, pid=pid, tid=tid, qpc=ts, cpu=cpu, ip=hex(pc),
                             profile_count=count, on_cpu=on_cpu, verified=verified,
                             frames=' '.join(map(hex, pieces[0])) if verified else ''))
    modules = [dict(pid=pid, base=hex(a), size=size, checksum=hex(check), stamp=hex(stamp),
                    pdb_guid=guid, pdb_age=age, pdb_name=name)
               for a, size, check, stamp in sorted(images) for guid, age, name in sorted(pdbs[a])]
    return rows, modules
