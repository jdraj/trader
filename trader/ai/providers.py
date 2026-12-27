"""Adapters for each AI service. A provider turns one request into text events and a finished Turn.

History is kept in the service's own format and only ever appended to, because both services attach
signed reasoning to replies and reject or ignore it if it is altered.
"""
import json
import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..errors import TraderError

log = logging.getLogger("trader.ai")
MAX_TOKENS = 32_000
# Takes the place of a tool's results that a service's content filter refused.
WITHHELD = json.dumps({"left_out": "The content filter of the AI service refused these results, so the app left them out. Don't look the same thing up again. "
                                   "Answer from what you do have, and tell the user what is missing."})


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
    stood_in: str | None = None  # the model that answered, when the chosen one was overloaded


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


# Gemini's model families from cheap to expensive, by what Google charged in December 2026.
GEMINI_FAMILIES = {"flash-lite": 0, "flash": 1, "hydrogen": 1, "helium": 1, "pro": 2, "neon": 3, "carbon": 4, "argon": 4}
_FAMILY = "|".join(GEMINI_FAMILIES)  # flash-lite comes before flash, so it's matched first


def gemini_rank(model: str) -> int | None:
    """How expensive a Gemini model's family is. None for a family this list doesn't know."""
    found = re.search(rf"-({_FAMILY})(?![a-z])", model)
    return GEMINI_FAMILIES[found[1]] if found else None


def stand_ins(model: str, ids: list[str]) -> list[str]:
    """Which of these Gemini models may answer when `model` is overloaded: never from a more expensive family, closest family first,
    newest first, and at most two of each. Names like gemini-flash-latest are left out, because they may be the overloaded model itself."""
    most, found = gemini_rank(model) or 0, {}
    for i in sorted(ids, key=len):  # the plain name before previews and dated copies of the same version
        if m := re.fullmatch(rf"gemini-(\d+(?:\.\d+)?)-({_FAMILY})(-preview)?(-\d+)*", i):
            found.setdefault((GEMINI_FAMILIES[m[2]], tuple(map(int, m[1].split("."))), m[2]), i)
    out = []
    for rank in range(most, -1, -1):
        same = sorted((k for k, i in found.items() if k[0] == rank and not re.match(rf"{re.escape(i)}(-|$)", model)), reverse=True)
        out += [found[k] for k in same[:2]]
    return out


class GeminiProvider:
    label = "Google Gemini"
    OVERLOADED = 503
    # Google's documented stand-in for the signature on a tool call that another model made.
    NO_SIGNATURE = "skip_thought_signature_validator"
    default_model = filter_model = None  # chosen from the models the key can use

    def __init__(self, key: str):
        from google import genai
        from google.genai import errors, types
        self.types, self.errors = types, errors
        self.client = genai.Client(api_key=key, vertexai=False, http_options=types.HttpOptions(timeout=300_000))
        self._ids: list[str] | None = None
        self._busy: set[str] = set()  # models that couldn't answer, so the next steps of the same work don't wait for them again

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
            problem.code = getattr(e, "code", None) or 0
            problem.unbilled = problem.code >= 400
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

    def _stand_ins(self, model: str) -> list[str]:
        if self._ids is None:
            try:
                self._ids = [m["id"] for m in self.models()]
            except TraderError:
                return []  # the overload is what the user should hear about
        return stand_ins(model, self._ids)

    def _contents(self, model: str, chosen: str, history: list[dict]) -> list:
        """The history as `model` can read it. Signed reasoning is only valid for the model that wrote it."""
        out = []
        for message in history:
            m = {k: v for k, v in message.items() if k != "model"}
            if m["role"] == "model" and message.get("model", chosen) != model:
                m["parts"] = [{**{k: v for k, v in p.items() if k != "thought_signature"},
                               **({"thought_signature": self.NO_SIGNATURE} if p.get("function_call") and p.get("thought_signature") else {})}
                              for p in m.get("parts") or []]
                m["parts"] = [p for p in m["parts"] if p and not p.get("thought")] or [{"text": "(no reply)"}]
            out.append(self.types.Content.model_validate(m))
        return out

    def stream(self, model, system, tools, history, must_call=False, max_tokens=MAX_TOKENS):
        """When Google is overloaded, another model on the same key answers instead, as long as nothing was shown of the first reply."""
        overload, waiting = None, [model]
        if model in self._busy:
            overload = TraderError("")
            waiting = sorted([model, *self._stand_ins(model)], key=lambda i: i in self._busy)
        while waiting:
            trying, shown = waiting.pop(0), False
            try:
                for item in self._stream(trying, model, system, tools, history, must_call, max_tokens):
                    if isinstance(item, Turn) and trying != model:
                        item.stood_in = trying
                    shown = True
                    yield item
                return
            except TraderError as e:
                code = e.code
                # A stand-in may also be one this key can't use, so any refusal of it means trying the next.
                if shown or code != self.OVERLOADED and (trying == model or code < 400):
                    raise
                log.warning("%s couldn't answer (%s)", trying, code)
                self._busy.add(trying)
                if not overload:
                    overload, waiting = e, self._stand_ins(model)
        problem = TraderError("Google's Gemini servers are overloaded, and no other model on your key at the same price level or lower could answer. "
                              "Try again in a few minutes.")
        problem.unbilled = True
        raise problem

    def _stream(self, model, chosen, system, tools, history, must_call, max_tokens):
        t = self.types
        force = {"tool_config": t.ToolConfig(function_calling_config=t.FunctionCallingConfig(mode="ANY"))} if must_call else {}
        config = t.GenerateContentConfig(
            system_instruction=system, max_output_tokens=max_tokens,
            tools=[t.Tool(function_declarations=[
                t.FunctionDeclaration(name=x["name"], description=x["description"], parameters_json_schema=x["schema"])
                for x in tools])],
            **force, automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))
        contents = self._contents(model, chosen, history)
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
            message={**t.Content(role="model", parts=parts).model_dump(mode="json", exclude_none=True), "model": model},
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
        if "datainspectionfailed" in text.lower().replace("_", ""):
            problem = TraderError("Qwen's content filter refused this. It can react to ordinary news, for example about politics or conflict. "
                                  "Ask something else, or use another AI service for it.")
            problem.filtered = "output data" not in text.lower()  # leaving something out doesn't help when it was Qwen's own reply
            return problem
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

    def withhold(self, history: list[dict], names: tuple[str, ...], everything: bool = False) -> bool:
        """Takes the results of these tools out of the history: those in the newest message that has any, or all of them.
        Says whether there was anything left to take out."""
        called = {b["id"]: b["name"] for m in history if m["role"] == "assistant" for b in m["content"] if b["type"] == "tool_use"}
        found = False
        for i in range(len(history) - 1, -1, -1):
            wanted = [b["type"] == "tool_result" and called.get(b["tool_use_id"]) in names and b["content"] != WITHHELD for b in history[i]["content"]]
            if any(wanted):
                history[i] = {**history[i], "content": [{**b, "content": WITHHELD} if w else b for b, w in zip(history[i]["content"], wanted, strict=True)]}
                found = True
                if not everything:
                    break
        return found

    def _open(self, model, system, tools, history, max_tokens):
        mark = {"cache_control": {"type": "ephemeral"}}
        *before, last = history  # copied where marked, because the history itself must stay as it is
        last = {**last, "content": [*last["content"][:-1], {**last["content"][-1], **mark}]}
        # Qwen's thinking isn't limited by max_tokens, so both get a share and the total stays within what was asked for.
        think = max_tokens // 3
        return self.client.messages.stream(
            model=model, max_tokens=max_tokens - think, thinking={"type": "enabled", "budget_tokens": think},
            system=[{"type": "text", "text": system, **mark}], tools=tools, messages=[*before, last])


class OpenAIProvider:
    """OpenAI's Responses API. A message in the history holds the items of one turn, which are sent as one flat list."""
    label = "OpenAI"
    default_model = "gpt-6.2-sol"
    filter_model = "gpt-6-luna"
    filter_parts = 6  # OpenAI may restrict accounts that keep sending what its rules refuse

    def __init__(self, key: str):
        import openai
        self.sdk = openai
        self.client = openai.OpenAI(api_key=key, timeout=300)

    def _problem(self, code: str | None, message: str) -> TraderError | None:
        """What went wrong, for the codes that can come before a reply as well as halfway."""
        if code == "insufficient_quota" or "exceeded your current quota" in message:
            return TraderError("Your OpenAI account has no API credit left. Add credit under Billing at platform.openai.com. A ChatGPT subscription doesn't include it.")
        if code == "bio_policy" or code == "invalid_prompt" and "polic" in message.lower():
            problem = TraderError("OpenAI refused this because of its usage rules. It can react to harmless text. Ask something else, or use another AI service for it.")
            problem.filtered = True
            return problem
        if code == "rate_limit_exceeded":
            return TraderError("OpenAI's rate limit was reached. Wait a minute and try again.")
        return None

    def _explain(self, e) -> TraderError:
        a, message = self.sdk, str(getattr(e, "message", ""))
        if known := self._problem(getattr(e, "code", None), message):
            return known
        if isinstance(e, a.AuthenticationError):
            return TraderError("OpenAI rejected the API key. Check it in Settings.")
        if isinstance(e, a.PermissionDeniedError):
            return TraderError("This OpenAI key isn't allowed to do that. Give it all permissions at platform.openai.com, and check that your account may use the model.")
        if isinstance(e, a.NotFoundError):
            return TraderError("Your OpenAI account can't use that model. Choose another in Settings.")
        if isinstance(e, a.RateLimitError):
            return TraderError("OpenAI's rate limit was reached. Wait a minute and try again.")
        if isinstance(e, a.APIStatusError):
            return TraderError(f"OpenAI returned an error ({e.status_code}): {message}")
        if isinstance(e, a.APIConnectionError):
            return TraderError("Couldn't reach OpenAI. Check your internet connection.")
        return TraderError(f"OpenAI returned an error: {message}")

    def models(self) -> list[dict]:
        """GPT-5 and newer, newest first. Older ones, dated copies and models for sound or pictures are left out."""
        try:
            found = sorted(self.client.models.list(), key=lambda m: m.created, reverse=True)
        except self.sdk.APIError as e:
            raise self._explain(e) from e
        skip = ("audio", "realtime", "image", "tts", "transcribe", "translate", "live", "search", "codex", "chat")
        out = []
        for m in found:
            version = re.match(r"gpt-(\d+)", m.id)
            if version and int(version[1]) >= 5 and not re.search(r"\d{4}-\d\d-\d\d", m.id) and not any(s in m.id for s in skip):
                _, number, *words = m.id.split("-")
                out.append({"id": m.id, "name": " ".join([f"GPT-{number}", *(w.capitalize() for w in words)])})
        return out

    def check(self) -> None:
        self.models()

    def user(self, text: str) -> dict:
        return {"role": "user", "items": [{"role": "user", "content": text}]}

    def without_reasoning(self, history: list[dict]) -> list[dict]:
        # The ids go too, because OpenAI uses them to look for the reasoning that belonged to an item.
        return [{**m, "items": [{k: v for k, v in i.items() if k != "id"} for i in m["items"] if i.get("type") != "reasoning"]} for m in history]

    def results(self, items) -> dict:
        return {"role": "user", "items": [{"type": "function_call_output", "call_id": call.id, "output": json.dumps(result, default=str)} for call, result, _ in items]}

    def withhold(self, history: list[dict], names: tuple[str, ...], everything: bool = False) -> bool:
        """As for Qwen."""
        called = {i["call_id"]: i["name"] for m in history for i in m["items"] if i.get("type") == "function_call"}
        found = False
        for n in range(len(history) - 1, -1, -1):
            wanted = [i.get("type") == "function_call_output" and called.get(i["call_id"]) in names and i["output"] != WITHHELD for i in history[n]["items"]]
            if any(wanted):
                history[n] = {**history[n], "items": [{**i, "output": WITHHELD} if w else i for i, w in zip(history[n]["items"], wanted, strict=True)]}
                found = True
                if not everything:
                    break
        return found

    def stream(self, model, system, tools, history, must_call=False, max_tokens=MAX_TOKENS):
        items, final, refused = [], None, False
        try:
            events = self.client.responses.create(
                model=model, instructions=system, input=[i for m in history for i in m["items"]], max_output_tokens=max_tokens, stream=True,
                store=False, include=["reasoning.encrypted_content"],  # nothing is kept at OpenAI for later, so the reasoning travels with the history
                tools=[{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["schema"], "strict": False} for t in tools],
                tool_choice="required" if must_call else "auto")
            with events:
                for e in events:
                    if e.type == "response.output_text.delta":
                        yield e.delta
                    elif e.type == "response.refusal.done":
                        refused = True
                    elif e.type == "response.output_item.done":
                        items.append(e.item)
                    elif e.type in ("response.completed", "response.incomplete"):
                        final = e.response
                    elif e.type in ("response.failed", "error"):
                        error = e.response.error if e.type == "response.failed" else e
                        code, message = (error.code, error.message) if error else (None, "no reason given")
                        raise self._problem(code, message) or TraderError(f"OpenAI couldn't finish the reply: {message}")
        except self.sdk.APIError as e:
            problem = self._explain(e)
            problem.unbilled = getattr(e, "status_code", 0) >= 400  # not when the connection broke halfway
            raise problem from e
        if not final:
            raise TraderError("OpenAI's reply was incomplete. Try again.")
        cut = final.incomplete_details.reason if final.status == "incomplete" and final.incomplete_details else None
        calls = []
        for i in items:
            if i.type == "function_call":
                try:
                    calls.append(ToolCall(i.call_id, i.name, json.loads(i.arguments or "{}")))
                except ValueError:  # cut short; the call still needs an answer
                    calls.append(ToolCall(i.call_id, i.name, {}))
                    cut = cut or "max_output_tokens"
        stop = "refused" if refused or cut == "content_filter" else "length" if cut or final.status == "incomplete" else "tools" if calls else "done"
        u = final.usage
        read, wrote = (u.input_tokens, u.output_tokens) if u else (0, 0)
        about = u.input_tokens_details if u else None
        cached, written = (getattr(about, "cached_tokens", 0) or 0, getattr(about, "cache_write_tokens", 0) or 0)
        yield Turn(
            usage=[{"model": model, "input": max(0, read - cached - written), "cached": cached, "written": written, "output": wrote}],
            message={"role": "assistant", "items": [i.model_dump(mode="json", exclude_none=True) for i in items]},
            calls=calls, stop=stop, tokens={"input": read, "output": wrote})


PROVIDERS = {"anthropic": AnthropicProvider, "gemini": GeminiProvider, "openai": OpenAIProvider, "qwen": QwenProvider}
