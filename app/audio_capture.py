"""录音模块：麦克风音频捕获，16kHz mono WAV 输出。

使用 sounddevice 库进行实时音频流捕获。
录音期间数据累积到内存 buffer，松开后一次性写入 WAV 文件。
"""

from __future__ import annotations

import os
import tempfile
import time
import wave
from pathlib import Path
from typing import Optional

import numpy as np
import sounddevice as sd


# ── 常量 ────────────────────────────────────────────────

SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = np.int16
DTYPE_NAME = "int16"

# 临时录音目录
_TEMP_DIR = Path(tempfile.gettempdir()) / "ow_counter_pick"


class AudioCapture:
    """麦克风音频捕获器。

    用法:
        cap = AudioCapture(device_id=None, sample_rate=16000)
        cap.start_recording()
        ...  # 用户说话中
        wav_path = cap.stop_recording()
    """

    def __init__(
        self,
        device_id: Optional[int] = None,
        sample_rate: int = SAMPLE_RATE,
    ):
        """
        Args:
            device_id: 音频输入设备索引；None = 系统默认。
            sample_rate: 采样率（Hz），默认 16000（Whisper 推荐）。
        """
        self._device_id: Optional[int] = device_id
        self._sample_rate: int = sample_rate
        self._stream: Optional[sd.InputStream] = None
        self._buffer: list[np.ndarray] = []
        self._recording: bool = False

        # 确保临时目录存在
        _TEMP_DIR.mkdir(parents=True, exist_ok=True)

    # ── 公共 API ─────────────────────────────────────

    def start_recording(self) -> None:
        """开始录音。"""
        if self._recording:
            return

        self._buffer.clear()
        self._recording = True

        self._stream = sd.InputStream(
            samplerate=self._sample_rate,
            channels=CHANNELS,
            dtype=DTYPE_NAME,
            device=self._device_id,
            callback=self._audio_callback,
        )
        self._stream.start()

    def stop_recording(self) -> str:
        """停止录音并保存为 WAV 文件。

        Returns:
            WAV 文件的绝对路径。
        """
        if not self._recording:
            raise RuntimeError("stop_recording() called but not recording")

        self._recording = False

        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

        return self._save_wav()

    @property
    def is_recording(self) -> bool:
        return self._recording

    # ── 内部方法 ─────────────────────────────────────

    def _audio_callback(self, indata: np.ndarray, frames: int,
                        time_info, status) -> None:
        """sounddevice InputStream 回调，累积音频帧。"""
        if self._recording:
            self._buffer.append(indata.copy())

    def _save_wav(self) -> str:
        """将 buffer 中的音频数据写入 WAV 文件。"""
        if not self._buffer:
            # 空录音，生成只有一帧静音的占位文件
            data = np.zeros((self._sample_rate // 10, CHANNELS), dtype=DTYPE)
        else:
            data = np.concatenate(self._buffer, axis=0)

        filename = self._generate_filename()
        filepath = _TEMP_DIR / filename

        with wave.open(str(filepath), "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)  # 16-bit = 2 bytes
            wf.setframerate(self._sample_rate)
            wf.writeframes(data.tobytes())

        return str(filepath.absolute())

    @staticmethod
    def _generate_filename() -> str:
        """生成唯一录音文件名。"""
        ts = time.strftime("%Y%m%d_%H%M%S")
        pid = os.getpid()
        return f"recording_{ts}_{pid}.wav"

    # ── 工具方法 ─────────────────────────────────────

    @staticmethod
    def list_devices() -> list[dict]:
        """列出所有音频输入设备。

        Returns:
            [{"id": int, "name": str, "channels": int, "sample_rate": float}, ...]
        """
        devices = []
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                devices.append({
                    "id": idx,
                    "name": dev["name"],
                    "channels": dev["max_input_channels"],
                    "sample_rate": dev.get("default_samplerate", SAMPLE_RATE),
                })
        return devices

    @staticmethod
    def cleanup_old_recordings(max_age_seconds: int = 86400) -> int:
        """清理超过指定时间的旧录音文件。

        Args:
            max_age_seconds: 最大保留时长（秒），默认 24 小时。

        Returns:
            删除的文件数。
        """
        if not _TEMP_DIR.exists():
            return 0

        now = time.time()
        deleted = 0
        for f in _TEMP_DIR.glob("recording_*.wav"):
            if now - f.stat().st_mtime > max_age_seconds:
                try:
                    f.unlink()
                    deleted += 1
                except OSError:
                    pass
        return deleted
