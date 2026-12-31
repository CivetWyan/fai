"""Capture the client area of a specific owned, live Factorio child, never the desktop."""
import ctypes as ct
import os
import struct
from ctypes import wintypes as w

if os.name == "nt":
    user = ct.WinDLL("user32", use_last_error=True)
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    CALLBACK = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    enum = bind(user, "EnumWindows", w.BOOL, CALLBACK, w.LPARAM)
    owner = bind(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, ct.POINTER(w.DWORD))
    visible = bind(user, "IsWindowVisible", w.BOOL, w.HWND)
    minimized = bind(user, "IsIconic", w.BOOL, w.HWND)
    rect = bind(user, "GetClientRect", w.BOOL, w.HWND, ct.POINTER(w.RECT))
    close = bind(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    render = bind(user, "PrintWindow", w.BOOL, w.HWND, w.HDC, w.UINT)
    create_dc = bind(gdi, "CreateCompatibleDC", w.HDC, w.HDC)
    create_dib = bind(gdi, "CreateDIBSection", w.HANDLE, w.HDC, ct.c_void_p,
                      w.UINT, ct.POINTER(ct.c_void_p), w.HANDLE, w.DWORD)
    select = bind(gdi, "SelectObject", w.HANDLE, w.HDC, w.HANDLE)
    delete = bind(gdi, "DeleteObject", w.BOOL, w.HANDLE)
    release = bind(gdi, "DeleteDC", w.BOOL, w.HDC)
    dpi = bind(user, "SetThreadDpiAwarenessContext", w.HANDLE, w.HANDLE)


def window(process):
    if os.name != "nt" or not process or process.poll() is not None:
        return None
    matches = []
    dpi(-4)

    @CALLBACK
    def visit(hwnd, _):
        pid, r = w.DWORD(), w.RECT()
        owner(hwnd, ct.byref(pid))
        if pid.value == process.pid and visible(hwnd) and rect(hwnd, ct.byref(r)):
            matches.append((r.right*r.bottom, hwnd, r.right, r.bottom))
        return True
    enum(visit, 0)
    return max(matches)[1:] if matches and process.poll() is None else None


def request_close(process):
    win = window(process)
    if win:
        close(win[0], 0x10, 0, 0)  # WM_CLOSE on this viewer only


def frame(process, publish=None, jpeg=True):
    import cv2
    import numpy as np
    win = window(process)
    if not win:
        raise RuntimeError("等待原版窗口")
    hwnd, width, height = win
    if minimized(hwnd) or width < 320 or height < 180:
        raise RuntimeError("请还原观战窗口")
    if width * height > 4096 * 2304:
        raise RuntimeError("请将观战窗口缩小至 4K 以内")
    dc = create_dc(None)
    bits = ct.c_void_p()
    header = struct.pack("<IiiHH6I", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    dib = create_dib(dc, header, 0, ct.byref(bits), None, 0)
    old = select(dc, dib) if dib else None
    try:
        if not old or process.poll() is not None or not render(hwnd, dc, 3):
            raise RuntimeError("游戏窗口暂不可用")
        data = (ct.c_ubyte * (width*height*4)).from_address(bits.value)
        pixels = np.ctypeslib.as_array(data).reshape((height, width, 4))
        if pixels[::16, ::16, :3].std() < 1:
            raise RuntimeError("画面全黑，请检查原版观战窗口是否正常显示")
        if publish:
            publish(pixels)
        if not jpeg:
            return None, (width, height)
        ok, buf = cv2.imencode(".jpg", pixels, [cv2.IMWRITE_JPEG_QUALITY, 89])
        if not ok:
            raise RuntimeError("编码失败")
        return buf.tobytes(), (width, height)
    finally:
        if old:
            select(dc, old)
        if dib:
            delete(dib)
        if dc:
            release(dc)
