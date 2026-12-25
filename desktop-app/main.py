"""Cat Cursor — Windows Desktop Overlay App
Renders the 100% original CatRig + CatClips + CatController + real MP3 audio
in a transparent, click-through, always-on-top Chromium WebEngine overlay.
"""
from __future__ import annotations

import atexit
import ctypes
import json
import os
import pathlib
import signal
import struct
import sys
import winreg
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QCursor, QIcon
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMenu,
    QSystemTrayIcon,
)

if getattr(sys, "frozen", False):
    BUNDLE_DIR = pathlib.Path(sys._MEIPASS)
    APP_DIR = BUNDLE_DIR / "desktop-app"
    ASSETS_DIR = BUNDLE_DIR / "assets"
    DATA_DIR = pathlib.Path(sys.executable).resolve().parent
else:
    APP_DIR = pathlib.Path(__file__).resolve().parent
    ASSETS_DIR = APP_DIR.parent / "assets"
    DATA_DIR = APP_DIR
SETTINGS_FILE = DATA_DIR / "settings.json"
BLANK_CUR_FILE = DATA_DIR / "blank.cur"

# Win32 constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04
WM_INPUT = 0x00FF
RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
RIDEV_INPUTSINK = 0x00000100
RI_MOUSE_WHEEL = 0x0400
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
GA_ROOT = 2
SPI_SETCURSORS = 0x0057

# Windows shell / popup classes that sit in a higher DWM band than normal HWND_TOPMOST windows
SHELL_ABOVE_CLASSES = {
    "#32768",                                 # Classic Win32 right-click context menu
    "TopLevelWindowForOverflowXamlIsland",    # Win11 system tray overflow (^) popup
    "NotifyIconOverflowWindow",               # Win10 system tray overflow popup
    "Shell_TrayWnd",                          # Primary taskbar
    "Shell_SecondaryTrayWnd",                 # Secondary taskbar
    "Windows.UI.Core.CoreWindow",             # Start menu / Search / Action Center
    "XamlExplorerHostIslandWindow",           # Win11 modern right-click context menu
    "Microsoft.UI.Content.PopupWindowSiteBridge",
    "tooltips_class32",
}


def get_window_class_under_point(x: int, y: int) -> str:
    pt = POINT(x, y)
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return ""
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    cls_child = buf.value
    if cls_child in SHELL_ABOVE_CLASSES:
        return cls_child
    user32.GetClassNameW(root, buf, 128)
    return buf.value
OCR_NORMAL = 32512
OCR_IBEAM = 32513
OCR_WAIT = 32514
OCR_CROSS = 32515
OCR_UP = 32516
OCR_SIZENWSE = 32642
OCR_SIZENESW = 32643
OCR_SIZEWE = 32644
OCR_SIZENS = 32645
OCR_SIZEALL = 32646
OCR_NO = 32648
OCR_HAND = 32649
OCR_APPSTARTING = 32650

ALL_CURSOR_IDS = [
    OCR_NORMAL, OCR_IBEAM, OCR_WAIT, OCR_CROSS, OCR_UP,
    OCR_SIZENWSE, OCR_SIZENESW, OCR_SIZEWE, OCR_SIZENS,
    OCR_SIZEALL, OCR_NO, OCR_HAND, OCR_APPSTARTING,
]

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "CatCursorDesktop"

user32 = ctypes.windll.user32


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def make_blank_cur(path: pathlib.Path) -> None:
    """Create a valid 1x1 transparent .cur file used safely for Hide OS Cursor."""
    if path.exists():
        return
    # Minimal 1x1 32-bit transparent CUR/ICO bitmap
    header = struct.pack("<HHH", 0, 2, 1)
    bmi_header = struct.pack("<IIIHHIIIIII", 40, 1, 2, 1, 32, 0, 8, 0, 0, 0, 0)
    xor_mask = b"\x00\x00\x00\x00"  # 1 transparent pixel
    and_mask = b"\x80\x00\x00\x00"  # mask bit = 1 (transparent), padded to 4 bytes
    bmp = bmi_header + xor_mask + and_mask
    entry = struct.pack("<BBBBHHII", 1, 1, 0, 0, 0, 0, len(bmp), 6 + 16)
    path.write_bytes(header + entry + bmp)


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", ctypes.c_ushort),
        ("usUsage", ctypes.c_ushort),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [
        ("usFlags", ctypes.c_ushort),
        ("_pad", ctypes.c_ushort),
        ("usButtonFlags", ctypes.c_ushort),
        ("usButtonData", ctypes.c_ushort),
        ("ulRawButtons", wintypes.ULONG),
        ("lLastX", ctypes.c_long),
        ("lLastY", ctypes.c_long),
        ("ulExtraInformation", wintypes.ULONG),
    ]


class RAWINPUT(ctypes.Structure):
    _fields_ = [
        ("header", RAWINPUTHEADER),
        ("mouse", RAWMOUSE),
    ]


class RawWheelFilter(QAbstractNativeEventFilter):
    """Asynchronous Windows Raw Input wheel listener (RIDEV_INPUTSINK).
    Unlike WH_MOUSE_LL, Raw Input NEVER blocks or lags the OS mouse cursor!
    """

    def __init__(self, on_wheel):
        super().__init__()
        self._on_wheel = on_wheel
        self._buf = RAWINPUT()
        self._header_size = ctypes.sizeof(RAWINPUTHEADER)

    def nativeEventFilter(self, eventType, message):
        if eventType != b"windows_generic_MSG" or not message:
            return False, 0
        try:
            msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
            if msg.message == WM_INPUT:
                size = wintypes.UINT(ctypes.sizeof(RAWINPUT))
                res = user32.GetRawInputData(
                    wintypes.HANDLE(msg.lParam),
                    RID_INPUT,
                    ctypes.byref(self._buf),
                    ctypes.byref(size),
                    self._header_size,
                )
                if res != 0xFFFFFFFF and self._buf.header.dwType == RIM_TYPEMOUSE:
                    if self._buf.mouse.usButtonFlags & RI_MOUSE_WHEEL:
                        delta = ctypes.c_short(self._buf.mouse.usButtonData).value
                        if delta:
                            self._on_wheel(delta)
        except Exception:
            pass
        return False, 0


class CursorHider:
    """Safely hides/restores Windows OS system cursors; guarantees restore on exit."""

    def __init__(self) -> None:
        self._hidden = False
        make_blank_cur(BLANK_CUR_FILE)
        atexit.register(self.restore)

    def set_hidden(self, hide: bool) -> None:
        if hide == self._hidden:
            return
        if hide:
            try:
                cur_path = str(BLANK_CUR_FILE)
                for cid in ALL_CURSOR_IDS:
                    hcur = user32.LoadCursorFromFileW(cur_path)
                    if hcur:
                        user32.SetSystemCursor(hcur, cid)
                self._hidden = True
            except Exception as e:
                print("Failed to hide cursor:", e)
        else:
            self.restore()

    def restore(self) -> None:
        if not self._hidden:
            return
        try:
            user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0)
        except Exception:
            pass
        self._hidden = False


def set_click_through(hwnd: int, enable: bool = True) -> None:
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    if enable:
        style |= WS_EX_TRANSPARENT
    else:
        style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)


def raise_topmost(hwnd: int) -> None:
    # Keep overlay above right-click context menus (#32768) & Windows 11 menus without stealing focus
    user32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )


def set_start_with_windows(enable: bool) -> None:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
        if enable:
            if getattr(sys, "frozen", False):
                cmd = f'"{pathlib.Path(sys.executable).resolve()}"'
            else:
                py_exe = sys.executable
                if py_exe.lower().endswith("python.exe"):
                    pyw = pathlib.Path(py_exe).with_name("pythonw.exe")
                    if pyw.exists():
                        py_exe = str(pyw)
                cmd = f'"{py_exe}" "{pathlib.Path(__file__).resolve()}"'
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
    except Exception as e:
        print("Startup registry update failed:", e)


DEFAULT_SETTINGS = {
    "coat": "black",
    "hideOsCursor": False,
    "gentleFollow": True,
    "pawControl": True,
    "showLaser": True,
    "freeMode": False,
    "stayInPlace": True,
    "showYarn": True,
    "showBones": False,
    "loading": False,
    "paused": False,
    "size": 1.1,
    "followSpeed": 60,
    "volume": 50,
    "muted": False,
    "uiScale": 100,
    "laserHue": 4,
    "startWithWindows": False,
}


def load_settings() -> dict:
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            merged = dict(DEFAULT_SETTINGS)
            merged.update(data)
            return merged
        except Exception:
            pass
    return dict(DEFAULT_SETTINGS)


def save_settings(data: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


class BridgePage(QWebEnginePage):
    def __init__(self, on_cmd, parent=None):
        super().__init__(parent)
        self._on_cmd = on_cmd

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        if message.startswith("__CAT_CMD__:"):
            try:
                payload = json.loads(message[len("__CAT_CMD__:"):])
                self._on_cmd(payload.get("type"), payload.get("data"))
            except Exception as e:
                print("CMD parse error:", e)
        else:
            super().javaScriptConsoleMessage(level, message, lineNumber, sourceID)


class CatOverlayWindow(QWebEngineView):
    def __init__(self, on_cmd=None, on_context_menu=None):
        super().__init__()
        self._on_context_menu = on_context_menu
        self._is_transparent = True
        self.setWindowTitle("Cat Cursor Overlay")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        if on_cmd is not None:
            self._page = BridgePage(on_cmd, self)
            self.setPage(self._page)
        self.page().setBackgroundColor(QColor(0, 0, 0, 0))

        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)

        # Cover ALL connected monitors (full virtual desktop so pets freely cross dual/multi screens!)
        self.update_virtual_geometry()
        app = QApplication.instance()
        if app:
            app.screenAdded.connect(lambda _s: self.update_virtual_geometry())
            app.screenRemoved.connect(lambda _s: self.update_virtual_geometry())
        self.load(QUrl.fromLocalFile(str(APP_DIR / "overlay.html")))

    def update_virtual_geometry(self) -> None:
        ps = QApplication.primaryScreen()
        if ps:
            self.setGeometry(ps.virtualGeometry())

    def set_hit_test_passthrough(self, passthrough: bool) -> None:
        if passthrough == self._is_transparent:
            return
        self._is_transparent = passthrough
        set_click_through(int(self.winId()), passthrough)

    def contextMenuEvent(self, event):
        if not self._is_transparent and self._on_context_menu:
            event.accept()
            self._on_context_menu()
            return
        event.ignore()

    def showEvent(self, event):
        super().showEvent(event)
        set_click_through(int(self.winId()), self._is_transparent)


class CatSettingsWindow(QMainWindow):
    def __init__(self, on_cmd):
        super().__init__()
        self.setWindowTitle("小猫鼠标 — 设置")
        self.resize(410, 720)
        self.setMinimumSize(360, 480)
        icon_path = ASSETS_DIR / "cat-cursor-logo-mark.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.view = QWebEngineView(self)
        self.page = BridgePage(on_cmd, self.view)
        self.view.setPage(self.page)
        s = self.view.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        self.view.load(QUrl.fromLocalFile(str(APP_DIR / "settings.html")))
        self.setCentralWidget(self.view)

    def closeEvent(self, event):
        # Hide to tray instead of quitting abruptly
        event.ignore()
        self.hide()


class CatCursorApp:
    def __init__(self, app: QApplication):
        self.app = app
        self.settings = load_settings()
        self.hider = CursorHider()
        self._was_down = False
        self._was_rdown = False
        self._was_mdown = False
        self._pending_scroll = 0
        self._topmost_tick = 0
        self._down_pos: tuple[int, int] | None = None
        self._dragging = False
        self._dragging_cat = False
        self._cat_pos: tuple[float, float, float] = (500.0, 500.0, 1.0)
        self._last_pos: tuple[int, int] | None = None
        self._overlay_ready = False
        self._settings_ready = False

        self.overlay = CatOverlayWindow(self._handle_overlay_cmd, self._show_cat_menu)
        self.overlay.loadFinished.connect(self._on_overlay_loaded)
        self.overlay.show()

        self.panel = CatSettingsWindow(self._handle_cmd)
        self.panel.view.loadFinished.connect(self._on_settings_loaded)
        self.panel.show()

        # Zero-lag asynchronous Raw Input wheel watcher (NEVER blocks the OS mouse!)
        self._wheel_filter = RawWheelFilter(self._on_raw_wheel)
        self.app.installNativeEventFilter(self._wheel_filter)
        try:
            rid = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, int(self.panel.winId()))
            user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE))
        except Exception as e:
            print("RegisterRawInputDevices failed:", e)

        # System tray icon
        self.tray = QSystemTrayIcon(self.app)
        icon_path = ASSETS_DIR / "cat-cursor-logo-mark.png"
        if icon_path.exists():
            self.tray.setIcon(QIcon(str(icon_path)))
        self.tray.setToolTip("Cat Cursor")
        menu = QMenu()
        act_show = QAction("打开设置面板", menu)
        act_show.triggered.connect(self._show_panel)
        act_meow = QAction("喵一声", menu)
        act_meow.triggered.connect(lambda: self._trigger("meow"))
        act_black = QAction("切换黑猫", menu)
        act_black.triggered.connect(lambda: self._set_coat("black"))
        act_orange = QAction("切换橘猫", menu)
        act_orange.triggered.connect(lambda: self._set_coat("orange"))
        act_exit = QAction("退出并恢复系统鼠标", menu)
        act_exit.triggered.connect(self.quit)
        menu.addAction(act_show)
        menu.addAction(act_meow)
        menu.addSeparator()
        menu.addAction(act_black)
        menu.addAction(act_orange)
        menu.addSeparator()
        menu.addAction(act_exit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: self._show_panel() if r == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()

        # 60 Hz polling (zero OS hook, silky smooth drag & follow!)
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)

        # Ensure safe cursor restoration on SIGINT / SIGTERM
        signal.signal(signal.SIGINT, lambda *_: self.quit())
        signal.signal(signal.SIGTERM, lambda *_: self.quit())

    def _on_overlay_loaded(self, ok: bool) -> None:
        self._overlay_ready = ok
        if ok:
            self._push_overlay_settings()
            self.hider.set_hidden(bool(self.settings.get("hideOsCursor")))

    def _on_settings_loaded(self, ok: bool) -> None:
        self._settings_ready = ok
        if ok:
            js = f"window.catSettings && window.catSettings.load({json.dumps(self.settings)});"
            self.panel.view.page().runJavaScript(js)
            self._apply_ui_scale()

    def _apply_ui_scale(self) -> None:
        scale = float(self.settings.get("uiScale", 100)) / 100.0
        self.panel.view.setZoomFactor(max(0.85, min(1.25, scale)))

    def _push_overlay_settings(self) -> None:
        if not self._overlay_ready:
            return
        js = f"window.catOverlay && window.catOverlay.applySettings({json.dumps(self.settings)});"
        self.overlay.page().runJavaScript(js)

    def _trigger(self, action: str) -> None:
        if not self._overlay_ready:
            return
        self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.trigger({json.dumps(action)});")

    def _set_coat(self, coat: str) -> None:
        self.settings["coat"] = coat
        save_settings(self.settings)
        self._push_overlay_settings()
        if self._settings_ready:
            self.panel.view.page().runJavaScript(
                f"window.catSettings && window.catSettings.load({json.dumps(self.settings)});"
            )

    def _show_panel(self) -> None:
        self.panel.show()
        self.panel.raise_()
        self.panel.activateWindow()

    def _handle_cmd(self, cmd_type: str, data) -> None:
        if cmd_type == "settings" and isinstance(data, dict):
            prev_startup = self.settings.get("startWithWindows", False)
            self.settings.update(data)
            save_settings(self.settings)
            self._push_overlay_settings()
            self._apply_ui_scale()
            self.hider.set_hidden(bool(self.settings.get("hideOsCursor")))
            if bool(self.settings.get("startWithWindows")) != bool(prev_startup):
                set_start_with_windows(bool(self.settings.get("startWithWindows")))
        elif cmd_type == "action" and isinstance(data, str):
            self._trigger(data)
        elif cmd_type == "hide":
            self.panel.hide()
        elif cmd_type == "exit":
            self.quit()

    def _on_raw_wheel(self, delta: int) -> None:
        self._pending_scroll += delta

    def _handle_overlay_cmd(self, cmd_type: str, data) -> None:
        if cmd_type == "petStats" and self._settings_ready and isinstance(data, dict):
            js = f"window.catSettings && window.catSettings.updateStats({json.dumps(data)});"
            self.panel.view.page().runJavaScript(js)
        elif cmd_type == "catPos" and isinstance(data, dict):
            self._cat_pos = (
                float(data.get("x", 0)),
                float(data.get("y", 0)),
                float(data.get("scale", 1.0)),
            )

    def _is_near_cat(self, x: int, y: int) -> bool:
        cx, cy, sc = self._cat_pos
        r = max(58.0, 76.0 * sc)
        # Cat origin is near feet; shift center up slightly to cover body/head
        dx = x - cx
        dy = y - (cy - 24.0 * sc)
        return (dx * dx + dy * dy) <= (r * r)

    def _show_cat_menu(self) -> None:
        menu = QMenu()
        menu.setStyleSheet("""
            QMenu {
                background: #faf9f5;
                border: 1.5px solid #e0ded6;
                border-radius: 12px;
                padding: 6px;
                font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
                font-size: 13px;
                color: #161614;
            }
            QMenu::item {
                padding: 6px 18px 6px 12px;
                border-radius: 7px;
            }
            QMenu::item:selected {
                background: #f3e0ad;
                color: #141412;
            }
            QMenu::separator {
                height: 1px;
                background: #e5e3db;
                margin: 4px 8px;
            }
        """)
        for label, act in [
            ("🍚 喂猫粮", "feed"),
            ("🛁 洗香香澡", "bath"),
            ("🐟 扔小鱼干", "fish"),
            ("🎣 小猫钓鱼", "fishing"),
            ("🧶 玩毛线球", "yarn"),
            ("🐾 抚摸呼噜", "pet"),
            ("💤 去睡觉", "sleep"),
            ("🤸 打个滚", "roll"),
        ]:
            a = QAction(label, menu)
            a.triggered.connect(lambda _=False, k=act: self._trigger(k))
            menu.addAction(a)

        menu.addSeparator()
        act_stay = QAction("📍 原地陪伴（不乱跑）", menu)
        act_stay.setCheckable(True)
        act_stay.setChecked(bool(self.settings.get("stayInPlace", True)))
        act_stay.triggered.connect(lambda checked: self._update_setting_key("stayInPlace", checked))
        menu.addAction(act_stay)

        act_free = QAction("🐾 自由活动模式", menu)
        act_free.setCheckable(True)
        act_free.setChecked(bool(self.settings.get("freeMode", False)))
        act_free.triggered.connect(lambda checked: self._update_setting_key("freeMode", checked))
        menu.addAction(act_free)

        skin_menu = menu.addMenu("🎨 切换宠物 / 皮肤")
        for label, coat in [
            ("黑猫", "black"),
            ("橘猫", "orange"),
            ("蓝白英短", "bluewhite"),
            ("小老虎", "tiger"),
            ("棕色小狗", "dog"),
            ("巴哥犬", "pug"),
            ("腊肠犬", "dachshund"),
            ("金丝熊仓鼠", "hamster"),
            ("小灰兔", "rabbit"),
        ]:
            sa = QAction(label, skin_menu)
            sa.setCheckable(True)
            sa.setChecked(self.settings.get("coat") == coat)
            sa.triggered.connect(lambda _=False, c=coat: self._set_coat(c))
            skin_menu.addAction(sa)

        menu.addSeparator()
        a_set = QAction("⚙️ 打开设置面板", menu)
        a_set.triggered.connect(self._show_panel)
        menu.addAction(a_set)
        a_exit = QAction("❌ 退出并恢复系统鼠标", menu)
        a_exit.triggered.connect(self.quit)
        menu.addAction(a_exit)

        menu.exec(QCursor.pos())

    def _update_setting_key(self, key: str, value) -> None:
        self.settings[key] = value
        save_settings(self.settings)
        self._push_overlay_settings()
        if self._settings_ready:
            self.panel.view.page().runJavaScript(
                f"window.catSettings && window.catSettings.load({json.dumps(self.settings)});"
            )

    def _tick(self) -> None:
        if not self._overlay_ready:
            return
        # Use physical Win32 coords for WindowFromPoint (shell popup detection),
        # and Qt logical coords (QCursor.pos + mapFromGlobal) for overlay.html so
        # 125% / 150% / 200% Windows DPI scaling always matches the mouse 1:1!
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        local = self.overlay.mapFromGlobal(QCursor.pos())
        x = local.x()
        y = local.y()
        is_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        is_rdown = bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
        is_mdown = bool(user32.GetAsyncKeyState(VK_MBUTTON) & 0x8000)

        # Keep cat overlay above normal popups & taskbar (skip during drag so DWM never stutters!)
        if not self._dragging_cat:
            self._topmost_tick += 1
            if is_rdown != self._was_rdown or self._topmost_tick >= 12:
                self._topmost_tick = 0
                raise_topmost(int(self.overlay.winId()))

        free_mode = bool(self.settings.get("freeMode", False))
        near_cat = free_mode and self._is_near_cat(x, y)
        # Only capture mouse when hovering directly over the cat in freeMode (prevents system right-click menu overlap!)
        # Everywhere else stays 100% click-through!
        self.overlay.set_hit_test_passthrough(not (near_cat or self._dragging_cat))

        # Right-click directly on the cat is handled cleanly by overlay.contextMenuEvent (no double menu!)
        if is_rdown and not self._was_rdown and not near_cat:
            self.overlay.page().runJavaScript(f'window.catOverlay && window.catOverlay.pointerDown("right",{x},{y});')
        if is_mdown and not self._was_mdown:
            self.overlay.page().runJavaScript(f'window.catOverlay && window.catOverlay.pointerDown("middle",{x},{y});')
        self._was_rdown = is_rdown
        self._was_mdown = is_mdown

        # Zero-lag Raw Input scroll-wheel tumble
        if self._pending_scroll != 0:
            dy = self._pending_scroll
            self._pending_scroll = 0
            if not free_mode:
                self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.scroll({dy});")

        # Auto-reveal OS cursor over Win11 shell bands (tray overflow, context menus, Start menu)
        # where normal HWND_TOPMOST windows cannot render above the shell layer
        if self.settings.get("hideOsCursor"):
            cls_under = get_window_class_under_point(pt.x, pt.y)
            in_shell_popup = cls_under in SHELL_ABOVE_CLASSES or is_rdown
            self.hider.set_hidden(not in_shell_popup)

        pos = (x, y)
        if is_down and not self._was_down:
            self._down_pos = pos
            self._dragging = False
            self._dragging_cat = free_mode and self._is_near_cat(x, y)
            if self._dragging_cat:
                self.overlay.setCursor(Qt.CursorShape.BlankCursor)
                self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.moveCat({x},{y});")
            else:
                self.overlay.page().runJavaScript(f'window.catOverlay && window.catOverlay.pointerDown("left",{x},{y});')
            self._last_pos = pos
        elif is_down and self._was_down:
            if self._dragging_cat:
                if pos != self._last_pos:
                    self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.moveCat({x},{y});")
                    self._last_pos = pos
            else:
                if not self._dragging and self._down_pos is not None:
                    dx = x - self._down_pos[0]
                    dy = y - self._down_pos[1]
                    if dx * dx + dy * dy >= 16:  # >= 4px movement = immediate drag/push!
                        self._dragging = True
                        self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.dragStart({x},{y});")
                if pos != self._last_pos:
                    self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.setPointer({x},{y});")
                    self._last_pos = pos
        elif not is_down and self._was_down:
            if self._dragging_cat:
                self.overlay.unsetCursor()
                self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.dropCat({x},{y});")
                self._dragging_cat = False
            elif self._dragging:
                self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.dragEnd({x},{y});")
                self._dragging = False
            self._down_pos = None
        elif pos != self._last_pos:
            self.overlay.page().runJavaScript(f"window.catOverlay && window.catOverlay.setPointer({x},{y});")
            self._last_pos = pos
        self._was_down = is_down

    def quit(self) -> None:
        self.timer.stop()
        self.hider.restore()
        self.tray.hide()
        self.app.quit()


def main() -> int:
    # Single-instance guard so two Cat Cursor processes can never fight over the OS cursor
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\CatCursorDesktopAppMutex")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return 0
    # Prevent QWebEngineView + WA_TranslucentBackground alpha/swapchain flicker on Windows DWM
    os.environ.setdefault(
        "QTWEBENGINE_CHROMIUM_FLAGS",
        "--disable-gpu-compositing --disable-direct-composition --disable-frame-rate-limit=false",
    )
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Cat Cursor")
    controller = CatCursorApp(app)
    try:
        return app.exec()
    finally:
        controller.hider.restore()


if __name__ == "__main__":
    raise SystemExit(main())
