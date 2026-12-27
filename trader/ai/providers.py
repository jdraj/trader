"""Adapters for each AI service. A provider turns one request into text events and a finished Turn.

History is kept in the service's own format and only ever appended to, because both services attach
signed reasoning to replies and reject or ignore it if it is altered.
"""
import json
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..errors import TraderError

MAX_TOKENS = 32_000


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass
class Turn:
    message: dict
    calls: list[ToolCall] = field(default_factory=list)
    stop: str = "done"  # done, tools, length, refused
    tokens: dict = field(default_factory=dict)
    usage: list[dict] = field(default_factory=list)  # what each model that ran is billed for: model, input, cached, written, output


class AnthropicProvider:
    label = "Anthropic"
    default_model = "claude-opus-5-6"
    filter_model = "claude-haiku-5-5"
    # Models that can hand a declined request to another model within the same call.
    FALLBACK = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")

    def __init__(self, key: str):
        import anthropic
        self.sdk = anthropic
        self.client = anthropic.Anthropic(api_key=key, timeout=300)

    def _explain(self, e) -> TraderError:
        a = self.sdk
        if isinstance(e, a.AuthenticationError):
            return TraderError("Anthropic rejected the API key. Check it in Settings.")
        if isinstance(e, a.PermissionDeniedError):
            return TraderError("This Anthropic key isn't allowed to do that. Check its permissions in the Claude Console.")
        if isinstance(e, a.NotFoundError):
            return TraderError("Your Anthropic account can't use that model. Choose another in Settings.")
        if isinstance(e, a.RateLimitError):
            return TraderError("Anthropic's rate limit was reached. Wait a minute and try again.")
        if isinstance(e, a.APIStatusError):
            return TraderError(f"Anthropic returned an error ({e.status_code}): {e.message}")
        return TraderError("Couldn't reach Anthropic. Check your internet connection.")

    def models(self) -> list[dict]:
        try:
            return [{"id": m.id, "name": m.display_name} for m in self.client.models.list()]
        except self.sdk.APIError as e:
            raise self._explain(e) from e

    def check(self) -> None:
        """Proves the key works."""
        self.models()

    def user(self, text: str) -> dict:
        return {"role": "user", "content": [{"type": "text", "text": text}]}

    def without_reasoning(self, history: list[dict]) -> list[dict]:
        return [{**m, "content": [b for b in m["content"] if b["type"] not in ("thinking", "redacted_thinking")]
                 or [{"type": "text", "text": "(no reply)"}]} for m in history]

    def results(self, items) -> dict:
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "is_error": bad, "content": json.dumps(result, default=str)}
            for call, result, bad in items]}

    def _open(self, model: str, system: str, tools: list[dict], history: list[dict], max_tokens: int):
        extra = {}
        if model.startswith(self.FALLBACK) and model != "claude-sonnet-5":
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        return self.client.beta.messages.stream(model=model, max_tokens=max_tokens, system=system, messages=history,
                                                cache_control={"type": "ephemeral"}, tools=tools, **extra)

    def stream(self, model: str, system: str, tools: list[dict], history: list[dict], must_call: bool = False,
               max_tokens: int = MAX_TOKENS) -> Iterator[str | Turn]:
        # must_call is left to the instructions: newer Claude models refuse requests that force a tool
        named = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"]} for t in tools]
        try:
            with self._open(model, system, named, history, max_tokens) as stream:
                yield from stream.text_stream
                final = stream.get_final_message()
        except self.sdk.APIError as e:
            problem = self._explain(e)
            problem.unbilled = getattr(e, "status_code", 0) >= 400  # not when the connection broke halfway
            raise problem from e
        stop = {"tool_use": "tools", "max_tokens": "length", "model_context_window_exceeded": "length",
                "refusal": "refused"}.get(final.stop_reason, "done")
        content = [b.model_dump(mode="json", exclude_unset=True, by_alias=True) for b in final.content]
        for block in content:
            block.pop("parsed_output", None)  # added by the SDK, not accepted back
        ran = getattr(final.usage, "iterations", None) or [final.usage]  # more than one when another model took over a declined request
        yield Turn(
            usage=[{"model": getattr(x, "model", None) or model, "input": x.input_tokens, "cached": x.cache_read_input_tokens or 0,
                    "written": x.cache_creation_input_tokens or 0, "output": x.output_tokens} for x in ran],
            message={"role": "assistant", "content": content},
            calls=[ToolCall(b.id, b.name, dict(b.input)) for b in final.content if b.type == "tool_use"],
            stop=stop,
            tokens={"input": final.usage.input_tokens + (final.usage.cache_read_input_tokens or 0)
                    + (final.usage.cache_creation_input_tokens or 0), "output": final.usage.output_tokens})


class GeminiProvider:
    label = "Google Gemini"
    default_model = filter_model = None  # chosen from the models the key can use

    def __init__(self, key: str):
        from google import genai
        from google.genai import errors, types
        self.types, self.errors = types, errors
        self.client = genai.Client(api_key=key, vertexai=False, http_options=types.HttpOptions(timeout=300_000))

    def _explain(self, e) -> TraderError:
        code, message = getattr(e, "code", None), getattr(e, "message", None) or str(e)
        if code in (401, 403) or "API key" in message:
            return TraderError("Google rejected the API key. Check it in Settings.")
        if code == 404:
            return TraderError("Your Gemini key can't use that model. Choose another in Settings.")
        if code == 429:
            return TraderError("Gemini's rate limit or quota was reached. Wait a while, or check your quota in Google AI Studio.")
        return TraderError(f"Gemini returned an error ({code}): {message}")

    def _guard(self, fn):
        import httpx
        try:
            return fn()
        except self.errors.APIError as e:
            problem = self._explain(e)
            problem.unbilled = (getattr(e, "code", None) or 0) >= 400
            raise problem from e
        except httpx.HTTPError as e:
            raise TraderError("Couldn't reach Gemini. Check your internet connection.") from e

    def models(self) -> list[dict]:
        found = self._guard(lambda: list(self.client.models.list()))
        skip = ("embedding", "image", "tts", "audio", "live", "robotics", "computer-use")
        return [{"id": m.name.removeprefix("models/"), "name": m.display_name or m.name}
                for m in found if "generateContent" in (m.supported_actions or [])
                and "gemini" in m.name and not any(s in m.name for s in skip)]

    def check(self) -> None:
        self.models()

    def user(self, text: str) -> dict:
        return {"role": "user", "parts": [{"text": text}]}

    def without_reasoning(self, history: list[dict]) -> list[dict]:
        return history  # Gemini's signatures aren't tied to the instructions

    def results(self, items) -> dict:
        parts = []
        for call, result, bad in items:
            body = json.loads(json.dumps(result, default=str))
            response = {"name": call.name, "response": body if bad else {"result": body}}
            if call.id:
                response["id"] = call.id
            parts.append({"function_response": response})
        return {"role": "user", "parts": parts}

    def stream(self, model, system, tools, history, must_call=False, max_tokens=MAX_TOKENS):
        t = self.types
        force = {"tool_config": t.ToolConfig(function_calling_config=t.FunctionCallingConfig(mode="ANY"))} if must_call else {}
        config = t.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens,
            tools=[t.Tool(function_declarations=[
                t.FunctionDeclaration(name=x["name"], description=x["description"], parameters_json_schema=x["schema"])
                for x in tools])],
            **force, automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))
        contents = [t.Content.model_validate(m) for m in history]
        parts, finish, usage, blocked = [], None, None, False
        chunks = self._guard(lambda: iter(self.client.models.generate_content_stream(
            model=model, contents=contents, config=config)))
        while (chunk := self._guard(lambda: next(chunks, None))) is not None:
            usage = chunk.usage_metadata or usage
            if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
                blocked = True
            for candidate in (chunk.candidates or [])[:1]:
                finish = candidate.finish_reason or finish
                for part in (candidate.content.parts if candidate.content else None) or []:
                    parts.append(part)
                    if part.text and not part.thought:
                        yield part.text
        calls = [ToolCall(p.function_call.id or "", p.function_call.name, dict(p.function_call.args or {}))
                 for p in parts if p.function_call]
        reason = finish.name if finish else ""
        if blocked or reason in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"):
            stop = "refused"
        elif reason == "MAX_TOKENS":
            stop = "length"
        elif reason in ("MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL") or not parts:
            raise TraderError("Gemini's reply was incomplete. Try again.")
        else:
            stop = "tools" if calls else "done"
        read = (usage.prompt_token_count or 0) if usage else 0
        wrote = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
        yield Turn(
            usage=[{"model": model, "input": read, "cached": 0, "written": 0, "output": wrote}],
            message=t.Content(role="model", parts=parts).model_dump(mode="json", exclude_none=True),
            calls=calls, stop=stop,
            tokens={"input": read, "output": wrote})


class QwenProvider(AnthropicProvider):
    """Qwen Cloud's pay-as-you-go service in Singapore, which speaks Anthropic's protocol."""
    label = "Qwen"
    default_model = "qwen4-max"
    filter_model = "qwen3.8-flash"
    URL = "https://ap-southeast-1.maas.qwencloudapi.com/apps/anthropic"
    # Listed here, because no address that lists the models is documented for this protocol.
    MODELS = {"qwen4-max": "Qwen4 Max", "qwen3.8-max": "Qwen3.8 Max", "qwen3.8-flash": "Qwen3.8 Flash"}

    def __init__(self, key: str):
        import anthropic
        self.sdk = anthropic
        self.plan_key = key.startswith("sk-sp-")
        self.client = anthropic.Anthropic(api_key=key, base_url=self.URL, timeout=300)

    def _explain(self, e) -> TraderError:
        a, text = self.sdk, str(getattr(e, "message", ""))
        if "FreeTierOnly" in text or "free tier" in text.lower() or "free quota" in text.lower():
            return TraderError("The free tokens for this Qwen model are used up. Choose another Qwen model in Settings, or switch off \"Free quota only\" in "
                               "Qwen Cloud, after which you pay for what you use.")
        if isinstance(e, a.AuthenticationError):
            return TraderError("Qwen rejected the API key. It must be a pay-as-you-go key made in the Singapore region. Check it in Settings.")
        if isinstance(e, a.NotFoundError):
            return TraderError("Your Qwen key can't use that model. Choose another in Settings.")
        if isinstance(e, a.RateLimitError):
            return TraderError("Qwen's rate limit or quota was reached. Wait a minute and try again, or check your quota in Qwen Cloud.")
        if isinstance(e, a.APIStatusError):
            return TraderError(f"Qwen returned an error ({e.status_code}): {text}")
        return TraderError("Couldn't reach Qwen. Check your internet connection.")

    def models(self) -> list[dict]:
        return [{"id": i, "name": name} for i, name in self.MODELS.items()]

    def check(self) -> None:
        """Proves the key works with the smallest question there is, since the list of models doesn't need a key."""
        if self.plan_key:
            raise TraderError("This is a Token Plan key, which Qwen doesn't allow in apps like Trader. Use a pay-as-you-go key.")
        try:
            self.client.messages.create(model=self.filter_model, max_tokens=16, thinking={"type": "disabled"}, messages=[self.user("Say OK.")])
        except self.sdk.APIError as e:
            raise self._explain(e) from e

    def _open(self, model, system, tools, history, max_tokens):
        mark = {"cache_control": {"type": "ephemeral"}}
        *before, last = history  # copied where marked, because the history itself must stay as it is
        last = {**last, "content": [*last["content"][:-1], {**last["content"][-1], **mark}]}
        # Qwen's thinking isn't limited by max_tokens, so both get a share and the total stays within what was asked for.
        think = max_tokens // 3
        return self.client.messages.stream(
            model=model, max_tokens=max_tokens - think, thinking={"type": "enabled", "budget_tokens": think},
            system=[{"type": "text", "text": system, **mark}], tools=tools, messages=[*before, last])


PROVIDERS = {"anthropic": AnthropicProvider, "gemini": GeminiProvider, "qwen": QwenProvider}
