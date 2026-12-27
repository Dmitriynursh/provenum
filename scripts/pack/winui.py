"""Управление окном установщика и снимки: всё только по дескриптору окна, найденному среди окон своего процесса.

Ничего не нажимает «глобально»: сообщения шлются PostMessage в это окно, снимок делает PrintWindow.
"""
from __future__ import annotations

import ctypes
import struct
import time
import zlib
from ctypes import wintypes
from pathlib import Path

u32, g32 = ctypes.windll.user32, ctypes.windll.gdi32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # размеры окна в настоящих пикселях, без подмены масштабом
except OSError:
    pass
WM_KEYDOWN, WM_KEYUP, WM_CLOSE = 0x100, 0x101, 0x10
VK = {"tab": 0x09, "enter": 0x0D, "esc": 0x1B, "space": 0x20, "shift": 0x10}

u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.IsWindow.argtypes = [wintypes.HWND]
u32.IsIconic.argtypes = [wintypes.HWND]
u32.IsWindowVisible.argtypes = [wintypes.HWND]
u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
g32.CreateCompatibleDC.argtypes = [wintypes.HDC]
g32.CreateCompatibleDC.restype = wintypes.HDC
g32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
g32.DeleteDC.argtypes = [wintypes.HDC]


def windows_of(pid: int) -> list[int]:
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(h, _):
        p = wintypes.DWORD()
        u32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and u32.IsWindowVisible(h):
            found.append(h)
        return True

    u32.EnumWindows(cb, 0)
    return found


def wait_window(pid: int, timeout: float = 20) -> int:
    end = time.time() + timeout
    while time.time() < end:
        w = windows_of(pid)
        if w:
            return w[0]
        time.sleep(0.1)
    raise TimeoutError("окно установщика не появилось")


def title(h: int) -> str:
    b = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(h, b, 512)
    return b.value


def alive(h: int) -> bool:
    return bool(u32.IsWindow(h))


def key(h: int, name: str, shift: bool = False) -> None:
    """Нажатие клавиши: сообщения идут только этому окну."""
    vk = VK[name]
    if shift:  # окно само помнит, что Shift нажат, пока не придёт его отпускание
        u32.PostMessageW(h, WM_KEYDOWN, VK["shift"], 0)
    u32.PostMessageW(h, WM_KEYDOWN, vk, 0)
    u32.PostMessageW(h, WM_KEYUP, vk, 0)
    if shift:
        u32.PostMessageW(h, WM_KEYUP, VK["shift"], 0)


def close(h: int) -> None:
    u32.PostMessageW(h, WM_CLOSE, 0, 0)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def capture(h: int, bg=(0x14, 0x17, 0x20)) -> tuple[int, int, bytes]:
    """Снимок самого окна (PrintWindow), прозрачные места заливаются фоном bg. Возвращает ширину, высоту и RGB."""
    r = wintypes.RECT()
    u32.GetWindowRect(h, ctypes.byref(r))
    w, hh = r.right - r.left, r.bottom - r.top
    dc = g32.CreateCompatibleDC(None)
    bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -hh, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    g32.CreateDIBSection.restype = wintypes.HBITMAP
    g32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    bmp = g32.CreateDIBSection(dc, ctypes.byref(bi), 0, ctypes.byref(bits), None, 0)
    old = g32.SelectObject(dc, bmp)
    buf = (ctypes.c_ubyte * (w * hh * 4)).from_address(bits.value)
    ctypes.memset(bits, 0, w * hh * 4)
    ok = u32.PrintWindow(h, dc, 2)
    raw = bytes(buf)
    g32.SelectObject(dc, old)
    g32.DeleteObject(bmp)
    g32.DeleteDC(dc)
    if not ok:
        raise RuntimeError("PrintWindow не удался")
    out = bytearray(w * hh * 3)
    br, bgc, bb = bg
    for i in range(w * hh):
        b, g, r_, a = raw[i * 4:i * 4 + 4]
        # PrintWindow отдаёт либо готовый непрозрачный кадр (a=255), либо предумноженные цвета с альфой
        if a == 255:
            out[i * 3:i * 3 + 3] = bytes((r_, g, b))
        elif a == 0 and not (r_ or g or b):
            out[i * 3:i * 3 + 3] = bytes(bg)
        else:
            k = 255 - a
            out[i * 3:i * 3 + 3] = bytes((min(255, r_ + br * k // 255), min(255, g + bgc * k // 255), min(255, b + bb * k // 255)))
    return w, hh, bytes(out)


def save_png(path: Path, w: int, h: int, rgb: bytes) -> None:
    def chunk(t: bytes, d: bytes) -> bytes:
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def shot(h: int, path: Path) -> None:
    w, hh, rgb = capture(h)
    save_png(path, w, hh, rgb)
