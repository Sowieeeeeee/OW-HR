"""Claude API 客户端：组装 System Prompt + 调用 Anthropic SDK。

将 PR-01 Skill 指令 + heroes.json 数据内联为 system prompt，
通过 Anthropic API 发送用户语音转写文本，获取英雄档案/推荐响应。

用法:
    client = APIClient(api_key="sk-ant-...")
    response = client.query("安娜克制什么")
    print(response)  # Markdown 格式的英雄档案
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── 常量 ────────────────────────────────────────────────

DEFAULT_MODEL = "claude-sonnet-4-6"
DEFAULT_MAX_TOKENS = 1024
DEFAULT_TEMPERATURE = 0.3
DEFAULT_TIMEOUT = 15.0

# 项目根（skill 文件路径计算用）
_PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Skill 主文件路径
_SKILL_MD_PATH = _PROJECT_ROOT / "skill" / "ow-counter-pick.md"

# heroes.json 路径（克制数据）
_HEROES_DATA_PATH = _PROJECT_ROOT / "skill" / "ow_data" / "heroes.json"


class APIClient:
    """Anthropic Claude API 客户端。

    属性:
        model: Claude 模型 ID。
        max_tokens: 最大输出 token 数。
        temperature: 采样温度。
        timeout: 请求超时（秒）。
    """

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = DEFAULT_TEMPERATURE,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        if not api_key:
            raise ValueError("API key 不能为空")

        self.api_key: str = api_key
        self.model: str = model
        self.max_tokens: int = max_tokens
        self.temperature: float = temperature
        self.timeout: float = timeout

        # 缓存的 system prompt
        self._system_prompt: Optional[str] = None
        self._client = None  # 懒加载

    # ── 公共 API ─────────────────────────────────────

    def query(self, user_text: str) -> str:
        """发送查询并返回完整响应文本。

        Args:
            user_text: STT 转写文本，如 "安娜克制什么"。

        Returns:
            Markdown 格式的英雄信息/推荐响应。

        Raises:
            ValueError: user_text 为空。
            RuntimeError: API 调用失败。
        """
        if not user_text or not user_text.strip():
            raise ValueError("查询文本不能为空")

        system_prompt = self._build_system_prompt()
        client = self._get_client()

        logger.info("API 查询: model=%s text=%r", self.model, user_text[:60])

        try:
            # 流式调用
            with client.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system_prompt,
                messages=[{"role": "user", "content": user_text}],
                timeout=self.timeout,
            ) as stream:
                response_text = stream.final_message.content[0].text

            logger.info(
                "API 响应: %d chars → %r",
                len(response_text),
                response_text[:80] + ("..." if len(response_text) > 80 else ""),
            )
            return response_text

        except Exception as e:
            logger.error("API 调用失败: %s", e, exc_info=True)
            raise RuntimeError(_format_api_error(e)) from e

    def query_async(self, user_text: str):
        """异步流式查询（返回 stream 对象，供 PR-08 实时逐字渲染）。

        Returns:
            anthropic.MessageStream 对象。
        """
        system_prompt = self._build_system_prompt()
        client = self._get_client()

        return client.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
            system=system_prompt,
            messages=[{"role": "user", "content": user_text}],
            timeout=self.timeout,
        )

    def query_with_context(self, user_text: str, context: str) -> str:
        """带上下文注入的查询（用于阵容分析等场景）。

        Args:
            user_text: STT 转写文本。
            context: 预计算的评分/分析上下文（如 composition_scorer 输出）。

        Returns:
            Markdown 格式响应。
        """
        if not user_text or not user_text.strip():
            raise ValueError("查询文本不能为空")

        system_prompt = self._build_system_prompt()
        client = self._get_client()

        # 将预计算上下文注入到 user message 中
        augmented_message = f"{context}\n\n用户输入: {user_text}\n\n请基于以上预分析数据和英雄数据，生成自然语言阵容分析报告。"

        logger.info("API 查询（带上下文）: text=%r context_len=%d", user_text[:60], len(context))

        try:
            with client.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system_prompt,
                messages=[{"role": "user", "content": augmented_message}],
                timeout=self.timeout,
            ) as stream:
                response_text = stream.final_message.content[0].text

            logger.info(
                "API 响应: %d chars → %r",
                len(response_text),
                response_text[:80] + ("..." if len(response_text) > 80 else ""),
            )
            return response_text

        except Exception as e:
            logger.error("API 调用失败: %s", e, exc_info=True)
            raise RuntimeError(_format_api_error(e)) from e

    def check_connection(self) -> bool:
        """验证 API key 是否有效（发送最小查询）。

        Returns:
            True 如果连接正常。
        """
        try:
            client = self._get_client()
            client.messages.create(
                model=self.model,
                max_tokens=10,
                system="You are a helpful assistant.",
                messages=[{"role": "user", "content": "ping"}],
                timeout=10.0,
            )
            return True
        except Exception:
            return False

    # ── 内部方法 ─────────────────────────────────────

    def _get_client(self):
        """懒加载 Anthropic client。"""
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic(api_key=self.api_key)
        return self._client

    def _build_system_prompt(self) -> str:
        """组装 system prompt: Skill 指令 + 内联英雄数据。"""
        if self._system_prompt is not None:
            return self._system_prompt

        # 1. 读取 Skill 指令
        skill_content = ""
        if _SKILL_MD_PATH.exists():
            skill_content = _SKILL_MD_PATH.read_text(encoding="utf-8")

        # 2. 读取英雄数据
        heroes_data = ""
        if _HEROES_DATA_PATH.exists():
            heroes_json = json.loads(_HEROES_DATA_PATH.read_text(encoding="utf-8"))
            heroes_data = json.dumps(heroes_json, ensure_ascii=False, indent=2)

        # 3. 组装
        parts = [skill_content]

        # 替换 Skill 中的文件路径引用为内联数据指令
        # Skill 原文说"用 Read 工具读取文件" → API 环境需要改成"数据已内联"
        parts.append("""
## 重要：数据已内联

以上 Skill 指令中提到的 `heroes.json` 和 `synonyms.json` 数据已直接提供在下方。
请基于以下数据回答用户问题，**不要尝试读取任何文件**。

<heroes_data>
""")
        parts.append(heroes_data)
        parts.append("""
</heroes_data>

以上英雄数据包含 52 位英雄的完整克制关系。计数对象为 `counters` 中除 `description` 和 `systems` 以外的所有 key。
""")

        self._system_prompt = "\n".join(parts)
        logger.info(
            "System prompt 组装完成: %d 字符 (~%d tokens)",
            len(self._system_prompt),
            len(self._system_prompt) // 4,
        )
        return self._system_prompt

    def clear_cache(self) -> None:
        """清除缓存的 system prompt（数据更新后调用）。"""
        self._system_prompt = None


def _format_api_error(error: Exception) -> str:
    """将 Anthropic SDK 异常格式化为用户友好消息。"""
    error_str = str(error).lower()

    if "401" in error_str or "unauthorized" in error_str or "invalid x-api-key" in error_str:
        return "API Key 无效，请在 config.yaml 中设置正确的 anthropic_api_key"
    if "429" in error_str or "rate limit" in error_str:
        return "请求过于频繁，请稍候重试"
    if "timeout" in error_str or "timed out" in error_str:
        return "请求超时，请检查网络连接后重试"
    if "connection" in error_str or "network" in error_str:
        return "网络连接失败，请检查网络"
    if "overloaded" in error_str or "529" in error_str:
        return "服务器繁忙，请稍候重试"
    # 默认返回截断的原始错误
    msg = str(error)
    return f"API 错误: {msg[:120]}"
