#!/usr/bin/env python3
"""
WeChat Daily Report Generator.

Fetches today's messages from a specified WeChat group via wx-cli,
summarizes with Claude API, and renders a self-contained HTML report.
"""

import html
import json
import logging
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).parent.resolve()
REPORTS_DIR = SCRIPT_DIR / "reports"
CONFIG_PATH = SCRIPT_DIR / "config.json"

# wx-cli executable expected location
WX_CLI_NAME = "wx-cli.exe"

# Common field-name variants when messages arrive from wx-cli
FIELD_VARIANTS: dict[str, list[str]] = {
    "time": ["time", "timestamp", "datetime", "create_time", "msg_time"],
    "speaker": ["speaker", "sender", "from", "from_user", "user", "name"],
    "content": ["content", "text", "message", "msg", "body"],
}

log = logging.getLogger("wechat_daily_report")

# ---------------------------------------------------------------------------
# 1. Check WeChat process
# ---------------------------------------------------------------------------


def check_wechat_running() -> bool:
    """Return True when Weixin (WeChat PC) is running."""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return "Weixin.exe" in result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return False


# ---------------------------------------------------------------------------
# 2. Load configuration
# ---------------------------------------------------------------------------


def load_config() -> dict[str, Any]:
    """Load config.json and overlay ANTHROPIC_API_KEY from .env or environment."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            cfg: dict[str, Any] = json.load(fh)
    except FileNotFoundError:
        log.error("Config file not found: %s", CONFIG_PATH)
        log.error("Create one from .env.example and config.json")
        sys.exit(1)
    except json.JSONDecodeError as exc:
        log.error("Invalid JSON in config.json: %s", exc)
        sys.exit(1)

    # Load .env file if it exists (simple key=value parser, no dependency needed)
    env_path = SCRIPT_DIR / ".env"
    if env_path.exists():
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip("\"'")
                os.environ.setdefault(key, value)

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    cfg["api_key"] = api_key

    # Locale overrides
    cfg.setdefault("timezone", "Asia/Shanghai")

    return cfg


# ---------------------------------------------------------------------------
# 3. Logging
# ---------------------------------------------------------------------------


def setup_logging(config: dict[str, Any]) -> None:
    """Configure logging to both file and stdout."""
    log_file = SCRIPT_DIR / config.get("log_file", "wechat_daily_report.log")
    log_level = getattr(logging, config.get("log_level", "INFO").upper(), logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    # Handle Unicode in Windows console (emoji etc.)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    log.setLevel(log_level)
    log.addHandler(file_handler)
    log.addHandler(stdout_handler)


# ---------------------------------------------------------------------------
# 4. wx-cli path helper
# ---------------------------------------------------------------------------


def get_wx_cli_path(config: dict[str, Any]) -> Path:
    """Return the absolute path to wx-cli executable."""
    return SCRIPT_DIR / config.get("wx_cli_path", WX_CLI_NAME)


# ---------------------------------------------------------------------------
# 5. Fetch messages from wx-cli
# ---------------------------------------------------------------------------


def _normalize_message(raw: dict[str, Any]) -> dict[str, str]:
    """Map common field-name variants to our canonical keys."""
    msg: dict[str, str] = {}
    for canonical, variants in FIELD_VARIANTS.items():
        for v in variants:
            val = raw.get(v)
            if val is not None:
                if canonical == "time":
                    # Accept numeric timestamps too
                    if isinstance(val, (int, float)):
                        try:
                            val = datetime.fromtimestamp(val).isoformat()
                        except Exception:
                            val = str(val)
                msg[canonical] = str(val)
                break
    # Provide fallbacks for missing fields
    msg.setdefault("time", "")
    msg.setdefault("speaker", "未知")
    msg.setdefault("content", "")
    return msg


def _parse_json_output(stdout: str) -> list[dict[str, Any]]:
    """Try to parse JSON from wx-cli stdout, handling nested or array formats."""
    text = stdout.strip()
    if not text:
        return []

    # Attempt direct JSON parse first
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # Try to extract first JSON block if surrounded by other output
        m = re.search(r"(\[.*?\]|\{.*\})", text, re.DOTALL)
        if not m:
            log.warning("No JSON found in wx-cli output")
            return []
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            log.warning("Could not parse JSON block from wx-cli output")
            return []

    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        # Some tools nest under a "messages" or "data" key
        for key in ("messages", "data", "result", "records"):
            if key in data:
                nested = data[key]
                if isinstance(nested, list):
                    return nested
                break
    return []


def _try_list_sessions(wx_cli: Path, config: dict[str, Any]) -> None:
    """List available sessions to help the user diagnose a missing group."""
    log.info("wx-cli found — listing available sessions …")
    try:
        result = subprocess.run(
            [str(wx_cli), "sessions"],
            capture_output=True,
            text=False,
            timeout=60,
            env=os.environ,
        )
        out = result.stdout.decode("utf-8", errors="replace")[:2000] if result.stdout else ""
        err = result.stderr.decode("utf-8", errors="replace")[:1000] if result.stderr else ""
        log.info("wx-cli sessions output:\n%s", out)
        if err:
            log.warning("wx-cli sessions stderr:\n%s", err)
    except Exception as exc:
        log.warning("Could not list wx-cli sessions: %s", exc)


def fetch_messages(config: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Fetch today's group messages via wx-cli.

    Returns a list of normalized dicts with keys: time, speaker, content.
    Returns [] on any error so the pipeline can gracefully degrade.
    """
    wx_cli = get_wx_cli_path(config)
    group_name = config.get("group_name", "")
    today_str = date.today().isoformat()

    # Graceful: wx-cli not found
    if not wx_cli.is_file() or wx_cli.stat().st_size == 0:
        log.warning("wx-cli not found at %s – skipping message fetch", wx_cli)
        return []

    # Graceful: group name not configured
    if not group_name or group_name == "请修改为群名":
        log.warning("group_name not configured – skipping message fetch")
        return []

    log.info("Fetching messages from group '%s' for %s …", group_name, today_str)

    # Warm up: 启动 wx-daemon（sessions 命令会自动启动并等待 daemon 就绪）
    log.info("Warming up wx-daemon via sessions command …")
    try:
        subprocess.run(
            [str(wx_cli), "sessions"],
            capture_output=True, text=False, timeout=120,
        )
        log.info("wx-daemon warm-up complete")
    except subprocess.TimeoutExpired:
        log.warning("wx-daemon warm-up timed out (120s), proceeding anyway")
    except Exception as exc:
        log.warning("wx-daemon warm-up failed: %s", exc)

    try:
        result = subprocess.run(
            [
                str(wx_cli),
                "history",
                group_name,
                "--since",
                today_str,
                "--limit",
                "9999",
                "--json",
            ],
            capture_output=True,
            text=False,
            timeout=120,
            env=os.environ,
        )
    except FileNotFoundError:
        log.warning("wx-cli not found on PATH – skipping message fetch")
        return []
    except subprocess.TimeoutExpired:
        log.warning("wx-cli timed out after 120s – skipping message fetch")
        return []

    # Decode with error handling for emoji/non-GBK chars
    stdout = result.stdout.decode("utf-8", errors="replace") if result.stdout else ""
    stderr = (result.stderr.decode("utf-8", errors="replace") if result.stderr else "").lower()
    if "not found" in stderr and group_name.lower() in stderr:
        log.warning("Group '%s' not found – listing sessions for diagnostics", group_name)
        _try_list_sessions(wx_cli, config)
        return []

    if "init" in stderr or "login" in stderr or "not logged" in stderr:
        log.warning("wx-cli reports login/init required:\n%s", stderr[:500])
        return []

    if result.returncode != 0:
        log.warning("wx-cli exited code %d:\nstderr: %s", result.returncode, stderr[:500])

    raw_messages = _parse_json_output(stdout)
    log.info("Parsed %d raw message(s) from wx-cli output", len(raw_messages))

    messages = [_normalize_message(m) for m in raw_messages]
    # Filter out empty / noise messages
    messages = [m for m in messages if m.get("content", "").strip()]
    log.info("Normalized to %d message(s) with content", len(messages))
    return messages


# ---------------------------------------------------------------------------
# 6. Build summary prompt
# ---------------------------------------------------------------------------


def build_summary_prompt(
    messages: list[dict[str, Any]],
    group_name: str,
    today: str,
) -> str:
    """Build the user prompt for the LLM summarization call."""
    payload = json.dumps(messages, ensure_ascii=False, indent=2)
    # Truncate to avoid blowing token limits
    MAX_MSG_CHARS = 150_000
    if len(payload) > MAX_MSG_CHARS:
        log.warning("Truncating message dump from %d to %d chars", len(payload), MAX_MSG_CHARS)
        payload = payload[:MAX_MSG_CHARS] + "\n  ... (truncated)"

    return f"""你是一个微信群日报分析师。请分析以下「{group_name}」在 {today} 的聊天记录。

📋 输出要求：纯 JSON 格式，不要 markdown 代码块，不要任何额外文字。

🔍 内容价值筛选规则（严格遵守）：
1. ❌ **过滤掉**以下类型（不要列入 topics）：
   - 系统通知（"邀请xxx加入了群聊"、"拍一拍"等）
   - 纯安装/注册求助且无人解答的
   - 重复的封号/报错抱怨（无实质信息）
   - 纯社交互动（"+1"、"收到"、表情包等）
   - 纯打气鸡汤无信息量内容

2. ✅ **高优先级内容**（必须识别并单独列出来）：
   - **"树林"的每条发言** → 列入 forest_highlights
   - **实操案例**（谁做了什么、怎么做的、结果如何）→ 列入 practical_cases
   - **工具/服务推荐**（有具体名称、价格、优劣）→ 列入 tool_recommendations
   - **商业机会/赚钱思路** → 列入 business_opportunities

3. ✅ 话题去重：相似话题合并，不要拆成多个
4. ✅ topics 最终最多 7 个，只保留真有信息量的

输出 JSON 结构如下：
{{
  "total_messages": 整数,
  "active_members": 整数,
  "time_span": "HH:MM~HH:MM",
  "hot_words": ["词1", "词2", "词3", "词4", "词5"],

  "forest_highlights": [
    {{"time": "HH:MM", "content": "发言摘要"}}
  ],

  "practical_cases": [
    {{
      "title": "案例名称",
      "background": "背景/起因（为什么做这个）",
      "process": "经过（怎么想到、怎么推进的）",
      "operation": "具体操作（步骤描述）",
      "tools": ["工具1", "工具2"],
      "result": "成果/效果",
      "initiator": "发起人",
      "inspiration": "给你的启发"
    }}
  ],

  "tool_recommendations": [
    {{
      "name": "工具/服务名称",
      "purpose": "用途",
      "price": "价格信息",
      "recommender": "推荐人",
      "notes": "注意事项"
    }}
  ],

  "business_opportunities": [
    {{
      "opportunity": "机会描述",
      "scenario": "适用场景",
      "how": "如何操作"
    }}
  ],

  "topics": [
    {{
      "title": "话题标题",
      "heat_index": 1-100,
      "member_count": 参与人数,
      "members": ["成员1", "成员2"],
      "key_points": ["要点1", "要点2"],
      "timeline": [
        {{"time": "HH:MM", "speaker": "某人", "content": "原始消息摘录"}}
      ]
    }}
  ],

  "summary": "今天最重要的 3 件事（一句话概括，每条 20 字以内）"
}}

额外要求：
- hot_words 每个词最多 4 个汉字或英文词
- topics 按 heat_index 降序排列，最多 7 个
- 每个 topic 的 timeline 选取 3-8 条代表性原始消息
- forest_highlights 覆盖树林今天所有有价值的发言
- summary 用一句话说清楚"今天不看会错过什么"

聊天记录如下：
```json
{payload}
```"""


# ---------------------------------------------------------------------------
# 7. Summarization (orchestrator)
# ---------------------------------------------------------------------------


def _placeholder_summary(reason: str = "今日无消息") -> dict[str, Any]:
    """Return a minimal summary structure as placeholder."""
    return {
        "total_messages": 0,
        "active_members": 0,
        "time_span": "",
        "hot_words": [],
        "topics": [],
        "key_points": [reason],
    }


def summarize_messages(
    messages: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Summarize messages via Claude API, batching if needed."""
    api_key = config.get("api_key", "")
    if not api_key or api_key == "sk-ant-xxxxxxxxxxxx":
        log.warning("ANTHROPIC_API_KEY not configured – returning empty summary")
        return _placeholder_summary("API Key 未配置")

    if not messages:
        log.info("No messages to summarize")
        return _placeholder_summary()

    today = date.today().isoformat()
    group_name = config.get("group_name", "微信群")

    log.info("Summarizing %d messages …", len(messages))

    max_per_batch = config.get("max_messages_per_batch", 200)
    if len(messages) > max_per_batch:
        return _summarize_in_batches(messages, config, api_key, today, group_name)

    return _call_claude(messages, config, api_key, today, group_name)


# ---------------------------------------------------------------------------
# 8. Single Claude API call
# ---------------------------------------------------------------------------


def _call_claude(
    messages: list[dict[str, Any]],
    config: dict[str, Any],
    api_key: str,
    today: str,
    group_name: str,
) -> dict[str, Any]:
    """Call LLM API (OpenAI-compatible, e.g. DeepSeek) with the given messages."""
    prompt = build_summary_prompt(messages, group_name, today)
    model = config.get("model", "deepseek-chat")
    api_base = config.get("api_base", "https://api.deepseek.com")

    system_prompt = (
        "You are a WeChat group daily report analyst. "
        "Output valid JSON only, with no markdown code fences or extra commentary."
    )

    log.info("Calling LLM API (model=%s, endpoint=%s) …", model, api_base)
    try:
        resp = requests.post(
            f"{api_base.rstrip('/')}/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": config.get("max_tokens", 4096),
            },
            timeout=120,
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except requests.exceptions.Timeout:
        log.error("LLM API request timed out after 120s")
        return _placeholder_summary("API 请求超时")
    except requests.exceptions.HTTPError as exc:
        log.error("LLM API HTTP error: %s", exc)
        return _placeholder_summary(f"API HTTP 错误: {exc.response.status_code}")
    except (requests.exceptions.RequestException, KeyError, json.JSONDecodeError) as exc:
        log.error("LLM API request failed: %s", exc)
        return _placeholder_summary("API 调用失败")

    log.debug("Raw LLM response (%d bytes)", len(content))
    return _parse_claude_response(content)


def _parse_claude_response(raw: str) -> dict[str, Any]:
    """Strip markdown fences and parse JSON from Claude's response."""
    text = raw.strip()

    # Remove markdown code fences
    if text.startswith("```"):
        # ```json\n...``` or just ```\n...```
        lines = text.splitlines()
        # Drop first line if it starts with ```
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        # Drop last line if it starts with ```
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        summary = json.loads(text)
    except json.JSONDecodeError:
        log.warning("Failed to parse Claude JSON response – using fallback")
        return _placeholder_summary("摘要解析失败")

    # Ensure expected keys exist
    defaults: dict[str, Any] = {
        "total_messages": 0,
        "active_members": 0,
        "time_span": "",
        "hot_words": [],
        "topics": [],
        "forest_highlights": [],
        "practical_cases": [],
        "tool_recommendations": [],
        "business_opportunities": [],
        "summary": "",
        "key_points": [],
    }
    for key, default in defaults.items():
        summary.setdefault(key, default)

    return summary



# ---------------------------------------------------------------------------
# 9. Batch summarization
# ---------------------------------------------------------------------------


def _summarize_in_batches(
    messages: list[dict[str, Any]],
    config: dict[str, Any],
    api_key: str,
    today: str,
    group_name: str,
) -> dict[str, Any]:
    """Split messages into batches, summarise each, then merge results."""
    max_per_batch = config.get("max_messages_per_batch", 200)
    batches = [
        messages[i : i + max_per_batch]
        for i in range(0, len(messages), max_per_batch)
    ]
    log.info("Processing %d messages in %d batch(es)", len(messages), len(batches))

    partials: list[dict[str, Any]] = []
    for idx, batch in enumerate(batches, 1):
        log.info("Batch %d/%d (%d messages)", idx, len(batches), len(batch))
        partial = _call_claude(batch, config, api_key, today, group_name)
        partials.append(partial)

    return _merge_summaries(partials, len(messages))


def _merge_summaries(partials: list[dict[str, Any]], total_count: int) -> dict[str, Any]:
    """Merge partial batch summaries into one."""
    if not partials:
        return _placeholder_summary()

    # Total message count: use the known total
    merged: dict[str, Any] = {
        "total_messages": total_count,
        "active_members": 0,
        "time_span": "",
        "hot_words": [],
        "topics": [],
        "forest_highlights": [],
        "practical_cases": [],
        "tool_recommendations": [],
        "business_opportunities": [],
        "summary": "",
        "key_points": [],
    }

    # max active_members
    merged["active_members"] = max(
        (p.get("active_members", 0) or 0) for p in partials
    )

    # Union of key_points
    seen_points: set[str] = set()
    for p in partials:
        for kp in p.get("key_points", []):
            if kp not in seen_points:
                merged["key_points"].append(kp)
                seen_points.add(kp)

    # Union hot_words (count frequency, take top 5)
    word_freq: dict[str, int] = {}
    for p in partials:
        for w in p.get("hot_words", []):
            word_freq[w] = word_freq.get(w, 0) + 1
    merged["hot_words"] = [
        w for w, _ in sorted(word_freq.items(), key=lambda x: -x[1])[:5]
    ]

    # Merge forest_highlights (dedup by content)
    seen_fh: set[str] = set()
    for p in partials:
        for fh in p.get("forest_highlights", []):
            c = (fh.get("content") or "").strip()
            if c and c not in seen_fh:
                merged["forest_highlights"].append(fh)
                seen_fh.add(c)

    # Merge practical_cases (dedup by title)
    seen_cases: set[str] = set()
    for p in partials:
        for case in p.get("practical_cases", []):
            t = (case.get("title") or "").strip()
            if t and t not in seen_cases:
                merged["practical_cases"].append(case)
                seen_cases.add(t)

    # Merge tool_recommendations (dedup by name)
    seen_tools: set[str] = set()
    for p in partials:
        for tool in p.get("tool_recommendations", []):
            n = (tool.get("name") or "").strip()
            if n and n not in seen_tools:
                merged["tool_recommendations"].append(tool)
                seen_tools.add(n)

    # Merge business_opportunities (dedup by description)
    seen_opps: set[str] = set()
    for p in partials:
        for opp in p.get("business_opportunities", []):
            o = (opp.get("opportunity") or "").strip()
            if o and o not in seen_opps:
                merged["business_opportunities"].append(opp)
                seen_opps.add(o)

    # Pick the longest/most useful summary
    summaries = [p.get("summary", "") for p in partials if p.get("summary")]
    if summaries:
        merged["summary"] = max(summaries, key=len)

    # Deduplicate topics by title
    seen_titles: set[str] = set()
    all_topics = []
    for p in partials:
        for topic in p.get("topics", []):
            title = topic.get("title", "").strip()
            if title and title not in seen_titles:
                all_topics.append(topic)
                seen_titles.add(title)

    # Re-sort topics by heat_index descending, cap at 7
    all_topics.sort(key=lambda t: -(t.get("heat_index", 0) or 0))
    merged["topics"] = all_topics[:7]

    # Determine time_span from earliest/latest across partials
    all_ts: list[str] = []
    for p in partials:
        ts = (p.get("time_span") or "").strip()
        if ts and "~" in ts:
            parts = ts.split("~")
            if len(parts) == 2:
                all_ts.append(parts[0].strip())
                all_ts.append(parts[1].strip())
    if all_ts:
        all_ts_sorted = sorted(all_ts)
        merged["time_span"] = f"{all_ts_sorted[0]}~{all_ts_sorted[-1]}"

    return merged


# ---------------------------------------------------------------------------
# 10. HTML rendering
# ---------------------------------------------------------------------------

_HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{group_name} · {date} 日报</title>
<style>
  *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans SC", sans-serif;
    background: #f5f7fa; color: #1f2937; line-height: 1.6; padding: 20px;
  }}
  .container {{ max-width: 800px; margin: 0 auto; }}
  h1 {{ font-size: 1.5rem; margin-bottom: 4px; }}
  .subtitle {{ color: #6b7280; font-size: 0.875rem; margin-bottom: 24px; }}
  .stats {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 24px; }}
  .stat-card {{
    flex: 1 1 160px; background: #fff; border-radius: 10px; padding: 16px;
    box-shadow: 0 1px 3px rgba(0,0,0,.08);
  }}
  .stat-card .label {{ font-size: 0.75rem; color: #6b7280; text-transform: uppercase; letter-spacing: .03em; }}
  .stat-card .value {{ font-size: 1.5rem; font-weight: 700; margin-top: 4px; }}
  .stat-card .value.tag-list {{ font-size: 0.875rem; font-weight: 400; }}
  .tag {{
    display: inline-block; background: #eff6ff; color: #2563eb; font-size: 0.75rem;
    padding: 2px 8px; border-radius: 999px; margin: 2px 2px 0 0;
  }}
  .heat-section {{ background: #fff; border-radius: 10px; padding: 16px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  .heat-section h2 {{ font-size: 1.05rem; margin-bottom: 12px; }}
  .heat-bar {{
    display: flex; align-items: center; margin-bottom: 8px; gap: 8px;
  }}
  .heat-bar .rank {{ width: 20px; font-size: 0.75rem; color: #6b7280; text-align: right; }}
  .heat-bar .title {{ width: 120px; font-size: 0.85rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .heat-bar .bar {{
    flex: 1; height: 22px; border-radius: 6px;
    background: linear-gradient(90deg, #dbeafe, #2563eb);
    min-width: 8px; display: flex; align-items: center; padding: 0 8px;
    color: #fff; font-size: 0.7rem; font-weight: 600;
    justify-content: flex-end; transition: width .3s;
  }}
  .topics-section {{ margin-bottom: 20px; }}
  details {{
    background: #fff; border-radius: 10px; margin-bottom: 12px;
    box-shadow: 0 1px 3px rgba(0,0,0,.08); overflow: hidden;
  }}
  details summary {{
    padding: 14px 16px; cursor: pointer; font-weight: 600;
    font-size: 0.95rem; position: relative;
    list-style: none;
  }}
  details summary::after {{
    content: "▾"; position: absolute; right: 16px; top: 14px; transition: transform .2s;
  }}
  details[open] summary::after {{ transform: rotate(180deg); }}
  details summary::-webkit-details-marker {{ display: none; }}
  .topic-body {{ padding: 0 16px 16px; }}
  .meta-row {{ display: flex; gap: 16px; font-size: 0.8rem; color: #6b7280; margin-bottom: 12px; }}
  .key-points {{
    background: #f0fdf4; border-left: 4px solid #22c55e; padding: 10px 14px;
    border-radius: 0 6px 6px 0; margin-bottom: 12px;
  }}
  .key-points li {{ margin-bottom: 4px; font-size: 0.85rem; }}
  .timeline {{ max-height: 300px; overflow-y: auto; font-size: 0.82rem; }}
  .tl-item {{ display: flex; gap: 8px; padding: 4px 0; border-bottom: 1px solid #f3f4f6; }}
  .tl-item:last-child {{ border-bottom: none; }}
  .tl-time {{ color: #9ca3af; white-space: nowrap; min-width: 48px; }}
  .tl-speaker {{ color: #2563eb; font-weight: 600; white-space: nowrap; min-width: 56px; }}
  .tl-content {{ color: #374151; }}
  .empty-state {{ text-align: center; padding: 48px 16px; color: #9ca3af; }}
  /* ── 森林发言 ── */
  .forest-section {{ background: #f0fdf4; border-radius: 10px; padding: 16px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-left: 4px solid #22c55e; }}
  .forest-section h2 {{ font-size: 1.05rem; margin-bottom: 10px; color: #15803d; }}
  .forest-item {{ display: flex; gap: 8px; padding: 3px 0; font-size: 0.85rem; border-bottom: 1px solid #dcfce7; }}
  .forest-item:last-child {{ border-bottom: none; }}
  .forest-time {{ color: #86efac; white-space: nowrap; min-width: 48px; font-size: 0.75rem; }}
  .forest-content {{ color: #166534; }}
  /* ── 实操案例 ── */
  .case-card {{ background: #fff; border-radius: 10px; padding: 16px; margin-bottom: 12px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-left: 4px solid #8b5cf6; }}
  .case-card h3 {{ font-size: 0.95rem; margin-bottom: 8px; color: #6d28d9; }}
  .case-grid {{ display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; font-size: 0.83rem; }}
  .case-label {{ color: #6b7280; white-space: nowrap; }}
  .case-value {{ color: #1f2937; }}
  .case-tag {{ display: inline-block; background: #f5f3ff; color: #7c3aed; font-size: 0.7rem; padding: 1px 8px; border-radius: 999px; margin: 1px; }}
  /* ── 工具推荐 ── */
  .tool-card {{ background: #fffbeb; border-radius: 10px; padding: 14px; margin-bottom: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-left: 4px solid #f59e0b; }}
  .tool-card h3 {{ font-size: 0.9rem; margin-bottom: 4px; color: #b45309; }}
  .tool-meta {{ font-size: 0.78rem; color: #6b7280; }}
  .tool-price {{ display: inline-block; background: #fef3c7; color: #92400e; font-size: 0.7rem; padding: 1px 8px; border-radius: 999px; margin-left: 4px; }}
  /* ── 商业机会 ── */
  .opp-card {{ background: #fef2f2; border-radius: 10px; padding: 14px; margin-bottom: 10px; box-shadow: 0 1px 3px rgba(0,0,0,.08); border-left: 4px solid #ef4444; }}
  .opp-card h3 {{ font-size: 0.9rem; margin-bottom: 4px; color: #b91c1c; }}
  .opp-meta {{ font-size: 0.8rem; color: #374151; }}
  /* ── 今日总结 ── */
  .summary-box {{ background: linear-gradient(135deg, #1e3a5f, #2563eb); border-radius: 10px; padding: 16px; margin-bottom: 20px; box-shadow: 0 2px 8px rgba(37,99,235,.2); }}
  .summary-box h2 {{ font-size: 1rem; margin-bottom: 8px; color: #93c5fd; }}
  .summary-box p {{ color: #fff; font-size: 0.9rem; line-height: 1.7; }}
  /* ── 区块标题 ── */
  .section-title {{ font-size: 1.05rem; margin-bottom: 12px; display: flex; align-items: center; gap: 6px; }}
  .section-title .icon {{ font-size: 1.2rem; }}
  @media (max-width: 600px) {{
    body {{ padding: 12px; }}
    .stat-card {{ flex: 1 1 100%; }}
    .heat-bar .title {{ width: 80px; }}
    .meta-row {{ flex-wrap: wrap; gap: 4px; }}
  }}
</style>
</head>
<body>
<div class="container">
  <h1>{group_name} · {date} 日报</h1>
  <p class="subtitle">生成时间: {generated_at}</p>
{content}
</div>
</body>
</html>"""


def render_html(summary: dict[str, Any], config: dict[str, Any], actual_count: int = 0) -> str:
    """Build a self-contained HTML report from the summary data."""
    group_name = config.get("group_name", "微信群")
    today_str = date.today().isoformat()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 优先使用实际消息数
    total = actual_count if actual_count > 0 else summary.get("total_messages", 0)
    if total == 0:
        content = '<div class="empty-state"><p>今日无消息</p></div>'
    else:
        content = "".join([
            _render_summary_box(summary),
            _render_stats(summary),
            _render_forest_highlights(summary),
            _render_practical_cases(summary),
            _render_tool_recommendations(summary),
            _render_business_opportunities(summary),
            _render_heat_ranking(summary),
            _render_topics(summary),
        ])

    return _HTML_TEMPLATE.format(
        group_name=group_name,
        date=today_str,
        generated_at=now_str,
        content=content,
    )


def _render_stats(summary: dict[str, Any]) -> str:
    """Render the stats cards section."""
    hot_words = summary.get("hot_words", [])
    tags_html = "".join(
        f'<span class="tag">{html.escape(str(w))}</span>' for w in hot_words
    ) if hot_words else '<span class="tag" style="background:#f3f4f6;color:#6b7280">—</span>'

    # Active members info
    active_count = summary.get("active_members", 0)
    active_label = f"{active_count}人" if active_count else "—"

    time_span = summary.get("time_span", "") or "—"

    total = summary.get("total_messages", 0)
    total_label = f"{total}条" if total else "0条"

    return f"""\
  <div class="stats">
    <div class="stat-card">
      <div class="label">消息总数</div>
      <div class="value">{total_label}</div>
    </div>
    <div class="stat-card">
      <div class="label">活跃成员</div>
      <div class="value">{active_label}</div>
    </div>
    <div class="stat-card">
      <div class="label">时间跨度</div>
      <div class="value">{time_span}</div>
    </div>
    <div class="stat-card">
      <div class="label">热词</div>
      <div class="value tag-list">{tags_html}</div>
    </div>
  </div>"""


def _render_summary_box(summary: dict[str, Any]) -> str:
    """Render the TL;DR summary box at the top."""
    text = summary.get("summary", "").strip()
    if not text:
        return ""
    return f"""\
  <div class="summary-box">
    <h2>📋 今日速览</h2>
    <p>{html.escape(text)}</p>
  </div>"""


def _render_forest_highlights(summary: dict[str, Any]) -> str:
    """Render 树林's highlighted messages."""
    items = summary.get("forest_highlights", [])
    if not items:
        return ""
    rows = "".join(
        f"""\
    <div class="forest-item">
      <span class="forest-time">{html.escape(str(it.get("time", "")))}</span>
      <span class="forest-content">{html.escape(str(it.get("content", "")))}</span>
    </div>"""
        for it in items
    )
    return f"""\
  <div class="forest-section">
    <h2>🌳 树林今日发言</h2>
{rows}
  </div>"""


def _render_practical_cases(summary: dict[str, Any]) -> str:
    """Render practical case study cards."""
    cases = summary.get("practical_cases", [])
    if not cases:
        return ""
    cards = []
    for case in cases:
        title = html.escape(str(case.get("title", "")))
        bg = html.escape(str(case.get("background", "")))
        proc = html.escape(str(case.get("process", "")))
        op = html.escape(str(case.get("operation", "")))
        tools = case.get("tools", [])
        result = html.escape(str(case.get("result", "")))
        initiator = html.escape(str(case.get("initiator", "")))
        inspiration = html.escape(str(case.get("inspiration", "")))
        tools_html = "".join(f'<span class="case-tag">{html.escape(str(t))}</span>' for t in tools) if tools else ""
        cards.append(f"""\
  <div class="case-card">
    <h3>📌 {title}</h3>
    <div class="case-grid">
      <span class="case-label">发起人</span><span class="case-value">{initiator}</span>
      <span class="case-label">背景</span><span class="case-value">{bg}</span>
      <span class="case-label">经过</span><span class="case-value">{proc}</span>
      <span class="case-label">操作</span><span class="case-value">{op}</span>
      <span class="case-label">工具</span><span class="case-value">{tools_html}</span>
      <span class="case-label">成果</span><span class="case-value">{result}</span>
      <span class="case-label">启发</span><span class="case-value">{inspiration}</span>
    </div>
  </div>""")
    return f"""\
  <div style="margin-bottom:20px">
    <div class="section-title"><span class="icon">💡</span> 实操案例</div>
{chr(10).join(cards)}
  </div>"""


def _render_tool_recommendations(summary: dict[str, Any]) -> str:
    """Render tool recommendation cards."""
    tools = summary.get("tool_recommendations", [])
    if not tools:
        return ""
    cards = "".join(f"""\
  <div class="tool-card">
    <h3>🛠 {html.escape(str(t.get("name", "")))} {('<span class="tool-price">' + html.escape(str(t.get("price", ""))) + '</span>') if t.get("price") else ''}</h3>
    <div class="tool-meta">
      {html.escape(str(t.get("purpose", "")))}<br>
      推荐人：{html.escape(str(t.get("recommender", "")))}
      {('<br>注意：' + html.escape(str(t.get("notes", "")))) if t.get("notes") else ''}
    </div>
  </div>""" for t in tools)
    return f"""\
  <div style="margin-bottom:20px">
    <div class="section-title"><span class="icon">🔧</span> 工具推荐</div>
{cards}
  </div>"""


def _render_business_opportunities(summary: dict[str, Any]) -> str:
    """Render business opportunity cards."""
    opps = summary.get("business_opportunities", [])
    if not opps:
        return ""
    cards = "".join(f"""\
  <div class="opp-card">
    <h3>💰 {html.escape(str(o.get("opportunity", "")))}</h3>
    <div class="opp-meta">
      适用场景：{html.escape(str(o.get("scenario", "")))}
      {('<br>操作方式：' + html.escape(str(o.get("how", "")))) if o.get("how") else ''}
    </div>
  </div>""" for o in opps)
    return f"""\
  <div style="margin-bottom:20px">
    <div class="section-title"><span class="icon">💵</span> 商业机会</div>
{cards}
  </div>"""


def _render_heat_ranking(summary: dict[str, Any]) -> str:
    """Render the topic heat ranking section with gradient bars."""
    topics = summary.get("topics", [])
    if not topics:
        return ""

    rows = []
    for idx, topic in enumerate(topics[:10], 1):
        title = topic.get("title", f"主题{idx}")
        title_esc = html.escape(str(title))
        heat = min(max(topic.get("heat_index", 50), 1), 100)
        count = topic.get("member_count", 0)
        members = topic.get("members", [])
        member_label = f" {count}人" if count else ""
        if members:
            member_label += f" ({','.join(html.escape(str(m)) for m in members[:3])}{'…' if len(members) > 3 else ''})"
        rows.append(f"""\
    <div class="heat-bar">
      <div class="rank">{idx}</div>
      <div class="title" title="{title_esc}">{title_esc}</div>
      <div class="bar" style="width:{heat}%">{heat}{member_label}</div>
    </div>""")

    return f"""\
  <div class="heat-section">
    <h2>话题热度排名</h2>
{chr(10).join(rows)}
  </div>"""


def _render_topics(summary: dict[str, Any]) -> str:
    """Render collapsible topic detail sections."""
    topics = summary.get("topics", [])
    if not topics:
        return ""

    parts = []
    for topic in topics:
        title = topic.get("title", "未命名主题")
        title_esc = html.escape(str(title))
        heat = topic.get("heat_index", 0)
        member_count = topic.get("member_count", 0)
        members = topic.get("members", [])
        key_points = topic.get("key_points", [])
        timeline = topic.get("timeline", [])

        # Member meta
        member_list = "、".join(html.escape(str(m)) for m in members) if members else "—"
        meta_html = f"""\
      <div class="meta-row">
        <span>热度: {heat}</span>
        <span>参与: {member_count}人</span>
        <span>成员: {member_list}</span>
      </div>"""

        # Key points
        if key_points:
            items = "".join(f"<li>{html.escape(str(kp))}</li>" for kp in key_points)
            kp_html = f"""\
      <div class="key-points">
        <ul>{items}</ul>
      </div>"""
        else:
            kp_html = ""

        # Timeline
        if timeline:
            tl_items = ""
            for tl in timeline:
                tl_time = html.escape(str(tl.get("time", "")))
                tl_speaker = html.escape(str(tl.get("speaker", "")))
                tl_content = html.escape(str(tl.get("content", "")))
                tl_items += f"""\
        <div class="tl-item">
          <span class="tl-time">{tl_time}</span>
          <span class="tl-speaker">{tl_speaker}</span>
          <span class="tl-content">{tl_content}</span>
        </div>"""
            tl_html = f"""\
      <div class="timeline">
        <strong style="font-size:0.8rem;color:#6b7280">时间线</strong>
{tl_items}
      </div>"""
        else:
            tl_html = ""

        parts.append(f"""\
  <details>
    <summary>{title_esc}</summary>
    <div class="topic-body">
{meta_html}{kp_html}{tl_html}
    </div>
  </details>""")

    return f"""\
  <div class="topics-section">
{chr(10).join(parts)}
  </div>"""


# ---------------------------------------------------------------------------
# 11. Save report
# ---------------------------------------------------------------------------


def save_report(html: str, config: dict[str, Any]) -> Path:
    """Write the HTML report to the reports directory."""
    report_dir = SCRIPT_DIR / config.get("report_dir", "reports")
    report_dir.mkdir(parents=True, exist_ok=True)

    today_str = date.today().isoformat()
    group_name = config.get("group_name", "")
    # 清理群名中的特殊字符用于文件名
    safe_name = re.sub(r'[\\/:*?"<>|]', '', group_name)[:30]
    filename = f"{today_str}_{safe_name}.html" if safe_name else f"{today_str}.html"
    report_path = report_dir / filename
    report_path.write_text(html, encoding="utf-8")
    log.info("日报已保存: %s", report_path)

    # 备份到桌面
    if config.get("desktop_backup", False):
        copy_to_desktop(report_path)

    return report_path


# ---------------------------------------------------------------------------
# 12. Main entry point
# ---------------------------------------------------------------------------


def get_groups(config: dict[str, Any]) -> list[str]:
    """Get list of group names from config (supports both single string and array)."""
    raw = config.get("group_name") or config.get("groups", [])
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return raw
    return []


def copy_to_desktop(report_path: Path) -> None:
    """Copy report to desktop backup folder if enabled."""
    desktop = Path(os.environ.get("USERPROFILE", "")) / "Desktop" / "微信日报"
    if not desktop.parent.exists():
        return
    desktop.mkdir(parents=True, exist_ok=True)
    import shutil
    try:
        shutil.copy2(report_path, desktop / report_path.name)
        log.info("已备份到桌面: %s", desktop / report_path.name)
    except Exception as exc:
        log.warning("桌面备份失败: %s", exc)


def main() -> int:
    """Orchestrate the daily report pipeline."""
    config = load_config()
    setup_logging(config)

    log.info("=" * 50)
    log.info("WeChat Daily Report — starting")

    groups = get_groups(config)
    if not groups or groups[0] == "请修改为群名":
        log.warning("未配置群名，请在 config.json 中设置 group_name")
        return 1

    # Step 1: check WeChat
    if not check_wechat_running():
        log.warning("WeChat is NOT running — the report will still be attempted")

    desktop_backup = config.get("desktop_backup", False)

    for group_name in groups:
        log.info("--- 处理群: %s ---", group_name)
        orig_group = config["group_name"] if "group_name" in config else ""
        config["group_name"] = group_name

        # Step 2: fetch messages
        messages = fetch_messages(config)
        actual_count = len(messages)
        log.info("Fetched %d message(s) total", actual_count)

        # Step 3: summarize
        summary = summarize_messages(messages, config)
        if actual_count > 0:
            summary["total_messages"] = actual_count

        # Step 4: render & save
        html = render_html(summary, config)
        report_path = save_report(html, config)

        log.info("群 [%s] 日报完成 — %s", group_name, report_path)

    log.info("=" * 50)
    log.info("所有日报生成完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
