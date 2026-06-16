"""STT 模块：faster-whisper 语音转文字。

基于 CTranslate2 加速版 Whisper，比 openai-whisper 快 ~4x。
首次运行自动下载 Small 模型（~1.4GB）到本地缓存。

用法:
    transcriber = Transcriber(model_size="small")
    result = transcriber.transcribe("recording.wav")
    print(result.text, result.confidence)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── 常量 ────────────────────────────────────────────────

MODEL_SIZES = ("tiny", "base", "small", "medium", "large-v3")
DEFAULT_MODEL_SIZE = "small"


@dataclass
class TranscriberResult:
    """STT 转写结果。"""

    text: str
    language: str          # 检测到的语言代码，如 "zh", "en"
    confidence: float      # 平均置信度 0.0–1.0
    duration_seconds: float  # 音频时长（秒）

    def is_valid(self, min_confidence: float = 0.7, min_length: int = 2) -> bool:
        """检查结果是否满足误触发保护阈值。"""
        text_stripped = self.text.strip()
        if len(text_stripped) < min_length:
            return False
        if self.confidence < min_confidence:
            return False
        return True


class Transcriber:
    """faster-whisper 封装。

    属性:
        model_size: 模型大小（tiny/base/small/medium/large-v3）。
        device: 推理设备（auto/cpu/cuda）。
        compute_type: 计算精度（auto/int8/float16）。
    """

    def __init__(
        self,
        model_size: str = DEFAULT_MODEL_SIZE,
        device: str = "auto",
        compute_type: str = "auto",
    ):
        if model_size not in MODEL_SIZES:
            raise ValueError(
                f"不支持的模型大小: {model_size}，可选: {MODEL_SIZES}"
            )

        self.model_size: str = model_size
        self.device: str = device
        self.compute_type: str = compute_type
        self._model = None  # 懒加载

    # ── 公共 API ─────────────────────────────────────

    def transcribe(self, wav_path: str | Path) -> TranscriberResult:
        """转写 WAV 文件为文本。

        Args:
            wav_path: 16kHz mono WAV 文件路径。

        Returns:
            TranscriberResult（文本 + 置信度 + 语言 + 时长）。

        Raises:
            FileNotFoundError: WAV 文件不存在。
            RuntimeError: 模型加载或推理失败。
        """
        wav_path = Path(wav_path)
        if not wav_path.exists():
            raise FileNotFoundError(f"录音文件不存在: {wav_path}")

        # 懒加载模型
        model = self._get_model()

        # 推理
        segments, info = model.transcribe(
            str(wav_path),
            beam_size=5,
            language=None,          # 自动检测
            vad_filter=False,       # PR-08 可启用
        )

        # 拼接所有 segment
        texts = []
        confidences = []
        total_duration = 0.0

        for seg in segments:
            texts.append(seg.text)
            confidences.append(seg.avg_logprob)
            total_duration = max(total_duration, seg.end)

        full_text = "".join(texts).strip()

        # 平均置信度（logprob → 概率）
        avg_logprob = sum(confidences) / len(confidences) if confidences else -99.0
        confidence = _logprob_to_confidence(avg_logprob)

        lang = info.language if info else "unknown"
        lang_prob = info.language_probability if info else 0.0

        logger.info(
            "STT: lang=%s (%.2f) conf=%.2f text=%r",
            lang, lang_prob, confidence,
            full_text[:80] + ("..." if len(full_text) > 80 else ""),
        )

        return TranscriberResult(
            text=full_text,
            language=lang,
            confidence=confidence,
            duration_seconds=total_duration,
        )

    def ensure_model(self) -> bool:
        """预加载模型（可在启动时调用以验证可用性）。

        Returns:
            True 如果模型加载成功。
        """
        try:
            self._get_model()
            return True
        except Exception as e:
            logger.error("STT 模型加载失败: %s", e)
            return False

    # ── 内部方法 ─────────────────────────────────────

    def _get_model(self):
        """懒加载 faster-whisper 模型。"""
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info(
                "加载 STT 模型: size=%s device=%s compute=%s",
                self.model_size, self.device, self.compute_type,
            )

            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
            )

            logger.info("STT 模型加载完成")

        return self._model


def _logprob_to_confidence(avg_logprob: float) -> float:
    """将 average log probability 映射到 0–1 置信度。

    faster-whisper 的 avg_logprob 通常在 -2.0（差）到 0.0（好）之间。
    """
    import math
    # 用 exp 映射，带裁剪
    prob = math.exp(max(-5.0, avg_logprob))
    return round(min(1.0, max(0.0, prob)), 4)
