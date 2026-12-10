"""Program icons as PNG pictures, for the program lists and the monitor.

An icon source is a file path, optionally followed by ",index" (as in the registry's DisplayIcon).
Programs, shortcuts and DLLs give their own icon (or the one Windows shows for the file); a .png
(a Store app's logo, a browser extension's icon) is sent as it is. Pictures are kept in memory.
"""
import ctypes
import os
import re
import struct
import threading
import zlib
from ctypes import wintypes

_u32 = ctypes.WinDLL("user32")
_g32 = ctypes.WinDLL("gdi32")
_sh = ctypes.WinDLL("shell32")

_u32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                      wintypes.UINT, wintypes.UINT]
_u32.PrivateExtractIconsW.restype = wintypes.UINT
_u32.DestroyIcon.argtypes = [wintypes.HICON]


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class _BMI(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
                ("colors", wintypes.DWORD * 2)]


class _SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", wintypes.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260), ("szTypeName", wintypes.WCHAR * 80)]


_u32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
_g32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                           ctypes.POINTER(_BMI), wintypes.UINT]
_g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_u32.GetDC.restype = wintypes.HDC
_u32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_sh.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_SHFILEINFOW), wintypes.UINT,
                               wintypes.UINT]
_sh.SHGetFileInfoW.restype = ctypes.c_size_t

_cache, _lock = {}, threading.Lock()
MAX_PNG = 512 * 1024  # a logo bigger than this is not an icon


def _png(width, height, rgba):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def _bits(dc, bmp, w, h):
    bmi = _BMI()
    bmi.biSize, bmi.biWidth, bmi.biHeight = 40, w, -h  # top-down rows
    bmi.biPlanes, bmi.biBitCount = 1, 32
    buf = ctypes.create_string_buffer(w * h * 4)
    if not _g32.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(bmi), 0):
        return None
    return buf.raw


def _icon_png(hicon, size):
    """An HICON as PNG bytes (BGRA with alpha; old icons without alpha get it from their mask)."""
    info = _ICONINFO()
    if not _u32.GetIconInfo(hicon, ctypes.byref(info)):
        return None
    dc = _u32.GetDC(None)
    try:
        if not info.hbmColor:
            return None
        color = _bits(dc, info.hbmColor, size, size)
        if not color:
            return None
        px = bytearray(color)
        if not any(px[3::4]):  # no alpha channel: opaque where the mask is black
            mask = _bits(dc, info.hbmMask, size, size) or b""
            for i in range(size * size):
                px[i * 4 + 3] = 0 if mask[i * 4:i * 4 + 1] not in (b"", b"\x00") else 255
        px[0::4], px[2::4] = px[2::4], px[0::4]  # BGRA to RGBA
        return _png(size, size, bytes(px))
    finally:
        _u32.ReleaseDC(None, dc)
        for b in (info.hbmColor, info.hbmMask):
            if b:
                _g32.DeleteObject(b)


def split_source(source):
    """'C:\\x\\app.exe,-101' -> ('C:\\x\\app.exe', -101)."""
    source = os.path.expandvars(str(source or "").strip())
    m = re.match(r'^"?(.*?)"?\s*,\s*(-?\d+)$', source)
    path, index = (m.group(1), int(m.group(2))) if m else (source.strip('"'), 0)
    return path.strip().strip('"'), index


def png(source, size=32):
    """PNG bytes of the icon, or None."""
    size = max(16, min(64, int(size)))
    key = (source, size)
    with _lock:
        if key in _cache:
            return _cache[key]
    path, index = split_source(source)
    data = None
    if path and os.path.isabs(path) and os.path.isfile(path):
        if path.lower().endswith(".png"):
            try:
                if os.path.getsize(path) <= MAX_PNG:
                    with open(path, "rb") as f:
                        data = f.read()
                    if not data.startswith(b"\x89PNG"):
                        data = None
            except OSError:
                data = None
        else:
            data = _from_file(path, index, size)
    with _lock:
        if len(_cache) > 2000:
            _cache.clear()
        _cache[key] = data
    return data


def _from_file(path, index, size):
    hicon, got = wintypes.HICON(), wintypes.UINT()
    n = _u32.PrivateExtractIconsW(path, index, size, size, ctypes.byref(hicon), ctypes.byref(got), 1, 0)
    if n in (0, 0xFFFFFFFF) or not hicon:
        # no icon of its own (or a shortcut, a document): the one Windows shows for the file
        sfi = _SHFILEINFOW()
        flags = 0x100 | (0x1 if size <= 16 else 0x0)  # SHGFI_ICON | SHGFI_SMALLICON
        if not _sh.SHGetFileInfoW(path, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), flags) or not sfi.hIcon:
            return None
        hicon = wintypes.HICON(sfi.hIcon)
        size = 16 if size <= 16 else 32
    try:
        return _icon_png(hicon, size)
    finally:
        _u32.DestroyIcon(hicon)


def store_logo(folder):
    """A Store app's small logo (a .png in its package folder), or ''."""
    manifest = os.path.join(folder or "", "AppxManifest.xml")
    try:
        with open(manifest, encoding="utf-8", errors="replace") as f:
            text = f.read(400_000)
    except OSError:
        return ""
    m = re.search(r'Square44x44Logo="([^"]+)"', text) or re.search(r"<Logo>([^<]+)</Logo>", text)
    if not m:
        return ""
    rel = m.group(1).replace("/", "\\")
    base, ext = os.path.splitext(os.path.join(folder, rel))
    d, stem = os.path.dirname(base), os.path.basename(base).lower()
    try:
        names = [n for n in os.listdir(d) if n.lower().startswith(stem) and n.lower().endswith(ext.lower() or ".png")]
    except OSError:
        return ""
    if not names:
        return ""

    def rank(n):  # a 32 px picture on its own (no plate) is best, then the 100 % scale
        n = n.lower()
        return (0 if "targetsize-32_altform-unplated" in n else 1 if "targetsize-32" in n
                else 2 if "scale-100" in n else 3 if "targetsize-48" in n else 4, len(n))
    return os.path.join(d, sorted(names, key=rank)[0])


PACKAGES = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"


def family_logo(family):
    """A Store app's logo from its family name (Name_PublisherId), through Windows' package list."""
    import winreg
    name, _, pub = (family or "").rpartition("_")
    if not name or not pub:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PACKAGES) as root:
            i, best = 0, ""
            while True:
                try:
                    full = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                if full.lower().startswith(name.lower() + "_") and full.lower().endswith("_" + pub.lower()):
                    try:
                        with winreg.OpenKey(root, full) as k:
                            folder = winreg.QueryValueEx(k, "PackageRootFolder")[0]
                    except OSError:
                        continue
                    if "_neutral_" not in full.lower() or not best:  # the main package, not a resource pack
                        best = folder
            return store_logo(best) if best else ""
    except OSError:
        return ""
