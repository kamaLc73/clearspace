"""Fast NTFS scan: read the Master File Table directly (WizTree-style).

Needs administrator rights. Steps:
  1. Read MFT record 0 to find where the MFT lives on disk ($DATA runs) and which
     records are in use ($BITMAP).
  2. Skip every 1 MB block of the MFT that holds no record in use (not even read from disk).
  3. Split the rest into tasks and parse them in parallel worker processes
     (each one reads its own part of the disk), then merge the compact results.

Record layout references: NTFS FILE record header, attribute headers,
$STANDARD_INFORMATION (0x10), $FILE_NAME (0x30), $DATA (0x80), $BITMAP (0xB0).
"""
import ctypes
import heapq
import msvcrt
import os
import struct
import time
from array import array
from concurrent.futures import ProcessPoolExecutor, as_completed
from ctypes import wintypes

FSCTL_GET_NTFS_VOLUME_DATA = 0x00090064
ROOT_FRN = 5
FRN_MASK = 0x0000FFFFFFFFFFFF
BLOCK = 1024 * 1024          # bitmap skip granularity
TASK = 48 * 1024 * 1024      # bytes per worker task
EPOCH_DIFF = 11644473600     # seconds between 1601 and 1970
BIG_FILE = 50 * 1024 * 1024  # files listed in "Largest files"

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
_kernel32.DeviceIoControl.restype = wintypes.BOOL

HDR = struct.Struct("<4sHHQHHHHIIQ")     # FILE record header (first 48 bytes)
ATTR = struct.Struct("<IIBBHHH")         # common attribute header
U16 = struct.Struct("<H")
U32 = struct.Struct("<I")
U64 = struct.Struct("<Q")


class MftUnavailable(Exception):
    pass


def is_ntfs_root(path):
    path = os.path.abspath(path)
    if len(path) != 3 or path[1:] != ":\\":
        return False
    fs = ctypes.create_unicode_buffer(32)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(path, None, 0, None, None, None, fs, 32)
    return bool(ok) and fs.value == "NTFS"


def _open_volume(drive):
    return os.open("\\\\.\\" + drive[:2], os.O_RDONLY | os.O_BINARY)


def _volume_data(fd):
    handle = msvcrt.get_osfhandle(fd)
    out = ctypes.create_string_buffer(128)
    returned = wintypes.DWORD()
    if not _kernel32.DeviceIoControl(handle, FSCTL_GET_NTFS_VOLUME_DATA, None, 0, out, 128,
                                     ctypes.byref(returned), None):
        raise MftUnavailable(f"NTFS volume query failed (error {ctypes.get_last_error()})")
    (_, _, _, _, _, bytes_per_sector, bytes_per_cluster, record_size, _,
     mft_valid, mft_lcn) = struct.unpack_from("<QQQQQIIIIQQ", out.raw)
    return bytes_per_sector, bytes_per_cluster, record_size, mft_valid, mft_lcn


def _fixup(buf, off, rec_size):
    """Apply the update-sequence array; returns False for a torn/corrupt record."""
    usa_ofs, usa_cnt = struct.unpack_from("<HH", buf, off + 4)
    if usa_cnt < 2 or usa_ofs + usa_cnt * 2 > rec_size:
        return False
    usn = buf[off + usa_ofs: off + usa_ofs + 2]
    for i in range(1, usa_cnt):
        end = off + i * 512 - 2
        if end + 2 > off + rec_size:
            break
        if buf[end:end + 2] != usn:
            return False
        src = off + usa_ofs + 2 * i
        buf[end:end + 2] = buf[src:src + 2]
    return True


def _runs(buf, off):
    runs, lcn = [], 0
    while off < len(buf):
        hdr = buf[off]
        if hdr == 0:
            break
        lsz, osz = hdr & 0x0F, hdr >> 4
        length = int.from_bytes(buf[off + 1: off + 1 + lsz], "little")
        if osz:
            lcn += int.from_bytes(buf[off + 1 + lsz: off + 1 + lsz + osz], "little", signed=True)
            runs.append((lcn, length))
        else:
            runs.append((None, length))  # sparse
        off += 1 + lsz + osz
    return runs


def _read_at(fd, offset, size):
    os.lseek(fd, offset, os.SEEK_SET)
    data = bytearray()
    while len(data) < size:
        chunk = os.read(fd, size - len(data))
        if not chunk:
            break
        data += chunk
    return data


# ---------------------------------------------------------------- record parsing (runs in workers)

def parse_records(buf, rec_size, first_frn, count, bitmap, bm_first):
    """Parse `count` records starting at record `first_frn`.

    Ordinary files (name and size in their own record) are summed up here, per parent
    folder, so the main process never touches them one by one:
      agg:  parent -> [bytes, file count, top files heap of (size, name, mtime)]
      ext:  file-type group -> [bytes, count]
      big:  [(size, parent, name, mtime)] for files over BIG_FILE
    Every other in-use record (folders, extension records, files whose size lives
    elsewhere) comes back as compact parallel arrays: target, parent (-1 none),
    size (-1 none), mtime (-1 none), base flags (1 in use, 2 directory; 0 for
    extension records), name rank (0 none, 1 POSIX, 3 Win32) and names.
    """
    from clearspace.analyze.scanner import EXT_TO_GROUP, TOP_FILES_PER_DIR  # lazy: scanner imports this module
    heappush, heapreplace = heapq.heappush, heapq.heapreplace
    agg, ext, big = {}, {}, []
    tg, pa, sz, mt = array("q"), array("q"), array("q"), array("d")
    fl, rk, names = bytearray(), bytearray(), []
    hdr_unpack, attr_unpack = HDR.unpack_from, ATTR.unpack_from
    u16, u32, u64 = U16.unpack_from, U32.unpack_from, U64.unpack_from
    for i in range(count):
        frn = first_frn + i
        b = frn - bm_first
        if not (bitmap[b >> 3] >> (b & 7)) & 1:
            continue
        off = i * rec_size
        if buf[off:off + 4] != b"FILE" or not buf[off + 22] & 1:
            continue
        if not _fixup(buf, off, rec_size):
            continue
        (_, _, _, _, _, _, attr_ofs, rflags, in_use, _, base) = hdr_unpack(buf, off)
        base &= FRN_MASK
        parent = size = -1
        mtime = -1.0
        rank = 0
        name = None
        a = off + attr_ofs
        end = off + min(in_use, rec_size)
        while a + 16 <= end:
            atype, alen, nonres, name_len, _, _, _ = attr_unpack(buf, a)
            if atype == 0xFFFFFFFF or alen == 0:
                break
            if atype == 0x30 and not nonres:
                v = a + u16(buf, a + 20)[0]
                ns = buf[v + 65]
                if ns != 2:  # skip DOS 8.3 short names
                    r = 3 if ns in (1, 3) else 1
                    if r > rank:
                        nlen = buf[v + 64]
                        name = buf[v + 66: v + 66 + 2 * nlen].decode("utf-16-le", "replace")
                        parent = u64(buf, v)[0] & FRN_MASK
                        rank = r
            elif atype == 0x10 and not nonres:
                ft = u64(buf, a + u16(buf, a + 20)[0] + 8)[0]
                mtime = ft / 10_000_000 - EPOCH_DIFF if ft else 0.0
            elif atype == 0x80 and name_len == 0:
                if not nonres:
                    size = u32(buf, a + 16)[0]
                elif u64(buf, a + 16)[0] == 0:  # first extent holds the real size
                    size = u64(buf, a + 48)[0]
            a += alen
        if not base and not rflags & 2 and name is not None and size >= 0:
            entry = agg.get(parent)
            if entry is None:
                agg[parent] = [size, 1, [(size, name, mtime)]]
            else:
                entry[0] += size
                entry[1] += 1
                top = entry[2]
                if len(top) < TOP_FILES_PER_DIR:
                    heappush(top, (size, name, mtime))
                elif size > top[0][0]:
                    heapreplace(top, (size, name, mtime))
            dot = name.rfind(".")
            group = EXT_TO_GROUP.get(name[dot:].lower(), "Other") if dot > 0 else "Other"
            acc = ext.get(group)
            if acc is None:
                ext[group] = [size, 1]
            else:
                acc[0] += size
                acc[1] += 1
            if size > BIG_FILE:
                big.append((size, parent, name, mtime))
            continue
        tg.append(base if base else frn)
        pa.append(parent)
        sz.append(size)
        mt.append(mtime)
        fl.append(0 if base else (1 | (2 if rflags & 2 else 0)))
        rk.append(rank)
        names.append(name)
    return (tg.tobytes(), pa.tobytes(), sz.tobytes(), mt.tobytes(), bytes(fl), bytes(rk), names,
            agg, ext, big)


_worker_fd = {}


def _worker_task(drive, disk_offset, nbytes, rec_size, first_frn, bitmap, bm_first):
    """Worker process: read one span of the MFT from disk and parse it."""
    fd = _worker_fd.get(drive)
    if fd is None:
        fd = _worker_fd[drive] = _open_volume(drive)
    buf = _read_at(fd, disk_offset, nbytes)
    return nbytes, parse_records(buf, rec_size, first_frn, len(buf) // rec_size, bitmap, bm_first)


# ---------------------------------------------------------------- scan

class MftScan:
    """Reads the MFT of one NTFS drive into flat arrays indexed by file record number."""

    def __init__(self, drive_root, progress=None, cancelled=lambda: False, workers=None):
        self.root = os.path.abspath(drive_root)
        self.progress = progress or (lambda done, total: None)
        self.cancelled = cancelled
        self.workers = workers if workers is not None else min(8, os.cpu_count() or 4)
        self.timing = {}
        self.stats = {}

    def run(self):
        t0 = time.perf_counter()
        try:
            fd = _open_volume(self.root)
        except OSError as e:
            raise MftUnavailable(f"Cannot open the drive directly ({e.strerror}). Run as administrator.")
        try:
            self.timing["open"] = time.perf_counter() - t0
            sector, cluster, rec_size, mft_size, mft_lcn = _volume_data(fd)
            if rec_size > cluster:
                raise MftUnavailable("Cluster size smaller than a file record (not supported)")
            self.rec_size = rec_size
            rec0 = _read_at(fd, mft_lcn * cluster, max(rec_size, sector))
            if rec0[:4] != b"FILE" or not _fixup(rec0, 0, rec_size):
                raise MftUnavailable("Unexpected MFT layout")
            data_runs, bitmap = self._layout(fd, rec0, cluster)
            if sum(length for _, length in data_runs) * cluster < mft_size:
                raise MftUnavailable("MFT is split across extension records (not supported yet)")
        finally:
            os.close(fd)
        self.n = n = mft_size // rec_size
        bitmap = bytes(bitmap) + bytes(max(0, (n + 7) // 8 - len(bitmap)) + 1)
        self._bitmap = bitmap
        tasks = self._tasks(data_runs, cluster, mft_size, bitmap)
        self.timing["layout"] = time.perf_counter() - t0
        a = time.perf_counter()
        self._alloc(n)
        self.timing["alloc"] = time.perf_counter() - a
        self._execute(tasks)
        self.timing["total"] = time.perf_counter() - t0
        return self

    def _layout(self, fd, rec0, cluster):
        """$DATA runs and the in-use $BITMAP of the MFT itself, from record 0."""
        data_runs = bitmap = None
        a = U16.unpack_from(rec0, 20)[0]
        while a + 16 <= self.rec_size:
            atype, alen, nonres, name_len = ATTR.unpack_from(rec0, a)[:4]
            if atype == 0xFFFFFFFF or alen == 0:
                break
            if name_len == 0 and atype == 0x80 and nonres:
                data_runs = _runs(rec0, a + U16.unpack_from(rec0, a + 32)[0])
            elif name_len == 0 and atype == 0xB0:
                if nonres:
                    length = U64.unpack_from(rec0, a + 48)[0]
                    bm = bytearray()
                    for lcn, count in _runs(rec0, a + U16.unpack_from(rec0, a + 32)[0]):
                        part = bytearray(count * cluster) if lcn is None else _read_at(fd, lcn * cluster, count * cluster)
                        bm += part
                    bitmap = bm[:length]
                else:
                    v = a + U16.unpack_from(rec0, a + 20)[0]
                    bitmap = rec0[v: v + U32.unpack_from(rec0, a + 16)[0]]
            a += alen
        if data_runs is None:
            raise MftUnavailable("MFT data runs not found")
        if bitmap is None:
            bitmap = b"\xff" * ((sum(c for _, c in data_runs) * cluster // self.rec_size + 7) // 8)
        return data_runs, bitmap

    def _tasks(self, runs, cluster, mft_size, bitmap):
        """Spans of the MFT that contain at least one record in use, cut into worker-sized tasks."""
        rec_size = self.rec_size
        per_block = BLOCK // rec_size
        tasks, logical, skipped = [], 0, 0
        for lcn, count in runs:
            run_bytes = min(count * cluster, mft_size - logical)
            if run_bytes <= 0:
                break
            if lcn is not None:
                pos = 0
                span_start = None
                while pos < run_bytes:
                    step = min(BLOCK, run_bytes - pos)
                    f0 = (logical + pos) // rec_size
                    f1 = f0 + step // rec_size
                    b0, b1 = f0 >> 3, (f1 + 7) >> 3
                    used = any(bitmap[b0:b1])
                    if used and span_start is None:
                        span_start = pos
                    if span_start is not None and (not used or pos + step - span_start >= TASK):
                        end = pos + step if used else pos
                        tasks.append((lcn * cluster + span_start, end - span_start, (logical + span_start) // rec_size))
                        span_start = None
                    if not used:
                        skipped += step
                    pos += step
                if span_start is not None:
                    tasks.append((lcn * cluster + span_start, run_bytes - span_start, (logical + span_start) // rec_size))
            logical += run_bytes
        self.stats = {"mft_bytes": mft_size, "read_bytes": sum(t[1] for t in tasks), "skipped_bytes": skipped,
                      "records": mft_size // rec_size, "tasks": len(tasks), "per_block": per_block}
        return tasks

    def _alloc(self, n):
        self.parent = array("q", bytes(8 * n))
        self.size = array("q", bytes(8 * n))
        self.mtime = array("d", bytes(8 * n))
        self.flags = bytearray(n)          # 1 in use, 2 directory
        self.name_ns = bytearray(n)        # rank of the stored name (prefer Win32)
        self.names = [None] * n
        self.used = array("q")             # base records in use (folders and unusual files)
        self.aggs = []                     # per-task {parent: [bytes, count, top files]}
        self.ext_totals = {}
        self.big = []

    def _execute(self, tasks):
        total = sum(t[1] for t in tasks) or 1
        done = 0
        bitmap_of = self._bitmap_slice
        t = time.perf_counter()
        merge_time = 0.0
        if self.workers > 1 and len(tasks) > 1:
            try:
                with ProcessPoolExecutor(max_workers=self.workers) as pool:
                    futures = [pool.submit(_worker_task, self.root, off, nbytes, self.rec_size, frn,
                                           *bitmap_of(frn, nbytes // self.rec_size))
                               for off, nbytes, frn in tasks]
                    for fut in as_completed(futures):
                        if self.cancelled():
                            for f in futures:
                                f.cancel()
                            raise InterruptedError
                        nbytes, result = fut.result()
                        m = time.perf_counter()
                        self._merge(result)
                        merge_time += time.perf_counter() - m
                        done += nbytes
                        self.progress(done, total)
                self.timing["parse"] = time.perf_counter() - t
                self.timing["merge"] = merge_time
                self.stats["mode"] = f"parallel x{self.workers}"
                return
            except InterruptedError:
                raise
            except Exception as e:  # e.g. processes not allowed: parse in this process instead
                self.stats["parallel_error"] = repr(e)
                self._alloc(self.n)
                done = 0
        fd = _open_volume(self.root)
        try:
            for off, nbytes, frn in tasks:
                if self.cancelled():
                    raise InterruptedError
                buf = _read_at(fd, off, nbytes)
                self._merge(parse_records(buf, self.rec_size, frn, len(buf) // self.rec_size,
                                          *bitmap_of(frn, nbytes // self.rec_size)))
                done += nbytes
                self.progress(done, total)
        finally:
            os.close(fd)
        self.timing["parse"] = time.perf_counter() - t
        self.stats["mode"] = "single process"

    def _bitmap_slice(self, first_frn, count):
        b0 = first_frn >> 3
        return self._bitmap[b0: ((first_frn + count + 7) >> 3) + 1], b0 << 3

    def _merge(self, result):
        tg, pa, sz, mt, fl, rk, names, agg, ext, big = result
        self.aggs.append(agg)
        self.big.extend(big)
        for g, (b, c) in ext.items():
            acc = self.ext_totals.get(g)
            if acc is None:
                self.ext_totals[g] = [b, c]
            else:
                acc[0] += b
                acc[1] += c
        tg, pa, sz, mt = array("q", tg), array("q", pa), array("q", sz), array("d", mt)
        parent, size, mtime, flags = self.parent, self.size, self.mtime, self.flags
        name_ns, all_names, used, n = self.name_ns, self.names, self.used, self.n
        for i in range(len(tg)):
            t = tg[i]
            if t >= n:
                continue
            f = fl[i]
            if f:
                flags[t] |= f
                used.append(t)
            r = rk[i]
            if r > name_ns[t]:
                name_ns[t] = r
                all_names[t] = names[i]
                parent[t] = pa[i]
            s = sz[i]
            if s >= 0:
                size[t] = s
            m = mt[i]
            if m >= 0:
                mtime[t] = m
