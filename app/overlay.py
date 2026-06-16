"""浮窗模块：PyQt5 置顶透明窗口 + 淡入淡出动画。

窗口属性:
  - WS_EX_TOPMOST      — 始终置顶
  - WS_EX_TRANSPARENT  — 鼠标穿透（除顶部手柄区域）
  - WS_EX_NOACTIVATE   — 不抢键盘焦点
  - WS_EX_LAYERED      — 分层窗口，支持透明背景
  - WS_EX_TOOLWINDOW   — 不显示在任务栏
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PyQt5.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
)
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt5.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

# ── Win32 常量 ──────────────────────────────────────────

WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080

WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
HTCAPTION = 2

# 窗口尺寸
OVERLAY_WIDTH = 420
OVERLAY_MIN_HEIGHT = 80
DRAG_HANDLE_HEIGHT = 24
OVERLAY_PADDING = 16
OVERLAY_RADIUS = 12

# 颜色
BG_COLOR = QColor(20, 20, 30)
TEXT_COLOR = QColor(240, 240, 245)
HANDLE_COLOR = QColor(100, 100, 120)
ACCENT_COLOR = QColor(0, 180, 120)


def _make_window_style(hwnd: int, *, transparent: bool = True) -> None:
    """设置 Win32 扩展窗口样式。"""
    ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
    ex_style |= WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TOOLWINDOW
    if transparent:
        ex_style |= WS_EX_TRANSPARENT
    else:
        ex_style &= ~WS_EX_TRANSPARENT
    ctypes.windll.user32.SetWindowLongW(hwnd, -20, ex_style)


class Overlay(QWidget):
    """PyQt5 透明穿透浮窗。"""

    def __init__(
        self,
        opacity: float = 0.85,
        auto_hide_seconds: int = 6,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)

        self._opacity: float = opacity
        self._auto_hide_seconds: int = auto_hide_seconds
        self._hide_timer: QTimer | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._drag_start: QPoint | None = None

        self._init_ui()
        self._init_animations()

        self.hide()  # 初始隐藏

    # ── UI 初始化 ─────────────────────────────────────

    def _init_ui(self) -> None:
        """构建浮窗布局。"""
        self.setWindowTitle("OW Counter Pick")
        self.setFixedWidth(OVERLAY_WIDTH)
        self.setMinimumHeight(OVERLAY_MIN_HEIGHT)

        # Qt 标志
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.SubWindow
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)

        # 设置最小尺寸
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)

        # ── 手柄栏 ──
        self._handle_bar = QWidget(self)
        self._handle_bar.setFixedHeight(DRAG_HANDLE_HEIGHT)
        self._handle_bar.setCursor(Qt.OpenHandCursor)

        handle_layout = QHBoxLayout(self._handle_bar)
        handle_layout.setContentsMargins(12, 2, 12, 2)
        handle_layout.setSpacing(8)

        self._handle_dot = QLabel("⋮⋮")
        self._handle_dot.setStyleSheet("color: #888; font-size: 12px;")
        self._handle_dot.setFixedWidth(20)
        handle_layout.addWidget(self._handle_dot)

        self._handle_title = QLabel("OW Counter Pick")
        self._handle_title.setStyleSheet("color: #aaa; font-size: 11px;")
        handle_layout.addWidget(self._handle_title)
        handle_layout.addStretch()

        # ── 内容区 ──
        self._content = QWidget(self)
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(
            OVERLAY_PADDING, 8, OVERLAY_PADDING, OVERLAY_PADDING
        )
        content_layout.setSpacing(8)

        # 状态图标
        self._icon_label = QLabel()
        self._icon_label.setStyleSheet("font-size: 28px;")
        self._icon_label.setAlignment(Qt.AlignCenter)
        content_layout.addWidget(self._icon_label)

        # 主文本
        self._text_label = QLabel("就绪")
        self._text_label.setWordWrap(True)
        self._text_label.setStyleSheet(
            f"color: {TEXT_COLOR.name()}; font-size: 14px; padding: 4px 0;"
        )
        content_layout.addWidget(self._text_label)

        # 副文本（文件名 / 状态详情）
        self._sub_text = QLabel()
        self._sub_text.setWordWrap(True)
        self._sub_text.setStyleSheet("color: #999; font-size: 11px;")
        content_layout.addWidget(self._sub_text)

        # ── 根布局 ──
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._handle_bar)
        root.addWidget(self._content)

    def _init_animations(self) -> None:
        """初始化淡入淡出定时器和动画。"""
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.fade_out)

    # ── 绘制 ──────────────────────────────────────────

    def paintEvent(self, event) -> None:
        """自绘圆角背景。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 圆角矩形路径
        path = QPainterPath()
        rect = QRect(0, 0, self.width(), self.height())
        path.addRoundedRect(QRect(0.0, 0.0, float(self.width()), float(self.height())),
                            OVERLAY_RADIUS, OVERLAY_RADIUS)

        # 背景填充
        bg = QColor(BG_COLOR)
        bg.setAlphaF(self._opacity)
        painter.fillPath(path, bg)

        # 边框
        pen = QPen(QColor(60, 60, 70, 180))
        pen.setWidthF(1.0)
        painter.setPen(pen)
        painter.drawPath(path)

        # 手柄底部分隔线
        pen2 = QPen(QColor(50, 50, 60, 120))
        pen2.setWidthF(0.5)
        painter.setPen(pen2)
        painter.drawLine(
            OVERLAY_PADDING, DRAG_HANDLE_HEIGHT,
            self.width() - OVERLAY_PADDING, DRAG_HANDLE_HEIGHT,
        )

    # ── 拖拽 ──────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and event.y() <= DRAG_HANDLE_HEIGHT:
            self._drag_start = event.globalPos() - self.frameGeometry().topLeft()
            self._handle_bar.setCursor(Qt.ClosedHandCursor)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_start is not None:
            self.move(event.globalPos() - self._drag_start)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton and self._drag_start is not None:
            self._drag_start = None
            self._handle_bar.setCursor(Qt.OpenHandCursor)
            event.accept()

    # ── Win32 鼠标穿透 ────────────────────────────────

    def nativeEvent(self, event_type: bytes, message: int) -> tuple:
        """处理 WM_NCHITTEST 实现区域穿透。"""
        try:
            msg = ctypes.wintypes.MSG.from_address(int(message))
        except Exception:
            return False, 0

        if msg.message == WM_NCHITTEST:
            x = (msg.lParam & 0xFFFF) - self.geometry().x()
            y = ((msg.lParam >> 16) & 0xFFFF) - self.geometry().y()
            if 0 <= y <= DRAG_HANDLE_HEIGHT:
                return True, HTCAPTION
            else:
                return True, HTTRANSPARENT

        return False, 0

    def showEvent(self, event) -> None:
        """窗口显示时应用 Win32 样式。"""
        super().showEvent(event)
        hwnd = int(self.winId())
        _make_window_style(hwnd, transparent=True)

    # ── 公开 API ──────────────────────────────────────

    def show_recording_indicator(self) -> None:
        """显示录音中的提示浮窗。"""
        self._cancel_hide()
        self._icon_label.setText("🎤")
        self._text_label.setText("正在录音...")
        self._sub_text.setText("松开热键结束录音")
        self._adjust_height()
        self._fade_in()

    def show_text(self, text: str, sub_text: str = "") -> None:
        """显示文本结果。

        Args:
            text: 主文本内容。
            sub_text: 副文本（如状态详情）。
        """
        self._cancel_hide()
        self._icon_label.setText("✅")
        self._text_label.setText(text)
        if sub_text:
            self._sub_text.setText(sub_text)
        else:
            self._sub_text.setText("")
        self._adjust_height()
        self._fade_in()

        # 启动自动隐藏定时器
        self._hide_timer.start(self._auto_hide_seconds * 1000)

    def show_processing(self) -> None:
        """显示处理中状态 ⏳。"""
        self._cancel_hide()
        self._icon_label.setText("⏳")
        self._text_label.setText("正在思考...")
        self._sub_text.setText("STT 转写 + AI 分析中")
        self._adjust_height()
        self._fade_in()

    def show_result(self, markdown_text: str) -> None:
        """渲染 API 返回的英雄档案（Markdown → 格式化文本）。

        PR-03 基础渲染：保留 emoji + 调整字号适配浮窗。
        PR-08 增强：完整 Markdown → HTML 渲染。

        Args:
            markdown_text: Claude API 返回的 Markdown 格式英雄档案。
        """
        self._cancel_hide()
        self._icon_label.setText("")
        self._text_label.setText(markdown_text)
        self._sub_text.setText("")
        self._adjust_height()
        self._fade_in()

        # 启动自动隐藏定时器（结果展示时间可稍长）
        self._hide_timer.start(self._auto_hide_seconds * 1000)

    def show_error(self, message: str) -> None:
        """显示错误提示。

        Args:
            message: 简短错误描述。
        """
        self._cancel_hide()
        self._icon_label.setText("❌")
        self._text_label.setText(message)
        self._sub_text.setText("请检查配置或重试")
        self._adjust_height()
        self._fade_in()
        self._hide_timer.start(self._auto_hide_seconds * 1000)

    # show_placeholder_result 保留用于 PR-02 降级模式（无 API key 时）
    def show_placeholder_result(self, wav_path: str) -> None:
        """PR-02 降级：展示录音完成状态（无 API 时使用）。"""
        import os
        fname = os.path.basename(wav_path)
        self.show_text(
            "录音完成 — 未配置 API Key",
            f"文件: {fname}\n请在 config.yaml 中设置 anthropic_api_key",
        )

    def fade_out(self) -> None:
        """淡出动画（0.3s）→ 隐藏。"""
        if self._fade_anim and self._fade_anim.state() == QPropertyAnimation.Running:
            self._fade_anim.stop()

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(300)
        self._fade_anim.setStartValue(self.windowOpacity())
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim.finished.connect(self._on_fade_out_done)
        self._fade_anim.start()

    # ── 内部方法 ──────────────────────────────────────

    def _fade_in(self) -> None:
        """淡入动画（0.2s）。"""
        self.show()
        if self._fade_anim and self._fade_anim.state() == QPropertyAnimation.Running:
            self._fade_anim.stop()

        self._fade_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade_anim.setDuration(200)
        self._fade_anim.setStartValue(self.windowOpacity() if self.isVisible() else 0.0)
        self._fade_anim.setEndValue(self._opacity)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim.start()

    def _on_fade_out_done(self) -> None:
        """淡出完成回掉。"""
        self.hide()
        # 重置占位内容
        self._icon_label.setText("")
        self._text_label.setText("就绪")

    def _cancel_hide(self) -> None:
        """取消自动隐藏定时器和进行中的淡出动画。"""
        if self._hide_timer and self._hide_timer.isActive():
            self._hide_timer.stop()
        if self._fade_anim and self._fade_anim.state() == QPropertyAnimation.Running:
            self._fade_anim.stop()

    def _adjust_height(self) -> None:
        """根据内容自适应调整高度。"""
        self._content.adjustSize()
        content_h = self._content.sizeHint().height()
        total_h = DRAG_HANDLE_HEIGHT + content_h
        self.setFixedHeight(max(total_h, OVERLAY_MIN_HEIGHT))

    def set_opacity(self, opacity: float) -> None:
        """动态修改背景不透明度。"""
        self._opacity = max(0.0, min(1.0, opacity))
        self.update()

    def set_auto_hide_seconds(self, seconds: int) -> None:
        """动态修改自动隐藏延迟。"""
        self._auto_hide_seconds = max(1, seconds)
