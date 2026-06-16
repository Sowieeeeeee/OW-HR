"""应用入口：系统托盘图标 + 生命周期管理 + 端到端编排。

启动流程:
  1. 读取 config.yaml / config.example.yaml
  2. 创建 QApplication（托盘模式）
  3. 初始化 STT 引擎（faster-whisper）
  4. 初始化 Claude API 客户端
  5. 创建系统托盘图标 + 右键菜单
  6. 创建透明浮窗（默认隐藏）
  7. 注册全局 PTT 热键
  8. 初始化录音器
  9. 进入 Qt 事件循环

端到端链路（PR-03）:
  按住热键 → 录音 → STT 转写 → 误触发过滤 → Claude API → 浮窗渲染

用法:
    python -m app.main
    python app/main.py
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

from PyQt5.QtCore import Qt, QTimer, QMetaObject, Q_ARG
from PyQt5.QtGui import QIcon, QPixmap, QPainter, QColor, QFont
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
    QWidget,
)

from app.audio_capture import AudioCapture
from app.config import AppConfig
from app.hotkey import HotkeyManager
from app.overlay import Overlay

# PR-03 新增
from app.stt import Transcriber
from app.api_client import APIClient

# PR-04 新增
from skill.composition_scorer import CompositionScorer


# ── 应用常量 ────────────────────────────────────────────

APP_NAME = "OW Counter Pick"
APP_ID = "ow_counter_pick"


def _make_tray_icon() -> QIcon:
    """程序化生成 32x32 托盘图标（绿色 OW 标识）。"""
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    # 深色圆底
    painter.setBrush(QColor(30, 30, 40))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(2, 2, 28, 28)

    # 绿色 OW 文字
    painter.setPen(QColor(0, 210, 130))
    font = QFont("Arial", 13, QFont.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "OW")

    painter.end()
    return QIcon(pixmap)


class OWCounterPickApp:
    """桌面浮窗应用主控制器（PR-03 端到端贯通）。"""

    def __init__(self):
        self._config: AppConfig = AppConfig.load()

        # ── 核心模块 ──
        self._audio: AudioCapture = AudioCapture(
            device_id=self._config.audio_device_id,
            sample_rate=self._config.sample_rate,
        )
        self._overlay: Overlay = Overlay(
            opacity=self._config.overlay_opacity,
            auto_hide_seconds=self._config.auto_hide_seconds,
        )

        # STT 引擎（懒初始化，启动时验证）
        self._stt: Transcriber | None = None

        # 阵容评分引擎（PR-04）
        self._scorer: CompositionScorer | None = None

        # API 客户端（有 key 才初始化）
        self._api: APIClient | None = None
        if self._config.anthropic_api_key:
            self._api = APIClient(
                api_key=self._config.anthropic_api_key,
                model=self._config.api_model,
                max_tokens=self._config.api_max_tokens,
                temperature=self._config.api_temperature,
                timeout=self._config.api_timeout,
            )

        self._hotkey: HotkeyManager = HotkeyManager(
            hotkey=self._config.hotkey,
            on_press=self._on_ptt_press,
            on_release=self._on_ptt_release,
        )

        self._tray: QSystemTrayIcon | None = None
        self._main_window: QWidget | None = None

        # ── 并发控制 ──
        self._processing: bool = False       # 当前是否在处理查询
        self._cancel_flag: bool = False      # 取消当前处理
        self._process_lock = threading.Lock()

    # ── 初始化 ───────────────────────────────────────

    def initialize(self) -> None:
        """初始化托盘、浮窗、热键、STT 引擎。"""
        # 浮窗初始位置
        if self._config.overlay_position_x is not None:
            self._overlay.move(
                self._config.overlay_position_x,
                self._config.overlay_position_y or 60,
            )
        else:
            screen = QApplication.primaryScreen()
            if screen:
                geo = screen.availableGeometry()
                self._overlay.move(geo.right() - 440, 60)

        # 托盘
        self._setup_tray()

        # 热键
        self._hotkey.start()

        # 清理旧录音
        AudioCapture.cleanup_old_recordings()

        # 后台预热 STT 模型 + 阵容评分器（不阻塞 UI）
        threading.Thread(target=self._warmup_stt, daemon=True).start()

    def _warmup_stt(self) -> None:
        """后台预热 STT 模型 + 阵容评分器。"""
        try:
            self._stt = Transcriber(
                model_size=self._config.stt_model_size,
                device=self._config.stt_device,
                compute_type=self._config.stt_compute_type,
            )
            ok = self._stt.ensure_model()
            if ok:
                print("[INFO] STT 模型就绪")
            else:
                print("[WARN] STT 模型加载失败，将使用降级模式")
                self._stt = None
        except Exception as e:
            print(f"[WARN] STT 初始化失败: {e}")
            self._stt = None

        # 初始化阵容评分器
        try:
            self._scorer = CompositionScorer()
            print("[INFO] 阵容评分器就绪")
        except Exception as e:
            print(f"[WARN] 阵容评分器初始化失败: {e}")
            self._scorer = None

    def _setup_tray(self) -> None:
        """创建系统托盘图标和右键菜单。"""
        icon = _make_tray_icon()

        self._tray = QSystemTrayIcon(icon, self._main_window)
        self._tray.setToolTip(APP_NAME)

        menu = QMenu()

        # 状态行
        stt_status = "STT 就绪" if self._stt else "STT 加载中..."
        api_status = "API 就绪" if self._api else "API Key 未设置"
        status_line = f"OW Counter Pick — {stt_status} | {api_status}"
        status_action = QAction(status_line)
        status_action.setEnabled(False)
        menu.addAction(status_action)

        hotkey_action = QAction(f"PTT 热键: 按住 [{self._config.hotkey}] 说话")
        hotkey_action.setEnabled(False)
        menu.addAction(hotkey_action)

        menu.addSeparator()

        # 测试浮窗
        test_action = QAction("显示测试浮窗")
        test_action.triggered.connect(self._show_test_overlay)
        menu.addAction(test_action)

        menu.addSeparator()

        quit_action = QAction("退出")
        quit_action.triggered.connect(self.shutdown)
        menu.addAction(quit_action)

        self._tray.setContextMenu(menu)
        self._tray.show()

    # ── PTT 回调 ─────────────────────────────────────

    def _on_ptt_press(self) -> None:
        """PTT 按下 → 取消前次处理 + 开始录音。"""
        # 取消正在进行的处理
        with self._process_lock:
            if self._processing:
                self._cancel_flag = True

        try:
            self._audio.start_recording()
        except Exception as e:
            print(f"[ERROR] 录音启动失败: {e}")
            if self._tray:
                self._tray.showMessage(
                    APP_NAME, f"录音失败: {e}",
                    QSystemTrayIcon.Warning, 3000,
                )
            return

        # 显示录音提示
        QMetaObject.invokeMethod(
            self._overlay, "show_recording_indicator",
            Qt.QueuedConnection,
        )

    def _on_ptt_release(self) -> None:
        """PTT 松开 → 停止录音 + 开启处理流程。"""
        # 停止录音
        try:
            wav_path = self._audio.stop_recording()
        except Exception as e:
            print(f"[ERROR] 录音停止失败: {e}")
            QMetaObject.invokeMethod(
                self._overlay, "fade_out",
                Qt.QueuedConnection,
            )
            return

        print(f"[INFO] 录音完成: {wav_path}")

        # 清理取消标志
        with self._process_lock:
            self._processing = True
            self._cancel_flag = False

        # 显示处理中
        QMetaObject.invokeMethod(
            self._overlay, "show_processing",
            Qt.QueuedConnection,
        )

        # 后台线程执行 STT + API
        threading.Thread(
            target=self._process_query,
            args=(wav_path,),
            daemon=True,
        ).start()

    def _process_query(self, wav_path: str) -> None:
        """后台线程：STT 转写 → 误触发过滤 → API 查询 → UI 更新。

        Args:
            wav_path: 录音 WAV 文件路径。
        """
        try:
            # ── 阶段 1: STT 转写 ──
            if self._cancel_flag:
                self._finish_processing()
                return

            if self._stt is None:
                # STT 未就绪 → 降级显示占位
                self._finish_processing()
                QMetaObject.invokeMethod(
                    self._overlay, "show_placeholder_result",
                    Qt.QueuedConnection, Q_ARG(str, wav_path),
                )
                return

            result = self._stt.transcribe(wav_path)

            # 误触发过滤
            if not result.is_valid(
                self._config.stt_confidence_threshold,
                self._config.stt_min_text_length,
            ):
                print(
                    f"[INFO] 误触发丢弃: conf={result.confidence:.2f} "
                    f"len={len(result.text)} text={result.text!r}"
                )
                self._finish_processing()
                QMetaObject.invokeMethod(
                    self._overlay, "fade_out",
                    Qt.QueuedConnection,
                )
                return

            print(f"[INFO] STT: {result.text} (conf={result.confidence:.2f})")

            if self._cancel_flag:
                self._finish_processing()
                return

            # ── 阶段 2: API 查询 ──
            if self._api is None:
                # 无 API key → 降级显示 STT 结果
                self._finish_processing()
                QMetaObject.invokeMethod(
                    self._overlay, "show_text",
                    Qt.QueuedConnection,
                    Q_ARG(str, f"🎤 识别结果\n\n{result.text}"),
                    Q_ARG(str, "未配置 API Key，无法查询英雄数据。\n请在 config.yaml 中设置 anthropic_api_key"),
                )
                return

            # ── PR-04: 检测阵容分析请求 ──
            composition_context = self._try_composition_analysis(result.text)

            if composition_context:
                # 阵容分析模式：预计算评分 + Claude 自然语言解释
                response = self._api.query_with_context(result.text, composition_context)
            else:
                # 普通查询模式
                response = self._api.query(result.text)

            if self._cancel_flag:
                self._finish_processing()
                return

            # ── 阶段 3: 渲染结果 ──
            self._finish_processing()
            QMetaObject.invokeMethod(
                self._overlay, "show_result",
                Qt.QueuedConnection,
                Q_ARG(str, response),
            )

        except Exception as e:
            print(f"[ERROR] 处理失败: {e}")
            self._finish_processing()
            error_msg = str(e)
            QMetaObject.invokeMethod(
                self._overlay, "show_error",
                Qt.QueuedConnection,
                Q_ARG(str, error_msg[:200]),
            )

    def _finish_processing(self) -> None:
        """重置处理状态。"""
        with self._process_lock:
            self._processing = False

    def _try_composition_analysis(self, text: str) -> str | None:
        """检测文本是否为阵容分析请求，如是则返回预计算上下文。

        Returns:
            格式化的评分上下文文本，或 None（非阵容请求）。
        """
        if self._scorer is None:
            return None

        # 解析文本中所有英雄
        all_names = self._scorer.resolve_names(text.split())
        # 也尝试整段匹配（中文无空格）
        if len(all_names) < 3:
            # 简单分词：逐字符滑动匹配
            all_names = self._scorer.resolve_names(
                [text[i:j] for i in range(len(text))
                 for j in range(i+1, min(i+6, len(text)+1))]
            )
            all_names = list(dict.fromkeys(all_names))  # 去重保序

        if len(all_names) < 3:
            return None

        # 检测阵容关键词
        comp_keywords = ["阵容", "整容", "换人", "推荐", "分析", "怎么打", "帮我看看",
                         "我方", "敌方", "对面", "我们", "他们",
                         "换谁", "怎么换", "打不过", "被压"]
        has_comp_kw = any(kw in text for kw in comp_keywords)

        if not has_comp_kw and len(all_names) < 5:
            return None  # 3-4 个英雄无阵容词 → 可能是闲聊提到英雄名

        # 尝试区分我方/敌方
        my_team, enemy_team = self._split_teams(text, all_names)

        result = self._scorer.analyze(my_team, enemy_team)
        context = self._scorer.format_for_prompt(result)

        print(f"[INFO] 阵容分析: my={my_team} enemy={enemy_team} score={result.overall_score:.0f}")
        return context

    def _split_teams(self, text: str, hero_ids: list[str]) -> tuple[list[str], list[str]]:
        """根据关键词区分我方和敌方阵容。"""
        # 我方关键词
        my_kw = ["我们", "我方", "己方", "自家"]
        # 敌方关键词
        enemy_kw = ["对面", "敌方", "对方", "他们", "打"]

        my_idx = -1
        enemy_idx = -1
        for kw in my_kw:
            idx = text.find(kw)
            if idx >= 0:
                my_idx = idx
                break
        for kw in enemy_kw:
            idx = text.find(kw)
            if idx >= 0:
                enemy_idx = idx
                break

        if my_idx >= 0 and enemy_idx >= 0:
            if my_idx < enemy_idx:
                # "我们"在前面 → "我们"后面的属于我方
                my_team = [h for h in hero_ids if text.find(h) > my_idx and (enemy_idx < 0 or text.find(h) < enemy_idx)]
                enemy_team = [h for h in hero_ids if text.find(h) > enemy_idx]
            else:
                enemy_team = [h for h in hero_ids if text.find(h) > enemy_idx and text.find(h) < my_idx]
                my_team = [h for h in hero_ids if text.find(h) > my_idx]
        elif my_idx >= 0:
            my_team = [h for h in hero_ids if text.find(h) > my_idx]
            enemy_team = [h for h in hero_ids if text.find(h) < my_idx]
        elif enemy_idx >= 0:
            enemy_team = [h for h in hero_ids if text.find(h) > enemy_idx]
            my_team = [h for h in hero_ids if text.find(h) < enemy_idx]
        else:
            # 无法区分 → 前一半是我方，后一半是敌方
            mid = len(hero_ids) // 2
            my_team = hero_ids[:mid]
            enemy_team = hero_ids[mid:]

        return my_team, enemy_team

    def _show_test_overlay(self) -> None:
        """手动触发测试浮窗（用于调试）。"""
        self._overlay.show_text(
            "🧪 测试浮窗\n\n"
            "PR-03 端到端链路就绪。\n"
            "按住热键说话 → 松开后自动 STT + AI 查询。",
            f"模型: {self._config.api_model} | STT: {self._config.stt_model_size}",
        )

    # ── 生命周期 ─────────────────────────────────────

    def run(self) -> None:
        """进入 Qt 事件循环（阻塞）。"""
        self.initialize()
        print(f"[INFO] {APP_NAME} 已启动")
        print(f"[INFO] PTT 热键: 按住 [{self._config.hotkey}] 说话")
        print(f"[INFO] STT 模型: {self._config.stt_model_size}  |  "
              f"API 模型: {self._config.api_model}")
        print(f"[INFO] 右键托盘图标可退出")
        sys.exit(QApplication.instance().exec_())

    def shutdown(self) -> None:
        """正常关闭应用。"""
        print("[INFO] 正在关闭...")
        with self._process_lock:
            self._cancel_flag = True
        self._hotkey.stop()
        self._overlay.hide()
        if self._tray:
            self._tray.hide()
        QApplication.instance().quit()


# ── 入口函数 ───────────────────────────────────────────


def main():
    """应用入口（可通过 python -m app.main 调用）。"""
    project_root = Path(__file__).resolve().parent.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    ow_app = OWCounterPickApp()
    ow_app.run()


if __name__ == "__main__":
    main()
