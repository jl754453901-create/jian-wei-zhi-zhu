"""火山方舟统一客户端，默认调用 Doubao-Seed-Evolving。"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI


load_dotenv()


# 分层模型：意图识别用轻量模型，规划用中档，正文用写作最强的
ROLE_ENV = {
    "default": "ARK_MODEL",
    "intent": "ARK_MODEL_INTENT",
    "plan": "ARK_MODEL_PLAN",
    "report": "ARK_MODEL_REPORT",
    "check": "ARK_MODEL_CHECK",
}

# 思考强度按角色区分：意图识别与规划要快，报告撰写要深。
ROLE_EFFORT_ENV = {
    "default": "ARK_REASONING_EFFORT",
    "intent": "ARK_REASONING_EFFORT_INTENT",
    "plan": "ARK_REASONING_EFFORT_PLAN",
    "report": "ARK_REASONING_EFFORT_REPORT",
    "check": "ARK_REASONING_EFFORT_CHECK",
}


class ArkClient:
    def __init__(self, role: str = "default") -> None:
        api_key = os.getenv("ARK_API_KEY")
        if not api_key:
            raise RuntimeError("未配置 ARK_API_KEY")
        self.role = role
        self.model = (os.getenv(ROLE_ENV.get(role, "ARK_MODEL"), "")
                      or os.getenv("ARK_MODEL", "doubao-seed-evolving"))
        self.client = OpenAI(
            base_url=os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
            api_key=api_key,
            timeout=float(os.getenv("LLM_TIMEOUT", "1800")),
            max_retries=0,  # 重试由调用层统一管理并向用户展示进度。
        )
        self.max_output_tokens = int(os.getenv("LLM_MAX_TOKENS", "262144"))
        self.reasoning_effort = (os.getenv(ROLE_EFFORT_ENV.get(role, "ARK_REASONING_EFFORT"), "")
                                 or os.getenv("ARK_REASONING_EFFORT", "high"))

    def generate_text(self, system: str, user: str) -> str:
        response = self.client.responses.create(
            model=self.model,
            input=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_output_tokens=self.max_output_tokens,
            reasoning={"effort": self.reasoning_effort},
        )
        if getattr(response, "status", None) == "incomplete":
            reason = getattr(getattr(response, "incomplete_details", None), "reason", None)
            if reason == "max_output_tokens":
                raise RuntimeError(f"模型输出达到本次请求的 token 上限（{self.max_output_tokens}），未生成完整内容")
            raise RuntimeError(f"模型输出未完成（方舟返回原因：{reason or '未知'}）")
        text = getattr(response, "output_text", None)
        if text:
            return text.strip()
        # 某些 Responses SDK 版本不会填充 output_text，直接从输出项提取文本。
        fragments = []
        for item in getattr(response, "output", []) or []:
            for content in getattr(item, "content", []) or []:
                value = getattr(content, "text", None)
                if value:
                    fragments.append(value)
        if fragments:
            return "\n".join(fragments).strip()
        # 兼容部分 SDK 版本不暴露 output_text 的情况
        return str(response)

    def generate_text_stream(self, system: str, user: str, on_chunk=None) -> str:
        """流式生成：每产出一段文本就回调 on_chunk(text_so_far)。

        用于第7层把模型的实时写作进度回报给前端。回调失败不影响生成；
        流式本身失败时回退到非流式 generate_text，保证交付不中断。
        on_chunk 签名: (accumulated_text: str) -> None
        """
        try:
            stream = self.client.responses.create(
                model=self.model,
                input=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_output_tokens=self.max_output_tokens,
                reasoning={"effort": self.reasoning_effort},
                stream=True,
            )
            fragments: list[str] = []
            for event in stream:
                # 只收正文增量。思考摘要（reasoning_summary_text.delta）也算 delta，
                # 不过滤就会把模型的推理过程写进研报正文。
                if getattr(event, "type", "") != "response.output_text.delta":
                    continue
                delta = getattr(event, "delta", None)
                if not isinstance(delta, str) or not delta:
                    continue
                fragments.append(delta)
                if on_chunk:
                    try:
                        on_chunk("".join(fragments))
                    except Exception:
                        pass
            text = "".join(fragments).strip()
            if text:
                return text
        except Exception:
            # 流式不可用（版本/网络）时回退，绝不因进度回报中断交付。
            pass
        return self.generate_text(system, user)

    def generate_json(self, system: str, user: str) -> dict[str, Any]:
        text = self.generate_text(system, user)
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, flags=re.DOTALL)
            if not match:
                raise ValueError(f"模型未返回合法JSON: {text[:300]}")
            value = json.loads(match.group(0))
        if not isinstance(value, dict):
            raise ValueError("模型JSON结果不是对象")
        return value


def get_client(role: str = "default") -> ArkClient:
    return ArkClient(role)

