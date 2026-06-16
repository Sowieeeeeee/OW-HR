"""热键模块：全局 PTT（Push-to-Talk）热键监听。

使用 keyboard 库注册全局热键，支持按住/松开回调。
默认热键: 数字 2 键。
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

import keyboard


# ── 热键标识符映射 ─────────────────────────────────────

HOTKEY_ALIASES: dict[str, str] = {
    "mouse_x1": "xbutton1",
    "mouse_x2": "xbutton2",
}


def _resolve_hotkey(hotkey: str) -> str:
    """将用户友好的热键名解析为 keyboard 库的按键标识符。"""
    return HOTKEY_ALIASES.get(hotkey, hotkey)


class HotkeyManager:
    """管理全局 PTT 热键。

    用法:
        mgr = HotkeyManager("2", on_press=handle_press, on_release=handle_release)
        mgr.start()
        ...
        mgr.stop()
    """

    def __init__(
        self,
        hotkey: str,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
    ):
        """
        Args:
            hotkey: keyboard 库按键标识符（如 "2", "xbutton1", "ctrl+shift+x"）。
            on_press: 按下回调（无参数）。
            on_release: 松开回调（无参数）。
        """
        self._hotkey: str = _resolve_hotkey(hotkey)
        self._on_press: Callable[[], None] = on_press
        self._on_release: Callable[[], None] = on_release
        self._running: bool = False
        self._pressed: bool = False

    # ── 公共 API ─────────────────────────────────────

    def start(self) -> None:
        """注册全局热键并开始监听。"""
        if self._running:
            return
        self._running = True

        keyboard.on_press_key(
            self._hotkey,
            self._handle_press,
            suppress=True,  # 阻止按键事件传播到其它应用
        )
        keyboard.on_release_key(
            self._hotkey,
            self._handle_release,
        )

    def stop(self) -> None:
        """停止监听并取消所有热键注册。"""
        if not self._running:
            return
        self._running = False
        self._pressed = False
        keyboard.unhook_all()

    @property
    def hotkey(self) -> str:
        return self._hotkey

    @property
    def is_pressed(self) -> bool:
        return self._pressed

    # ── 内部回调 ─────────────────────────────────────

    def _handle_press(self, event: keyboard.KeyboardEvent) -> None:
        """处理按下事件（防连发）。"""
        if not self._running or self._pressed:
            return
        self._pressed = True
        # 在主线程安全地触发回调
        threading.Thread(target=self._on_press, daemon=True).start()

    def _handle_release(self, event: keyboard.KeyboardEvent) -> None:
        """处理松开事件。"""
        if not self._running:
            return
        if not self._pressed:
            return
        self._pressed = False
        threading.Thread(target=self._on_release, daemon=True).start()
