# -*- coding: utf-8 -*-
"""全局 Ctrl+J：把笔记最小化 / 唤回；按前台进程切换窗口置顶。

只在三种情况下占用 Ctrl+J：
1. 恐鬼症在前台；
2. 笔记窗口在前台；
3. 笔记已经最小化（这样按 Ctrl+J 能把它叫回来）。

其他程序在前台时不注册，避免在浏览器、聊天框里把 Ctrl+J 吞掉。
置顶也按同一条件：游戏或笔记在前台才置顶，切到其他程序时恢复普通窗口，
笔记不会一直盖在浏览器、聊天框上面。

任务栏按钮：pywebview 的无边框窗口默认没有 WS_MINIMIZEBOX，点任务栏按钮
时 Windows 发出的最小化命令会被忽略。这里补上该样式位（不改变外观），
并保留"游戏置顶时第一次点击直接隐藏"的补刀逻辑。
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes

log = logging.getLogger("hotkey")

MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
HOTKEY_ID = 0xB10
PM_REMOVE = 0x0001
POLL_INTERVAL = 0.04
# 失焦后等这么久再确认一次前台。点窗口本身也可能甩出一个 Deactivate
# （WebView2 子控件的激活抖动），当场就最小化会打成来回，就是「窗口闪烁」。
HIDE_DELAY = 0.20
SW_MINIMIZE = 6
SW_SHOWNOACTIVATE = 4
SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
GA_ROOT = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GAME_EXE = "phasmophobia.exe"
TASKBAR_CLASSES = ("shell_traywnd", "shell_secondarytraywnd")
GWL_STYLE = -16
WS_MINIMIZEBOX = 0x00020000


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.PeekMessageW.argtypes = (
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
)
user32.PeekMessageW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.IsIconic.argtypes = (wintypes.HWND,)
user32.IsIconic.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_long)
user32.SetWindowLongW.restype = ctypes.c_long
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetCursorPos.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = (wintypes.POINT,)
user32.WindowFromPoint.restype = wintypes.HWND
user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user32.ShowWindow.restype = wintypes.BOOL
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SwitchToThisWindow.argtypes = (wintypes.HWND, wintypes.BOOL)
user32.SwitchToThisWindow.restype = None
user32.SetWindowPos.argtypes = (
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
)
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetWindowPlacement.argtypes = (wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT))
user32.GetWindowPlacement.restype = wintypes.BOOL

# 抢前台 / 解除游戏的鼠标裁剪（游戏把光标锁在屏幕中心时用）
user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
user32.AttachThreadInput.restype = wintypes.BOOL
user32.ClipCursor.argtypes = (ctypes.POINTER(wintypes.RECT),)
user32.ClipCursor.restype = wintypes.BOOL
user32.GetClipCursor.argtypes = (ctypes.POINTER(wintypes.RECT),)
user32.GetClipCursor.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.GetWindowRect.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = (ctypes.c_int,)
user32.GetSystemMetrics.restype = ctypes.c_int

kernel32.GetCurrentThreadId.argtypes = ()
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

# GetSystemMetrics 的虚拟桌面尺寸索引
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = (
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
)
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.CloseHandle.restype = wintypes.BOOL


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, len(buf))
    return buf.value.lower()


def _process_name(pid: int) -> str | None:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return os.path.basename(buf.value).lower()
    finally:
        kernel32.CloseHandle(handle)


class HotkeyToggle(threading.Thread):
    """在后台线程里注册 Ctrl+J，并把最小化/恢复送回 UI 线程。"""

    def __init__(self, window, on_minimize=None, on_restore=None) -> None:
        super().__init__(name="journal-hotkey", daemon=True)
        self._window = window
        self._on_minimize = on_minimize
        self._on_restore = on_restore
        self._stop_event = threading.Event()
        self._registered = False
        self._retry_at = 0.0
        self._hwnd: int | None = None
        self._last_pid: int | None = None
        self._last_allowed = False
        self._topmost: bool | None = None
        self._saved_rect: tuple[int, int, int, int] | None = None
        self._last_hotkey_log = 0.0
        self._last_style_log = 0.0
        # 任务栏点击：窗口已经可见且处于"游戏/笔记在前台"的置顶状态时，
        # Windows 第一次点任务栏按钮只会激活窗口，不会最小化。这里自己补一刀。
        self._state_ready = False
        self._last_fg_self = False
        self._last_fg_taskbar = False
        self._last_fg_allowed = False
        self._last_iconic = False
        self._taskbar_seen_at = 0.0
        self._taskbar_prev_allowed = False
        # 点窗口外面就收起：WinForms 的 Deactivate 只记一笔，真正的隐藏由
        # 轮询线程延迟判断，见 _on_deactivate / _step
        self._deactivate_hooked = False
        self._restored_at = 0.0
        self._first_activated_at = 0.0
        # 启动时如果游戏在前台，窗口可能根本没被激活（Windows 全屏程序会拦住），
        # 笔记于是只是置顶、没焦点，点外面也永远不会收起。起来 0.4 秒后主动抢一次。
        self._activate_pending = True
        self._started_at = time.monotonic()
        self._hide_pending_at = 0.0
        # 刚收起来就别马上再收一次，避免「收了又被弹回来」打成闪烁
        self._last_hide_at = 0.0
        # 任务栏 / Win+D 等外部最小化也记下矩形；它们不走我们的 minimize()
        try:
            window.events.minimized += self._on_minimized
            window.events.restored += self._on_restored
        except Exception:
            log.warning("could not bind minimize/restore events", exc_info=True)

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        log.info("hotkey thread started")
        last_error_log = 0.0
        try:
            while not self._stop_event.is_set():
                try:
                    self._step()
                except Exception:
                    # 单次轮询失败不能杀死整个热键线程；同类错误 5 秒最多记一次。
                    now = time.monotonic()
                    if now - last_error_log >= 5.0:
                        last_error_log = now
                        log.exception("hotkey loop step failed; continuing")
                time.sleep(POLL_INTERVAL)
        finally:
            try:
                self._unregister()
            except Exception:
                log.exception("could not unregister the hotkey")
            log.info("hotkey thread stopped")

    # ---- 后台线程 ----
    def _step(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            try:
                hwnd = int(self._window.native.Handle.ToInt32())
            except Exception:
                return
            self._hwnd = hwnd

        # 无边框窗口默认没有 WS_MINIMIZEBOX，任务栏按钮的最小化命令会被忽略。
        # 每次轮询顺手补上；样式位被改回去时会自动恢复。
        self._ensure_minimize_box(hwnd)
        if not self._deactivate_hooked:
            self._ensure_deactivate_hook()

        now = time.monotonic()
        iconic = bool(user32.IsIconic(hwnd))
        visible = bool(user32.IsWindowVisible(hwnd))
        if self._activate_pending and visible and not iconic and now - self._started_at >= 0.4:
            self._activate_pending = False
            log.info("startup: activating the note")
            self._ui(self._grab_foreground)
        fg_self, fg_taskbar, fg_allowed = self._foreground_snapshot(hwnd)
        entered = fg_self and not self._last_fg_self

        # 点了窗口外面：延迟复核后收起
        self._maybe_hide_pending(now, fg_self, fg_taskbar)

        if not self._state_ready:
            self._last_iconic = iconic
            self._last_fg_self = fg_self
            self._last_fg_taskbar = fg_taskbar
            self._last_fg_allowed = fg_allowed
            self._state_ready = True
        elif (
            entered
            and visible
            and not iconic
            and not self._last_iconic
            # 点之前笔记已经是"游戏/笔记在前台"的置顶状态，才把这次点击当成隐藏；
            # 从浏览器等普通窗口点任务栏叫回笔记时，保持正常的"切到前台"行为。
            and (self._last_fg_allowed or self._taskbar_prev_allowed)
            # 光标还在任务栏上，或刚才扫到过任务栏；最小化状态下恢复则不补刀。
            and (
                fg_taskbar
                or now - self._taskbar_seen_at <= 0.8
                or self._cursor_over_taskbar()
            )
        ):
            self._ui(self._minimize_on_ui)

        # 最小化时始终占用 M，否则叫不回来；
        # 其余时候只在游戏/笔记自己是前台时占用。
        allowed = iconic or fg_allowed
        if allowed and not self._registered and now >= self._retry_at:
            if user32.RegisterHotKey(
                None, HOTKEY_ID, MOD_CONTROL | MOD_NOREPEAT, ord("J")
            ):
                self._registered = True
                log.info("Ctrl+J registered")
            else:
                # 别的程序可能已经占了全局 Ctrl+J；过两秒再试，不要每 40ms 刷一次
                self._retry_at = now + 2.0
                if now - self._last_hotkey_log >= 10.0:
                    self._last_hotkey_log = now
                    log.warning(
                        "RegisterHotKey failed (error=%s); will retry",
                        ctypes.get_last_error(),
                    )
        elif not allowed and self._registered:
            self._unregister()

        # 只有游戏或笔记自己是前台时才置顶；切到别的程序就恢复普通窗口。
        # 最小化期间不动，唤回时由 _apply_saved_placement 按当前前台决定。
        if not iconic:
            if fg_allowed != self._topmost:
                self._set_topmost(fg_allowed)

        # 记录前台历史，供下一次轮询判断"这次激活是不是任务栏点击"。
        if fg_taskbar:
            self._taskbar_seen_at = now
            if not self._last_fg_taskbar:
                self._taskbar_prev_allowed = self._last_fg_allowed
        elif not fg_self:
            # 切到了别的普通程序，之前那次"游戏在前台"的置顶状态就不算数了
            self._taskbar_seen_at = 0.0
            self._taskbar_prev_allowed = False

        self._last_fg_self = fg_self
        self._last_fg_taskbar = fg_taskbar
        self._last_fg_allowed = fg_allowed
        self._last_iconic = iconic

        # 只取本线程的 WM_HOTKEY，不要把线程队列里的其他消息一并吞掉。
        msg = wintypes.MSG()
        while user32.PeekMessageW(
            ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, PM_REMOVE
        ):
            if int(msg.wParam) == HOTKEY_ID:
                # 每次按键都要生效；不要做去抖，快速连按不能被吞掉。
                self._toggle()

    def _foreground_snapshot(self, hwnd: int) -> tuple[bool, bool, bool]:
        fg = user32.GetForegroundWindow()
        if not fg:
            return False, False, False
        root = user32.GetAncestor(fg, GA_ROOT) or fg
        fg_self = int(root) == int(hwnd)
        fg_taskbar = _class_name(root) in TASKBAR_CLASSES
        return fg_self, fg_taskbar, self._allowed_root(root)

    def _foreground_allowed(self) -> bool:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        return self._allowed_root(root)

    def game_foreground(self) -> bool:
        """只认游戏在前台，用于恢复时决定要不要把笔记带到前台。

        最小化的一瞬间，前台窗口可能还挂在笔记自己身上；这时不能把它
        当成“游戏在前台”，否则恢复会不抢焦点，测试里的笔记会留在前台。
        """
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(root), ctypes.byref(pid))
        if not pid.value:
            return False
        return _process_name(pid.value) == GAME_EXE

    def _is_self_foreground(self) -> bool:
        hwnd = self._hwnd
        fg = user32.GetForegroundWindow()
        if not hwnd or not fg:
            return False
        root = user32.GetAncestor(fg, GA_ROOT) or fg
        return int(root) == int(hwnd)

    def _cursor_captured(self) -> bool:
        """别的程序（多半是游戏）是不是把鼠标裁剪住了？

        游戏用 ClipCursor 把光标锁在窗口中心时，GetClipCursor 返回的矩形比
        整个虚拟桌面小；没有裁剪时返回的就是桌面矩形。只看形状，不认进程名，
        这样全屏游戏、窗口化游戏、别的模拟器都能覆盖到。
        """
        rect = wintypes.RECT()
        if not user32.GetClipCursor(ctypes.byref(rect)):
            return False
        vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
        vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
        vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
        vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
        return (
            rect.left > vx + 1
            or rect.top > vy + 1
            or rect.right < vx + vw - 1
            or rect.bottom < vy + vh - 1
        )

    def _grab_foreground(self) -> None:
        """把笔记抢到前台，并解除游戏对光标的裁剪。

        无边框游戏在前台时会 ClipCursor 把鼠标钉在窗口中心，笔记只是置顶、
        不拿焦点的话光标既动不了也点不到笔记（用户 2026-12-09 反馈）。
        先把前台抢过来（AttachThreadInput 绕开 Windows 的前台锁），再
        ClipCursor(NULL) 清掉游戏留下的裁剪；光标如果不在笔记范围内，
        顺手挪到笔记中心，省得用户先找鼠标。
        """
        hwnd = self._hwnd
        if not hwnd:
            return
        game_was = self.game_foreground()
        try:
            fg = user32.GetForegroundWindow()
            if fg and int(fg) != int(hwnd):
                tid_fg = user32.GetWindowThreadProcessId(fg, None)
                tid_me = kernel32.GetCurrentThreadId()
                attached = False
                if tid_fg and tid_me and int(tid_fg) != int(tid_me):
                    attached = bool(
                        user32.AttachThreadInput(tid_me, tid_fg, True)
                    )
                try:
                    ok = bool(user32.SetForegroundWindow(hwnd))
                finally:
                    if attached:
                        user32.AttachThreadInput(tid_me, tid_fg, False)
            else:
                ok = bool(user32.SetForegroundWindow(hwnd))
            if not ok:
                # 前台锁偶尔还是拦得住（对方进程权限更高时常见）；
                # SwitchToThisWindow 是任务栏用的那条路，兜底再试一次。
                user32.SwitchToThisWindow(hwnd, True)
                log.info("SetForegroundWindow failed, used SwitchToThisWindow")
            # 游戏失焦后一般会自己放开；有的只在启动时锁一次，这句兜底
            user32.ClipCursor(None)
            if game_was:
                # 只在从游戏里唤回时挪光标；从桌面/任务栏启动不要动用户的鼠标
                self._cursor_into_window()
            log.info("grabbed foreground, cursor clip released")
        except Exception:
            log.exception("could not grab foreground")

    def _cursor_into_window(self) -> None:
        """光标被锁在屏幕中心时多半不在笔记上，挪到笔记中心。"""
        hwnd = self._hwnd
        rect = wintypes.RECT()
        if not hwnd or not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return
        inside = (
            rect.left <= pt.x <= rect.right and rect.top <= pt.y <= rect.bottom
        )
        if not inside:
            user32.SetCursorPos(
                (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
            )

    def _allowed_root(self, root) -> bool:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(root), ctypes.byref(pid))
        if not pid.value:
            return False
        if pid.value == self._last_pid:
            return self._last_allowed

        allowed = pid.value == os.getpid() or _process_name(pid.value) == GAME_EXE
        self._last_pid = pid.value
        self._last_allowed = allowed
        return allowed

    def _ensure_minimize_box(self, hwnd: int) -> None:
        try:
            style = user32.GetWindowLongW(wintypes.HWND(hwnd), GWL_STYLE) & 0xFFFFFFFF
            if not style & WS_MINIMIZEBOX:
                user32.SetWindowLongW(
                    wintypes.HWND(hwnd), GWL_STYLE, style | WS_MINIMIZEBOX
                )
        except Exception:
            now = time.monotonic()
            if now - self._last_style_log >= 10.0:
                self._last_style_log = now
                log.warning("could not add WS_MINIMIZEBOX", exc_info=True)

    # ---- 点窗口外面就收起 ----
    def _ensure_deactivate_hook(self) -> None:
        """把 WinForms 的 Activated / Deactivate 挂上，只在 UI 线程里挂一次。"""

        def attach() -> None:
            try:
                form = self._window.native
                form.Activated += self._on_activated
                form.Deactivate += self._on_deactivate
                self._deactivate_hooked = True
                log.info("deactivate hook attached")
            except Exception:
                log.exception("could not attach the deactivate hook")

        self._ui(attach)

    def _on_activated(self, _sender=None, _args=None) -> None:
        now = time.monotonic()
        if not self._first_activated_at:
            self._first_activated_at = now

    def _on_deactivate(self, _sender=None, _args=None) -> None:
        """窗口失焦（点了别的程序或桌面空白处）就排一次收起。

        这里只记时间戳，真正最小化交给轮询线程等 HIDE_DELAY 之后再确认：
        点窗口自身也可能触发一次 Deactivate（激活在窗体和 WebView2 子控件
        之间抖一下），当场就收会和紧跟着的 Activate 打成来回，表现为
        窗口疯狂闪烁。晚 200 毫秒看一眼前台，抖动自己就过去了。

        两个例外，否则会把功能弄坏：
        - 点到任务栏：交给任务栏那套逻辑，不然按钮会点不动；
        - 刚打开或刚被 Ctrl+J 叫回来的那一瞬间，别一落地就被收掉。

        切到游戏**不再**例外（2026-12-09）：笔记激活后点回游戏，游戏会重新
        ClipCursor 锁住鼠标，笔记再压着中间就没法玩；被动悬浮（笔记没激活过、
        焦点一直在游戏）不会触发 Deactivate，所以那种用法不受影响。
        """
        if self._stop_event.is_set() or not self._hwnd or self._hide_pending_at:
            return
        now = time.monotonic()
        if now - self._restored_at < 0.35:
            log.info("deactivate ignored: just restored")
            return
        if not self._first_activated_at:
            log.info("deactivate ignored: window never activated")
            return
        if now - self._first_activated_at < 1.2:
            log.info("deactivate ignored: window just activated")
            return
        if now - self._last_hide_at < 0.5:
            return
        if user32.IsIconic(self._hwnd) or not user32.IsWindowVisible(self._hwnd):
            return
        log.info("deactivate scheduled")
        self._hide_pending_at = now

    def _maybe_hide_pending(self, now: float, fg_self: bool, fg_taskbar: bool) -> None:
        """Deactivate 排下的收起，到这里复核一次再动手。"""
        if not self._hide_pending_at or now - self._hide_pending_at < HIDE_DELAY:
            return
        self._hide_pending_at = 0.0
        hwnd = self._hwnd
        if not hwnd or user32.IsIconic(hwnd) or not user32.IsWindowVisible(hwnd):
            return
        # 2026-12-09 起不再因为「游戏在前台」就不收：笔记被激活后点回游戏，
        # 游戏会重新 ClipCursor 把鼠标锁在中心，笔记再压在屏幕中间就没法玩了。
        # 被动的悬浮层（笔记从未激活、游戏一直有焦点）根本不会触发 Deactivate，
        # 所以「边玩边看」不受影响——那种情况下点游戏不会走到这里。
        if fg_self or fg_taskbar:
            log.info("hide cancelled: fg_self=%s fg_taskbar=%s", fg_self, fg_taskbar)
            return
        log.info("deactivate -> hide")
        self._last_hide_at = now
        self._ui(self._minimize_on_ui)

    def _cursor_over_taskbar(self) -> bool:
        pt = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return False
        target = user32.WindowFromPoint(pt)
        if not target:
            return False
        root = user32.GetAncestor(target, GA_ROOT) or target
        return _class_name(root) in TASKBAR_CLASSES

    def _on_minimized(self, *_args) -> None:
        # event.set() 在线程里跑处理器，这里只读 Win32 状态，不碰 WinForms
        self._capture_placement()

    def _on_restored(self, *_args) -> None:
        # 外部（任务栏 / Win+D）恢复时，把尺寸、位置和窗口区域纠正回来
        self._ui(self._apply_saved_placement)

    def _capture_placement(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        try:
            wp = WINDOWPLACEMENT()
            wp.length = ctypes.sizeof(wp)
            if not user32.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(wp)):
                return
            r = wp.rcNormalPosition
            w = int(r.right - r.left)
            h = int(r.bottom - r.top)
            if w > 200 and h > 200:
                self._saved_rect = (int(r.left), int(r.top), w, h)
        except Exception:
            log.warning("could not capture the window placement", exc_info=True)

    def _unregister(self) -> None:
        if self._registered:
            if not user32.UnregisterHotKey(None, HOTKEY_ID):
                log.warning(
                    "UnregisterHotKey failed (error=%s)", ctypes.get_last_error()
                )
            self._registered = False

    def _set_topmost(self, value: bool) -> None:
        def apply() -> None:
            try:
                self._window.native.TopMost = value
                self._topmost = value
            except Exception:
                log.exception("could not change the topmost state")

        self._ui(apply)

    # ---- UI 线程 ----
    def _ui(self, func) -> None:
        try:
            from System import Action

            form = self._window.native
            if form.InvokeRequired:
                form.Invoke(Action(func))
            else:
                func()
        except Exception:
            log.exception("could not marshal a UI action")

    def minimize(self) -> None:
        """给界面上的最小化按钮用。"""
        self._ui(self._minimize_on_ui)

    def _toggle(self) -> None:
        self._ui(self._toggle_on_ui)

    def _toggle_on_ui(self) -> None:
        if not self._hwnd:
            return
        iconic = bool(user32.IsIconic(self._hwnd))
        log.info("toggle (iconic=%s)", iconic)
        if iconic:
            self._restore_on_ui()
        elif self._is_self_foreground():
            self._minimize_on_ui()
        else:
            # 笔记还在屏幕上、但焦点在别的程序（多半是游戏）：这次按 Ctrl+J
            # 先把笔记抢回来，再按一次才收起。否则它会一直「可见但点不动」。
            log.info("toggle: visible but not focused -> activate")
            self._grab_foreground()

    def _minimize_on_ui(self) -> None:
        hwnd = self._hwnd
        if not hwnd or user32.IsIconic(hwnd):
            return
        try:
            form = self._window.native
            # 透明窗口首次 resize 是裸 SetWindowPos，WinForms 的 RestoreBounds
            # 还停在创建时的小尺寸。这里自己记住最小化前的矩形，唤回时原样放回去。
            self._saved_rect = (
                int(form.Left),
                int(form.Top),
                int(form.Width),
                int(form.Height),
            )
        except Exception:
            self._saved_rect = None
        if self._on_minimize is not None:
            try:
                self._on_minimize()
            except Exception:
                log.exception("on_minimize callback failed")
        user32.ShowWindow(hwnd, SW_MINIMIZE)

    def _restore_on_ui(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        # 记一笔：刚叫回来的时候 Windows 可能补一个 Deactivate，别立刻又收回去
        self._restored_at = time.monotonic()
        if self._saved_rect is None:
            # 外部最小化时没经过 _minimize_on_ui，最小化状态下也能取到原矩形
            self._capture_placement()
        allowed = self.game_foreground()
        log.info("restore (game_foreground=%s)", allowed)
        if allowed:
            # 游戏在前台也直接把笔记抢到前台（2026-12-09 第二轮）。
            # 之前只想置顶不抢焦点，但那样笔记根本没有焦点：点它自己要激活一次，
            # 点外面又因为没有「失焦」事件而永远不收起；再加上 Unity 每帧把光标
            # 拉回中心并隐藏，看得到点不到。现在统一「唤回 = 可操作」。
            user32.ShowWindow(hwnd, SW_RESTORE)
            log.info("restore: cursor_captured=%s", self._cursor_captured())
            self._grab_foreground()
        else:
            # 从浏览器/桌面唤回：把笔记带到前台。否则恢复后笔记没有焦点，
            # 热键会立刻注销，用户再按 Ctrl+J 就关不掉了。
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
        self._apply_saved_placement()

    def _apply_saved_placement(self) -> None:
        hwnd = self._hwnd
        if not hwnd:
            return
        rect = self._saved_rect
        self._saved_rect = None
        top = self._foreground_allowed()
        # 只有游戏/笔记在前台才置顶，否则按普通窗口放回来
        # （从普通程序唤回时，_restore_on_ui 已经先把笔记带到前台）
        insert_after = wintypes.HWND(-1 if top else -2)  # HWND_TOPMOST / HWND_NOTOPMOST
        if rect:
            user32.SetWindowPos(
                hwnd,
                insert_after,
                rect[0],
                rect[1],
                rect[2],
                rect[3],
                SWP_NOACTIVATE,
            )
        else:
            user32.SetWindowPos(
                hwnd,
                insert_after,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        self._topmost = top
        if self._on_restore is not None:
            try:
                self._on_restore()
            except Exception:
                log.exception("on_restore callback failed")
