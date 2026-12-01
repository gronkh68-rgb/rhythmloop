#!/usr/bin/env python3
"""Dateien per Drag & Drop ins Fenster ziehen (Windows, ohne Zusatzpaket: Win32-Nachricht WM_DROPFILES)."""
import os
import sys

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".gif", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg"}
AUDIO_EXT = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma"}
PROJECT_EXT = {".rlp"}
WM_DROPFILES = 0x0233
GWL_WNDPROC = -4


def classify_drop(paths):
    """Abgelegte Dateien sortieren: {"clips": [...], "audio": [...], "project": [...], "other": [...]} (Reihenfolge bleibt)."""
    out = {"clips": [], "audio": [], "project": [], "other": []}
    for p in paths:
        ext = os.path.splitext(p)[1].lower()
        key = "clips" if ext in VIDEO_EXT else "audio" if ext in AUDIO_EXT else "project" if ext in PROJECT_EXT else "other"
        out[key].append(p)
    return out


def parse_hdrop(hdrop):
    """Dateipfade aus einem HDROP-Handle lesen (nur Windows)."""
    import ctypes
    shell32 = ctypes.windll.shell32
    shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
    shell32.DragQueryFileW.restype = ctypes.c_uint
    n = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
    paths = []
    for i in range(n):
        size = shell32.DragQueryFileW(hdrop, i, None, 0) + 1
        buf = ctypes.create_unicode_buffer(size)
        shell32.DragQueryFileW(hdrop, i, buf, size)
        paths.append(buf.value)
    return paths


class DropTarget:
    """Fenster fuer Dateien oeffnen: ruft callback(paths) im Tk-Hauptthread. Ausserhalb von Windows ohne Wirkung."""

    def __init__(self, widget, callback):
        self.ok = False
        self._keep = []
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes
        self.widget, self.callback = widget, callback
        user32, shell32 = ctypes.windll.user32, ctypes.windll.shell32
        LRESULT, WPARAM, LPARAM = ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_ssize_t
        proto = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        user32.CallWindowProcW.restype = LRESULT
        setlong = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        setlong.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        setlong.restype = ctypes.c_void_p
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        inner = widget.winfo_id()
        self.hwnds = [h for h in (inner, user32.GetParent(inner)) if h]
        for hwnd in self.hwnds:
            prev = [None]

            def wndproc(h, msg, wp, lp, prev=prev):
                if msg == WM_DROPFILES:
                    try:
                        paths = parse_hdrop(wp)
                    finally:
                        shell32.DragFinish(wp)
                    if paths:
                        widget.after(10, lambda: self.callback(paths))      # nicht innerhalb der Fensterprozedur arbeiten
                    return 0
                return user32.CallWindowProcW(prev[0], h, msg, wp, lp)
            cb = proto(wndproc)
            prev[0] = setlong(hwnd, GWL_WNDPROC, ctypes.cast(cb, ctypes.c_void_p))
            self._keep.append((cb, wndproc))
            shell32.DragAcceptFiles(hwnd, True)
        self.ok = True
