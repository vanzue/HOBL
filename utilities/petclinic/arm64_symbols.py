"""Resolve a HotSpot PC only when the exact PDB names the start of its ARM64 unwind range."""
import bisect
from collections import defaultdict
import re
import struct
import subprocess
import uuid


class HotSpotSymbols:
    def __init__(self, module, image, pdb, pdbutil):
        data = image.read_bytes()
        def u32(i):
            return struct.unpack_from('<I', data, i)[0]
        pe = u32(60)
        machine, count, stamp, _, _, optlen = struct.unpack_from('<HHIIIH', data, pe+4)
        opt = pe+24
        if (data[pe:pe+4], machine, struct.unpack_from('<H', data, opt)[0], stamp, u32(opt+56), u32(opt+64)) != (
                b'PE\0\0', 0xaa64, 0x20b, int(module['stamp'], 16), int(module['size']), int(module['checksum'], 16)):
            raise ValueError('ARM64 PE does not match the ETL image')
        sections = [struct.unpack_from('<4I', data, opt+optlen+40*i+8) for i in range(count)]
        def offset(rva):
            off, = [raw+rva-start for _, start, size, raw in sections if start <= rva < start+size]
            return off
        def directory(n):
            rva, size = struct.unpack_from('<II', data, opt+112+8*n)
            return offset(rva), size
        debug, length = directory(6)
        identities = set()
        for i in range(debug, debug+length, 28):
            kind, size, _, raw = struct.unpack_from('<4I', data, i+12)
            if kind == 2 and data[raw:raw+4] == b'RSDS':
                name = data[raw+24:raw+size].split(b'\0')[0].decode().replace('\\', '/').rsplit('/', 1)[-1]
                identities.add((str(uuid.UUID(bytes_le=data[raw+4:raw+20])), u32(raw+20), name.lower()))
        expected = module['pdb_guid'].lower(), int(module['pdb_age']), module['pdb_name'].lower()
        summary = subprocess.check_output([pdbutil, 'dump', '--summary', pdb], text=True)
        if identities != {expected} or '{'+expected[0]+'}' not in summary.lower() or not re.search(
                rf'\bAge:\s+{expected[1]}\b', summary):
            raise ValueError('ETL, PE RSDS and actual PDB GUID/age do not match')
        pdata, length = directory(3)
        self.ends = {}
        for start, unwind in struct.iter_unpack('<II', data[pdata:pdata+length]):
            if start == unwind == 0:
                continue
            flag = unwind & 3
            words = (unwind >> 2) & 0x7ff if flag else u32(offset(unwind)) & 0x3ffff
            if flag == 3 or not words:
                raise ValueError('Invalid ARM64 runtime function')
            self.ends[start] = start + 4*words
        self.starts = sorted(self.ends)
        self.names = defaultdict(set)
        name = None
        with subprocess.Popen([pdbutil, 'dump', '--publics', pdb], stdout=subprocess.PIPE,
                              text=True, encoding='utf-8', errors='replace') as proc:
            for line in proc.stdout:
                if 'S_PUB32' in line:
                    name = line.partition('`')[2].rpartition('`')[0]
                elif name is not None and 'addr =' in line:
                    m = re.search(r'flags = (.*?), addr = (\d+):(\d+)', line)
                    if m and 'function' in m[1].lower():
                        self.names[sections[int(m[2])-1][1]+int(m[3])].add(name)
                    name = None
            if proc.wait():
                raise ValueError('Cannot read PDB function symbols')
        self.base = int(module['base'], 16)

    def lookup(self, address):
        rva = address-self.base
        i = bisect.bisect_right(self.starts, rva)-1
        if i >= 0:
            start = self.starts[i]
            names = self.names.get(start, ())
            if rva < self.ends[start] and len(names) == 1:
                return next(iter(names))
        return ''
