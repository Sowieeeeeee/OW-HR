# PR-03：STT 集成 + Claude API 对接（端到端贯通）

> **父级方案**：[OW-Counter-Pick 架构方案_浮窗语音版](./OW-Counter-Pick_架构方案_浮窗语音版.md)
> **PR 编号**：PR-03
> **目标平台**：Windows 10/11 桌面应用
> **目标**：串联语音→文本→API→浮窗的完整链路，实现 MVP 可用版本
> **依赖**：PR-01（英雄数据 + Skill Prompt）、PR-02（浮窗壳 + 热键 + 录音）
> **交付状态**：按住热键说话 → 松开 2-3 秒 → 浮窗显示英雄档案

---

## 1. PR 目标

在 PR-02 的浮窗+录音框架之上，插入 STT 和 Claude API，实现端到端可用：

| 能力 | 说明 |
|------|------|
| 语音转文字（STT） | faster-whisper Small 模型本地推理，中文识别 |
| 意图路由 | 复用 Skill 的 GetHeroInfo / Fallback 逻辑 |
| Claude API 查询 | System prompt = Skill 指令 + 英雄数据，流式响应 |
| 浮窗渲染结果 | 解析 API 返回的 Markdown，渲染为英雄档案卡片 |
| 误触发保护 | STT 置信度 < 70% 或长度 < 2 字 → 丢弃不显示 |
| 处理中提示 | 浮窗显示 ⏳ 转圈动画，告知用户正在处理 |

**明确不出现在 PR-03**：
- ❌ AnalyzeComposition 阵容分析（PR-04）
- ❌ AskForSwapAdvice 多轮对话（PR-05）
- ❌ CompareHeroes 英雄对比（PR-06）
- ❌ TTS 音频播报（PR-08）

---

## 2. 交付物清单

### 2.1 新增模块

| 文件 | 说明 | 核心职责 |
|------|------|---------|
| `app/stt.py` | 语音转文字 | faster-whisper Small 模型封装，WAV → 文本 + 置信度 |
| `app/api_client.py` | Claude API 客户端 | Anthropic SDK 调用，System Prompt 组装，流式响应 |

### 2.2 修改模块

| 文件 | 变更说明 |
|------|---------|
| `app/main.py` | PTT 松开 → STT → API → 浮窗 完整链路编排 |
| `app/overlay.py` | 新增 `show_processing()` / `show_result()` 状态展示 |
| `app/config.py` | 新增 `stt_model_size`、`stt_confidence_threshold` 等字段 |
| `config.example.yaml` | 新增 STT 配置段 |
| `requirements.txt` | 新增 `faster-whisper`、`anthropic` |

### 2.3 文档

| 文件 | 说明 |
|------|------|
| `docs/PR-03_STT与API集成.md` | 本 PR 规格文档 |

---

## 3. 端到端数据流（PR-03 完整链路）

```
用户按住数字2键
        │
        ▼
┌──────────────────┐
│ 1. 开始录音       │  ← audio_capture.start_recording()
│    (16kHz mono)  │      浮窗显示 🎤 录音中...
└────────┬─────────┘
         │ 用户松开
         ▼
┌──────────────────┐
│ 2. 停止录音       │  ← audio_capture.stop_recording()
│    保存 .wav     │      浮窗显示 ⏳ 处理中...
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ 3. STT 转写       │  ← stt.Transcriber.transcribe(wav_path)
│    (~0.8s)       │     faster-whisper Small 模型
│                   │
│  误触发检测:       │
│  • 置信度 < 70% → 丢弃
│  • 字符数 < 2  → 丢弃
│  • 丢弃 → 浮窗不显示
└────────┬─────────┘
         │ transcript: "安娜克制什么"
         ▼
┌──────────────────┐
│ 4. 组装 Prompt    │  ← system: skill/ow-counter-pick.md
│                   │     + heroes.json 内联数据
│                   │  ← user: STT 结果
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ 5. Claude API    │  ← anthropic.Anthropic().messages.create()
│    (流式)         │     stream=True, ~1-2s
└────────┬─────────┘
         │ markdown 文本
         ▼
┌──────────────────┐
│ 6. 渲染浮窗       │  ← overlay.show_result(markdown)
│    淡入显示       │     自动 6s 后淡出
└──────────────────┘
```

**端到端延迟**：松开热键后 ~2-3 秒出现结果（STT 0.8s + API 1-2s + 渲染）。

---

## 4. 模块设计

### 4.1 `app/stt.py` — 语音转文字

**技术选型**：`faster-whisper`（CTranslate2 加速版 Whisper）

比 openai-whisper 快 4×、内存少 2×，Python 集成好。

```python
from faster_whisper import WhisperModel

class Transcriber:
    MODEL_SIZES = ["tiny", "base", "small", "medium", "large-v3"]

    def __init__(self, model_size: str = "small", device: str = "auto",
                 compute_type: str = "auto"):
        # 首次运行自动下载模型（Small ~1.4GB）到 ~/.cache/faster_whisper

    def transcribe(self, wav_path: str) -> TranscriberResult:
        # 推理 → 返回文本 + 平均置信度 + 语言
        # segments: generator → 拼接所有 segment.text
```

**推理参数**：
- `beam_size=5`（默认，精度/速度平衡）
- `language=None`（自动检测，对中文友好）
- `vad_filter=False`（PR-02 不启用 VAD；PR-08 可加）

**误触发保护**（在 main.py 编排层判断）：

| 条件 | 动作 |
|------|------|
| `avg_confidence < 0.7` | 丢弃，浮窗不显示 |
| `len(text.strip()) < 2` | 丢弃（咳嗽、键盘声） |
| 以上均通过 | 传入 API 查询 |

**降级策略**：若 faster-whisper 模型下载失败或 GPU 不可用：
1. 自动切换 `device="cpu"` + `compute_type="int8"`
2. 若仍失败 → 托盘提示"STT 模型初始化失败"

### 4.2 `app/api_client.py` — Claude API 客户端

**技术选型**：`anthropic` SDK（官方 Python SDK）

```python
import anthropic

class APIClient:
    def __init__(self, api_key: str, model: str = "claude-sonnet-4-6"):
        # 初始化 Anthropic client
        # 加载 system prompt（skill/ow-counter-pick.md + heroes.json 数据）

    def query(self, user_text: str) -> str:
        # 发送消息，流式接收
        # 返回完整 Markdown 响应文本

    def _build_system_prompt(self) -> str:
        # 读取 skill/ow-counter-pick.md
        # 拼接 heroes.json 数据（内联到 system prompt，因为 API 无文件系统）
        # 追加指令：数据已内联，直接基于内联数据回答，不要提示去读文件
```

**System Prompt 组装策略**：

PR-01 的 Skill 文件假设 Claude 可通过 `Read` 工具读取 JSON 文件。但桌面应用的 API 调用中 Claude 没有文件系统访问。

**解决方案**：在 system prompt 末尾追加 heroes.json 数据作为内联上下文：

```
<heroes_data>
{json.dumps(heroes_data, ensure_ascii=False, indent=2)}
</heroes_data>

注意：以上英雄数据已直接提供给你，请基于此数据回答，不要再尝试读取文件。
```

**API 参数**：

| 参数 | 值 | 说明 |
|------|-----|------|
| `model` | `claude-sonnet-4-6` | 默认模型，可配置 |
| `max_tokens` | 1024 | 英雄查询响应在 500 tokens 以内 |
| `temperature` | 0.3 | 偏确定性，减少幻觉 |
| `stream` | True | 流式，降低感知延迟 |

**错误处理**：

| 错误 | 处理 |
|------|------|
| API key 未设置 | 浮窗显示"请设置 API Key" + 托盘提示 |
| 网络超时（15s） | 浮窗显示"请求超时，请重试" |
| Rate limit (429) | 浮窗显示"请求过快，稍候重试" |
| 其他 API 错误 | 浮窗显示错误信息 + 托盘提示 |

### 4.3 `app/overlay.py` 增强

新增两个方法：

```python
def show_processing(self) -> None:
    """显示处理中动画 ⏳"""
    self._icon_label.setText("⏳")
    self._text_label.setText("正在思考...")
    self._sub_text.setText("")
    self._fade_in()

def show_result(self, markdown_text: str) -> None:
    """渲染 API 返回的 Markdown 结果。
    
    PR-03 基础渲染: 保留 emoji + 换行, 设置样式。
    PR-08 增强: 完整 Markdown → HTML 渲染。
    """
    self._icon_label.setText("")
    self._text_label.setText(markdown_text)
    self._sub_text.setText("")
    self._adjust_height()
    self._fade_in()
    self._hide_timer.start(self._auto_hide_seconds * 1000)
```

### 4.4 `app/main.py` 编排增强

`_on_ptt_release()` 完整链路：

```python
def _on_ptt_release(self):
    # 1. 停止录音
    wav_path = self._audio.stop_recording()

    # 2. 显示处理中
    self._overlay.show_processing()

    # 3. 后台线程执行 STT + API
    threading.Thread(target=self._process_query, args=(wav_path,), daemon=True).start()

def _process_query(self, wav_path: str):
    # 3a. STT
    result = self._stt.transcribe(wav_path)
    if not result.is_valid():  # 置信度/长度过滤
        self._overlay.fade_out()
        return

    # 3b. API
    try:
        response = self._api.query(result.text)
    except Exception as e:
        # 错误显示（通过 invokeMethod 切回主线程）
        ...

    # 3c. 渲染结果（通过 invokeMethod 切回主线程）
    QMetaObject.invokeMethod(self._overlay, "show_result", ...)
```

**线程安全**：
- STT + API → 后台线程
- overlay 方法调用 → `QMetaObject.invokeMethod` 切回主线程
- PTT 热键回调 → 已在 HotkeyManager 中通过独立线程触发

### 4.5 `app/config.py` 新增字段

```python
# STT
stt_model_size: str = "small"           # tiny/base/small/medium/large-v3
stt_device: str = "auto"                # auto/cpu/cuda
stt_compute_type: str = "auto"          # auto/int8/float16
stt_confidence_threshold: float = 0.7   # 低于此值丢弃
stt_min_text_length: int = 2            # 低于此字符数丢弃

# API
api_model: str = "claude-sonnet-4-6"    # Claude 模型 ID
api_max_tokens: int = 1024
api_temperature: float = 0.3
api_timeout: int = 15                   # 请求超时秒数
```

---

## 5. 验收标准

### 5.1 功能验收（8 条）

| # | 测试步骤 | 预期行为 | 验证点 |
|---|---------|---------|--------|
| 1 | 启动应用，按住热键说"安娜克制什么" | 松开后 2-3 秒浮窗显示安娜英雄档案 | 端到端贯通 |
| 2 | 说"猩猩被谁克" | 同义词匹配→温斯顿档案 | 同义词+STT |
| 3 | 说单个字"啊" | 浮窗不显示（误触发丢弃） | 长度过滤 |
| 4 | 环境噪音录音（不说话） | STT 置信度低 → 浮窗不显示 | 置信度过滤 |
| 5 | 说"你好" | Fallback 引导信息 | Fallback 路由 |
| 6 | 未设置 API key → PTT 查询 | 浮窗提示"请设置 API Key" | 错误处理 |
| 7 | 按住热键 → 半途松开 → 再按 | 第二次 PTT 打断前一次处理，开始新查询 | 状态重置 |
| 8 | 快速连续 PTT 3 次 | 每次独立处理，不崩溃 | 并发安全 |

### 5.2 非功能验收

- [ ] STT 模型首次下载后无需重复下载
- [ ] 端到端延迟 < 4 秒（P90）
- [ ] STT 中文识别准确率 > 85%（清晰语音）
- [ ] 内存占用 < 500MB（含 STT 模型）
- [ ] 网络断开时 API 调用报错不崩溃

---

## 6. 关键技术细节

### 6.1 为什么用 faster-whisper 而非 openai-whisper

| 对比 | openai-whisper | faster-whisper |
|------|---------------|----------------|
| 引擎 | PyTorch | CTranslate2 |
| 速度 (Small) | ~1.5s/段 | ~0.3s/段 |
| 内存 | ~3.5GB | ~1.8GB |
| 首次下载 | ~1.4GB | ~1.4GB |
| GPU 支持 | CUDA | CUDA / CPU int8 |

faster-whisper 在 CPU-only 环境下也更友好（int8 量化）。

### 6.2 System Prompt 体积控制

heroes.json ~50KB（52 位英雄完整数据），内联后 system prompt 约 55KB (~14K tokens)。加上 user message ~10 tokens，每次查询约 14K input tokens。

- Haiku: $0.01/query
- Sonnet: $0.04/query
- 重度使用（50 次/天）: $0.50-$2.00/天

如果后续成本过高，可在 PR-08 做 prompt 压缩（仅传相关英雄数据）。

### 6.3 处理中状态的可打断性

用户在"处理中"期间再次 PTT → 应取消当前处理并开始新请求。实现：
- `_process_query` 记录当前处理线程
- 新的 `_on_ptt_press` 设置取消标志
- 后台线程在关键步骤后检查取消标志

---

## 7. 与后续 PR 的接口

| 接口 | 说明 | 下游 PR |
|------|------|---------|
| `stt.transcribe()` 返回格式 | 文本 + 置信度 + 语言 | PR-05（多轮对话需上下文） |
| `api_client.query()` 参数 | 未来支持 `intent` 参数 | PR-04（阵容分析需不同 system prompt 变体） |
| `overlay.show_result()` | 当前纯文本；未来富文本 | PR-08（Markdown → HTML 渲染） |

---

## 8. 风险

| 风险 | 级别 | 应对 |
|------|------|------|
| faster-whisper 模型下载失败 | 🟡 中 | 预置模型下载脚本；降级 OpenAI Whisper API |
| API key 泄露 | 🔴 高 | config.yaml 加入 .gitignore；PR-08 加密存储 |
| System prompt 过长导致成本高 | 🟢 低 | 当前 14K tokens 可接受；PR-08 做动态裁剪 |
| 后台线程 Qt 崩溃 | 🟡 中 | QMetaObject.invokeMethod 保证 UI 操作在主线程 |
