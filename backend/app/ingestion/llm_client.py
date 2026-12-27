"""同版摘要模型适配层：默认确定性的 stub；live 仅在显式配置后启用。

本项目默认 ``LLM_MODE=stub``，测试与自动化流程绝不访问真实模型服务。
live 适配器仅为 OpenAI 兼容协议的最小实现；缺少配置时立即拒绝。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

UTC = timezone.utc

DEFAULT_MODEL_NAME = "stub-summary-v1"
_WHITESPACE_RE = re.compile(r"\s+")
_CJK_SPEAKER_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z·]{2,12})(?:表示|称|指出|认为|说(?!法))"
)
_EN_SPEAKER_RE = re.compile(
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+(?:said|says|stated|argued|claimed|told)\b"
)
_DISPUTE_RE = re.compile(
    r"争议|反驳|不同意|各执一词|分歧|disputed|dispute|contested|disagreement",
    re.IGNORECASE,
)
_LIMITATION_RE = re.compile(r"局限|limitation|尚需|有待", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?])\s*|\n+")


class LLMError(RuntimeError):
    """模型调用失败（可重试）。"""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


class LLMConfigurationError(LLMError):
    """live 模式配置缺失或无效（不可重试，需负责人处理凭据/配置）。"""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


@dataclass(slots=True)
class SummaryRequest:
    source_name: str
    title: str
    body_text: str
    published_at: datetime
    occurred_at: datetime | None
    location_label: str
    content_type: str
    category_id: int | None
    change_note: str | None = None
    statement_kind: str | None = None
    prompt_template: str = ""
    prompt_version: str = "summary_v1"

    @property
    def source_text(self) -> str:
        return f"{self.title}\n{self.body_text}"


@dataclass(slots=True)
class SummaryDraft:
    headline_zh: str
    summary_zh: str
    disputed_claims_json: list[dict[str, Any]] | None
    input_tokens: int
    output_tokens: int
    model_name: str


def summary_char_count(text: str | None) -> int:
    """按非空白字符计数（摘要长度校验口径）。"""
    if not text:
        return 0
    return len(_WHITESPACE_RE.sub("", str(text)))


def extract_speakers(text: str | None) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    for pattern in (_CJK_SPEAKER_RE, _EN_SPEAKER_RE):
        for match in pattern.finditer(text):
            name = match.group(1).strip("，,。.;；:：、 ")
            if name and name not in found:
                found.append(name)
    return found


def has_dispute_markers(text: str | None) -> bool:
    return bool(text and _DISPUTE_RE.search(text))


def infer_competition_scope(text: str | None) -> str | None:
    if not text:
        return None
    if re.search(r"系列赛|总比分|\bseries\b", text, re.IGNORECASE):
        return "系列赛"
    if re.search(r"单场|本场|\bsingle\s+match\b", text, re.IGNORECASE):
        return "单场"
    return None


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(text or "") if part.strip()]


def _first_sentence(text: str) -> str:
    parts = _sentences(text)
    return parts[0] if parts else ""


def _sentence_for_speaker(text: str, speaker: str) -> str:
    for sentence in _sentences(text):
        if speaker in sentence:
            return sentence[:120]
    return speaker


def disputed_claims_from_text(text: str | None) -> list[dict[str, Any]] | None:
    if not has_dispute_markers(text):
        return None
    claims = [
        {"speaker": speaker, "claim": _sentence_for_speaker(text or "", speaker)}
        for speaker in extract_speakers(text)
    ]
    return claims or None


def _candidate_summary(
    request: SummaryRequest,
    *,
    title_override: str | None = None,
) -> tuple[str, list[dict[str, Any]] | None]:
    source = (request.source_name or "发布方").strip()
    local_date = request.published_at.astimezone(UTC)
    date_text = f"{local_date.month}月{local_date.day}日"
    location = (request.location_label or "").strip()
    title = (title_override if title_override is not None else request.title or "").strip()
    body = request.body_text or ""
    source_text = request.source_text

    suffix_parts: list[str] = []
    disputed_claims: list[dict[str, Any]] | None = None
    if request.content_type == "interview":
        speakers = extract_speakers(body)
        speaker = speakers[0] if speakers else "受访者"
        suffix_parts.append(f"{speaker}表示，其观点仅代表本人。")
    if request.content_type == "paper":
        limitation = next(
            (sentence for sentence in _sentences(body) if _LIMITATION_RE.search(sentence)),
            None,
        )
        if limitation:
            suffix_parts.append("研究保留了原文所述局限，结论尚需进一步验证。")
        else:
            suffix_parts.append("研究结论尚需进一步验证。")
    if request.category_id == 2:
        scope = infer_competition_scope(source_text) or "单场"
        suffix_parts.append(f"本场为{scope}结果。")
    if has_dispute_markers(source_text):
        disputed_claims = disputed_claims_from_text(source_text)
        if disputed_claims:
            names = "、".join(item["speaker"] for item in disputed_claims[:3])
            suffix_parts.append(f"{names}分别作出不同表述，说法仍存争议。")
        else:
            suffix_parts.append("各方说法仍存争议。")
    suffix = "".join(suffix_parts)

    lead = f"据{source}{date_text}报道，"
    if location:
        lead += f"{location}："
    fixed_body = lead + (f"{title}。" if title else "")
    fixed = fixed_body + suffix
    if summary_char_count(fixed) > 110:
        # 先压缩标题，保留发布方、日期、地点与必要限定语。
        max_title_chars = max(0, 110 - summary_char_count(lead + suffix) - 1)
        fixed = lead + (title[:max_title_chars] + "。" if max_title_chars else "") + suffix
    available = max(0, 120 - summary_char_count(fixed))
    snippet = _first_sentence(body)[:available] if available > 0 else ""
    summary = fixed + snippet
    if summary_char_count(summary) < 60:
        filler = "（本摘要为合成演练文本，仅用于自动化测试。）"
        room = max(0, 120 - summary_char_count(summary))
        summary += filler[:room]
    return summary, disputed_claims


class SummaryLLMClient:
    model_name: str = DEFAULT_MODEL_NAME

    async def generate_summary(self, request: SummaryRequest) -> SummaryDraft:
        raise NotImplementedError


class StubSummaryClient(SummaryLLMClient):
    """确定性 stub：不访问网络，按原文事实与模板拼装 60～120 字摘要。"""

    def __init__(self, *, fail_times: int = 0, model_name: str = DEFAULT_MODEL_NAME) -> None:
        self.fail_times = fail_times
        self.model_name = model_name
        self.calls = 0

    async def generate_summary(self, request: SummaryRequest) -> SummaryDraft:
        self.calls += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            raise LLMError("simulated_llm_unavailable")
        summary, disputed = _candidate_summary(request)
        headline = (request.title or "合成简报")[:120]
        input_tokens = max(
            1,
            len(request.title or "")
            + len(request.body_text or "")
            + len(request.source_name or "")
            + len(request.prompt_template or ""),
        )
        return SummaryDraft(
            headline_zh=headline,
            summary_zh=summary,
            disputed_claims_json=disputed,
            input_tokens=input_tokens,
            output_tokens=len(summary),
            model_name=self.model_name,
        )


class OpenAICompatibleSummaryClient(SummaryLLMClient):
    """OpenAI 兼容 /chat/completions 的最小适配器；live 模式才实例化。"""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        max_output_tokens: int,
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model
        self._api_key = api_key
        self.max_output_tokens = max_output_tokens
        self.timeout_s = timeout_s

    async def generate_summary(self, request: SummaryRequest) -> SummaryDraft:
        user_content = json.dumps(
            {
                "source": request.source_name,
                "title": request.title,
                "published_at": request.published_at.astimezone(UTC).isoformat(),
                "occurred_at": request.occurred_at.isoformat() if request.occurred_at else None,
                "location": request.location_label,
                "content_type": request.content_type,
                "category_id": request.category_id,
                "change_note": request.change_note,
                "body_text": request.body_text,
            },
            ensure_ascii=False,
        )
        payload = {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": request.prompt_template},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": self.max_output_tokens,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"llm_http_error:{type(exc).__name__}") from exc
        if response.status_code >= 400:
            retryable = response.status_code in {408, 409, 425, 429} or response.status_code >= 500
            raise LLMError(f"llm_http_status:{response.status_code}", retryable=retryable)
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            if content.strip().startswith("```"):
                content = content.strip().strip("`")
                if content.startswith("json"):
                    content = content[4:]
            parsed = json.loads(content)
            usage = data.get("usage") or {}
            return SummaryDraft(
                headline_zh=str(parsed["headline_zh"]).strip(),
                summary_zh=str(parsed["summary_zh"]).strip(),
                disputed_claims_json=parsed.get("disputed_claims") or None,
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                model_name=str(data.get("model") or self.model_name),
            )
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise LLMError(f"llm_invalid_response:{type(exc).__name__}") from exc


def build_llm_client(settings) -> SummaryLLMClient:
    """按配置构建客户端；默认 stub，绝不隐式访问真实模型。"""
    if getattr(settings, "llm_mode", "stub") == "stub":
        return StubSummaryClient()
    base_url = (getattr(settings, "llm_base_url", "") or "").strip()
    model = (getattr(settings, "llm_model", "") or "").strip()
    api_key = (getattr(settings, "llm_api_key", "") or "").strip()
    if not (base_url and model and api_key):
        raise LLMConfigurationError("live_llm_requires_base_url_model_and_api_key")
    return OpenAICompatibleSummaryClient(
        base_url=base_url,
        model=model,
        api_key=api_key,
        max_output_tokens=int(getattr(settings, "llm_max_output_tokens", 220)),
    )
