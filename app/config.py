"""配置模块：加载和管理用户配置。

配置优先级: config.yaml > config.example.yaml > 硬编码默认值
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Tuple

import yaml


# ── 默认值 ──────────────────────────────────────────────

DEFAULT_HOTKEY = "2"
DEFAULT_SAMPLE_RATE = 16000
DEFAULT_OVERLAY_OPACITY = 0.85
DEFAULT_AUTO_HIDE_SECONDS = 6

# STT 默认值
DEFAULT_STT_MODEL_SIZE = "small"
DEFAULT_STT_DEVICE = "auto"
DEFAULT_STT_COMPUTE_TYPE = "auto"
DEFAULT_STT_CONFIDENCE_THRESHOLD = 0.7
DEFAULT_STT_MIN_TEXT_LENGTH = 2

# API 默认值
DEFAULT_API_MODEL = "claude-sonnet-4-6"
DEFAULT_API_MAX_TOKENS = 1024
DEFAULT_API_TEMPERATURE = 0.3
DEFAULT_API_TIMEOUT = 15


@dataclass
class AppConfig:
    """应用全局配置。"""

    # ── 热键 ──
    hotkey: str = DEFAULT_HOTKEY

    # ── 音频 ──
    audio_device_id: Optional[int] = None  # None = 系统默认
    sample_rate: int = DEFAULT_SAMPLE_RATE

    # ── 浮窗 ──
    overlay_position_x: Optional[int] = None  # None = 自动（右上角）
    overlay_position_y: Optional[int] = None
    overlay_opacity: float = DEFAULT_OVERLAY_OPACITY
    auto_hide_seconds: int = DEFAULT_AUTO_HIDE_SECONDS

    # ── STT（语音转文字）──
    stt_model_size: str = DEFAULT_STT_MODEL_SIZE
    stt_device: str = DEFAULT_STT_DEVICE              # auto / cpu / cuda
    stt_compute_type: str = DEFAULT_STT_COMPUTE_TYPE   # auto / int8 / float16
    stt_confidence_threshold: float = DEFAULT_STT_CONFIDENCE_THRESHOLD
    stt_min_text_length: int = DEFAULT_STT_MIN_TEXT_LENGTH

    # ── API（Claude）──
    anthropic_api_key: str = ""
    api_model: str = DEFAULT_API_MODEL
    api_max_tokens: int = DEFAULT_API_MAX_TOKENS
    api_temperature: float = DEFAULT_API_TEMPERATURE
    api_timeout: int = DEFAULT_API_TIMEOUT

    @property
    def overlay_position(self) -> Tuple[Optional[int], Optional[int]]:
        return (self.overlay_position_x, self.overlay_position_y)

    @property
    def is_ready(self) -> bool:
        """检查是否具备端到端运行能力（API key 已设置）。"""
        return bool(self.anthropic_api_key)

    # ── 工厂方法 ──────────────────────────────────────

    @classmethod
    def from_yaml(cls, path: str | Path) -> "AppConfig":
        """从 YAML 文件加载配置，缺失字段使用默认值。"""
        cfg_path = Path(path)
        if not cfg_path.exists():
            return cls()

        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}

        field_names = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in field_names}
        return cls(**filtered)

    @classmethod
    def load(cls) -> "AppConfig":
        """按优先级加载: config.yaml > config.example.yaml > 默认值。"""
        user_cfg = Path("config.yaml")
        if user_cfg.exists():
            return cls.from_yaml(user_cfg)

        example_cfg = Path("config.example.yaml")
        if example_cfg.exists():
            return cls.from_yaml(example_cfg)

        return cls()

    def save(self, path: str | Path = "config.yaml") -> None:
        """保存当前配置为 YAML。"""
        data = {f.name: getattr(self, f.name) for f in self.__dataclass_fields__}
        with open(path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(data, fh, allow_unicode=True, default_flow_style=False, sort_keys=False)
