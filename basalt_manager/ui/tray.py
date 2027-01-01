"""Pure-stdlib Windows system tray icon implementation using ctypes."""
from __future__ import annotations

import ctypes
import sys
import threading

from ..core import state


if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", _GUID),
            ("hBalloonIcon", wintypes.HICON),
        ]

    _WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )

    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", _WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]


class Win32TrayIcon:
    """Pure-stdlib Windows system tray icon via ctypes (zero third-party dependencies)."""

    _WM_NULL = 0x0000
    _WM_DESTROY = 0x0002
    _WM_CLOSE = 0x0010
    _WM_USER = 0x0400
    _WM_TRAY = _WM_USER + 20
    _WM_LBUTTONDBLCLK = 0x0203
    _WM_RBUTTONUP = 0x0205
    _NIM_ADD = 0x00000000
    _NIM_MODIFY = 0x00000001
    _NIM_DELETE = 0x00000002
    _NIF_MESSAGE = 0x00000001
    _NIF_ICON = 0x00000002
    _NIF_TIP = 0x00000004
    _MF_STRING = 0x00000000
    _MF_SEPARATOR = 0x00000800
    _TPM_RIGHTBUTTON = 0x0002
    _TPM_NONOTIFY = 0x0080
    _TPM_RETURNCMD = 0x0100
    _IDI_APPLICATION = 32512

    _ID_SHOW = 1001
    _ID_START = 1002
    _ID_STOP = 1003
    _ID_RESTART = 1004
    _ID_SLEEP_WAKE = 1005
    _ID_WEBUI = 1006
    _ID_QUIT = 1007

    def __init__(
        self,
        tooltip: str,
        dispatch_cb,
        on_show,
        on_start,
        on_stop,
        on_restart,
        on_sleep_wake,
        on_webui,
        on_quit,
        is_asleep_cb,
    ) -> None:
        self._tooltip = tooltip[:127]
        self._dispatch_cb = dispatch_cb
        self._on_show = on_show
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_restart = on_restart
        self._on_sleep_wake = on_sleep_wake
        self._on_webui = on_webui
        self._on_quit = on_quit
        self._is_asleep_cb = is_asleep_cb

        self._thread: threading.Thread | None = None
        self._hwnd = None
        self._hicon = None
        self._running = False
        self._ready = threading.Event()
        self._wndproc_ref = None
        self._lock = threading.Lock()
        self._class_name = f"BasaltManagerTray_{id(self)}"
        self._added = False

        if sys.platform == "win32":
            self._user32 = ctypes.windll.user32
            self._shell32 = ctypes.windll.shell32
            self._kernel32 = ctypes.windll.kernel32
            self._configure_api()

    def _configure_api(self) -> None:
        u = self._user32
        s = self._shell32
        k = self._kernel32

        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE

        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t

        u.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.ATOM

        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u.UnregisterClassW.restype = wintypes.BOOL

        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND

        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL

        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL

        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None

        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = wintypes.BOOL

        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL

        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t

        u.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        u.LoadIconW.restype = wintypes.HICON

        u.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        u.LoadImageW.restype = wintypes.HANDLE

        u.DestroyIcon.argtypes = [wintypes.HICON]
        u.DestroyIcon.restype = wintypes.BOOL

        u.CreatePopupMenu.argtypes = []
        u.CreatePopupMenu.restype = wintypes.HMENU

        u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL

        u.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
        ]
        u.TrackPopupMenu.restype = wintypes.UINT

        u.DestroyMenu.argtypes = [wintypes.HMENU]
        u.DestroyMenu.restype = wintypes.BOOL

        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL

        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL

        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
        s.Shell_NotifyIconW.restype = wintypes.BOOL

        s.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
        s.ExtractIconW.restype = wintypes.HICON

    def _make_nid(self, hwnd, hicon, tip: str) -> "_NOTIFYICONDATAW":
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = self._NIF_MESSAGE | self._NIF_ICON | self._NIF_TIP
        nid.uCallbackMessage = self._WM_TRAY
        nid.hIcon = hicon
        nid.szTip = (tip or state.APP_NAME)[:127]
        return nid

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._running:
                return True
            self._running = True
            self._ready.clear()
            self._thread = threading.Thread(target=self._run_loop, name="BasaltTray", daemon=True)
            self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._added

    def update_tooltip(self, text: str) -> None:
        self._tooltip = (text or state.APP_NAME)[:127]
        if sys.platform != "win32" or not self._running or not self._hwnd or not self._added:
            return
        try:
            nid = _NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = self._NIF_TIP
            nid.szTip = self._tooltip
            self._shell32.Shell_NotifyIconW(self._NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    def stop(self) -> None:
        if sys.platform != "win32":
            return
        with self._lock:
            if not self._running:
                return
            self._running = False
            hwnd = self._hwnd
            hicon = self._hicon
        if hwnd:
            try:
                if self._added:
                    nid = self._make_nid(hwnd, hicon, "")
                    self._shell32.Shell_NotifyIconW(self._NIM_DELETE, ctypes.byref(nid))
                    self._added = False
            except Exception:
                pass
            try:
                self._user32.PostMessageW(hwnd, self._WM_CLOSE, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._hwnd = None

    def _show_context_menu(self, hwnd) -> None:
        menu = self._user32.CreatePopupMenu()
        if not menu:
            return
        try:
            asleep = False
            try:
                asleep = bool(self._is_asleep_cb())
            except Exception:
                asleep = False
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_SHOW, "Show Basalt Manager")
            self._user32.AppendMenuW(menu, self._MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_START, "Start Server")
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_STOP, "Stop Server")
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_RESTART, "Restart Server")
            self._user32.AppendMenuW(
                menu,
                self._MF_STRING,
                self._ID_SLEEP_WAKE,
                "Wake Model" if asleep else "Sleep Model",
            )
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_WEBUI, "Open Web UI")
            self._user32.AppendMenuW(menu, self._MF_SEPARATOR, 0, None)
            self._user32.AppendMenuW(menu, self._MF_STRING, self._ID_QUIT, "Quit Basalt Manager")

            pt = wintypes.POINT()
            self._user32.GetCursorPos(ctypes.byref(pt))
            self._user32.SetForegroundWindow(hwnd)
            cmd_id = self._user32.TrackPopupMenu(
                menu,
                self._TPM_RIGHTBUTTON | self._TPM_NONOTIFY | self._TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            self._user32.PostMessageW(hwnd, self._WM_NULL, 0, 0)
            actions = {
                self._ID_SHOW: self._on_show,
                self._ID_START: self._on_start,
                self._ID_STOP: self._on_stop,
                self._ID_RESTART: self._on_restart,
                self._ID_SLEEP_WAKE: self._on_sleep_wake,
                self._ID_WEBUI: self._on_webui,
                self._ID_QUIT: self._on_quit,
            }
            cb = actions.get(int(cmd_id))
            if cb is not None:
                self._dispatch_cb(cb)
        finally:
            self._user32.DestroyMenu(menu)

    def _run_loop(self) -> None:
        hinst = self._kernel32.GetModuleHandleW(None)

        def _wndproc(hwnd, msg, wparam, lparam):
            if msg == self._WM_TRAY:
                ev = lparam & 0xFFFF
                if ev == self._WM_LBUTTONDBLCLK:
                    self._dispatch_cb(self._on_show)
                    return 0
                if ev == self._WM_RBUTTONUP:
                    self._show_context_menu(hwnd)
                    return 0
            elif msg == self._WM_CLOSE:
                self._user32.DestroyWindow(hwnd)
                return 0
            elif msg == self._WM_DESTROY:
                self._user32.PostQuitMessage(0)
                return 0
            return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = _WNDPROC(_wndproc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        atom = self._user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            self._running = False
            self._ready.set()
            return

        hwnd = self._user32.CreateWindowExW(
            0, self._class_name, "BasaltManagerTray", 0,
            0, 0, 0, 0, None, None, hinst, None,
        )
        if not hwnd:
            self._user32.UnregisterClassW(self._class_name, hinst)
            self._running = False
            self._ready.set()
            return
        self._hwnd = hwnd

        hicon = None
        owned_hicon = False
        if getattr(sys, "frozen", False):
            try:
                ico = self._shell32.ExtractIconW(hinst, sys.executable, 0)
                if ico and int(ico) > 1:
                    hicon = ico
                    owned_hicon = True
            except Exception:
                hicon = None
        if not hicon:
            ico_path = state.resolve_asset_path("basalt_manager.ico")
            if ico_path is not None:
                try:
                    ico = self._user32.LoadImageW(None, str(ico_path), 1, 0, 0, 0x0010 | 0x0040)
                    if ico:
                        hicon = ico
                        owned_hicon = True
                except Exception:
                    hicon = None
        if not hicon:
            hicon = self._user32.LoadIconW(None, ctypes.cast(self._IDI_APPLICATION, wintypes.LPCWSTR))
        self._hicon = hicon

        nid = self._make_nid(hwnd, hicon, self._tooltip)
        self._added = bool(self._shell32.Shell_NotifyIconW(self._NIM_ADD, ctypes.byref(nid)))
        self._ready.set()

        msg = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

        if self._added:
            try:
                nid = self._make_nid(hwnd, hicon, "")
                self._shell32.Shell_NotifyIconW(self._NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            self._added = False
        if owned_hicon and hicon:
            try:
                self._user32.DestroyIcon(hicon)
            except Exception:
                pass
        self._user32.UnregisterClassW(self._class_name, hinst)
        self._running = False
