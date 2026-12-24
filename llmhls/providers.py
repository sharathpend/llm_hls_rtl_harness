"""Model providers. chat(messages) takes [{"role": "user"|"assistant", "text": ...}] and returns
dict(text, input_tokens, cached_tokens, output_tokens, stop, usage). input_tokens includes the cached ones.

anthropic and gemini use the official Python packages. openai is any service with an OpenAI-compatible
chat completions endpoint and needs no package. replay makes no call at all.
"""

import json
import os
import urllib.error
import urllib.request

from .design import read


class CallError(Exception):
    """code: the HTTP status, None for a network error. 499: the answer timed out; the call may have been
    billed, so it is not sent again."""

    def __init__(self, code, text):
        super().__init__("HTTP %s: %s" % (code, text))
        self.code = code


def key(var):
    if not os.environ.get(var):
        raise SystemExit("Set the environment variable %s to your API key (or use --key-env)." % var)
    return os.environ[var]


class Anthropic:
    def __init__(self, a):
        import anthropic

        self.client = anthropic.Anthropic(max_retries=0, timeout=a.api_timeout)
        self.model, self.max_tokens, self.effort = a.model, a.max_tokens, a.effort
        self.extra = json.loads(a.extra) if a.extra else {}

    def chat(self, messages):
        kw = dict(model=self.model, max_tokens=self.max_tokens, **self.extra)
        kw["messages"] = [{"role": m["role"], "content": m["text"]} for m in messages]
        if self.effort:
            kw["output_config"] = {"effort": self.effort}
        with self.client.messages.stream(**kw) as s:
            r = s.get_final_message()
        text = "".join(b.text for b in r.content if b.type == "text")
        cached = getattr(r.usage, "cache_read_input_tokens", None) or 0
        written = getattr(r.usage, "cache_creation_input_tokens", None) or 0
        return dict(
            text=text,
            input_tokens=r.usage.input_tokens + cached + written,
            cached_tokens=cached,
            output_tokens=r.usage.output_tokens,
            stop=r.stop_reason,
            usage=r.usage.model_dump(mode="json"),
        )


class Gemini:
    def __init__(self, a):
        from google import genai
        from google.genai import types

        self.types = types
        self.client = genai.Client(
            api_key=key(a.key_env or "GEMINI_API_KEY"),
            http_options={"api_version": "v1beta", "timeout": a.api_timeout * 1000},  # v1 has no preview models
        )
        self.model = a.model
        self.config = dict(max_output_tokens=a.max_tokens, **(json.loads(a.extra) if a.extra else {}))
        if a.effort:
            self.config["thinking_config"] = {"thinking_level": a.effort}
        if a.service_tier:
            self.config["service_tier"] = a.service_tier

    def chat(self, messages):
        t = self.types
        contents = [
            t.Content(
                role="user" if m["role"] == "user" else "model", parts=[t.Part.from_text(text=m["text"])]
            )
            for m in messages
        ]
        r = self.client.models.generate_content(
            model=self.model, contents=contents, config=t.GenerateContentConfig(**self.config)
        )
        u = r.usage_metadata
        return dict(
            text=r.text or "",
            input_tokens=u.prompt_token_count or 0,
            cached_tokens=u.cached_content_token_count or 0,
            output_tokens=(u.candidates_token_count or 0) + (u.thoughts_token_count or 0),
            stop=str(r.candidates[0].finish_reason) if r.candidates else "none",
            usage=u.model_dump(mode="json"),
        )


class OpenAICompatible:
    def __init__(self, a):
        if not a.base_url:
            raise SystemExit("--provider openai needs --base-url, for example https://api.openai.com/v1")
        self.url = a.base_url.rstrip("/") + "/chat/completions"
        self.key, self.model, self.max_tokens = key(a.key_env or "OPENAI_API_KEY"), a.model, a.max_tokens
        self.timeout, self.tokens_field = a.api_timeout, a.max_tokens_field
        self.extra = json.loads(a.extra) if a.extra else {}

    def chat(self, messages):
        body = dict(model=self.model, stream=False, **self.extra)
        body[self.tokens_field] = self.max_tokens
        body["messages"] = [{"role": m["role"], "content": m["text"]} for m in messages]
        head = {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=head, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as f:
                d = json.loads(f.read().decode())
        except urllib.error.HTTPError as e:
            raise CallError(e.code, e.read().decode(errors="replace")[:500])
        except TimeoutError as e:
            raise CallError(499, "no answer within %d s, possibly billed (%s)" % (self.timeout, e))
        except urllib.error.URLError as e:
            raise CallError(None, "network: %s" % e)
        c, u = d["choices"][0], d.get("usage") or {}
        return dict(
            text=c["message"].get("content") or "",
            input_tokens=u.get("prompt_tokens", 0),
            cached_tokens=(u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0,
            output_tokens=u.get("completion_tokens", 0),
            stop=c.get("finish_reason"),
            usage=u,
        )


def saved_answer(text, stop):
    return dict(text=text, input_tokens=0, cached_tokens=0, output_tokens=0, stop=stop, usage={})


class Replay:
    """Answers with fixed items, one per call (the last one repeats). An item is a folder with source files, or
    a text file with a saved answer."""

    def __init__(self, items, names):
        self.items, self.k = [], 0
        for path in items:
            if os.path.isfile(path):
                self.items.append(read(path))
            elif os.path.isdir(path):
                have = [n for n in names if os.path.exists(os.path.join(path, n))]
                self.items.append(
                    "\n\n".join("File: %s\n```\n%s```" % (n, read(os.path.join(path, n))) for n in have)
                )
            else:
                raise SystemExit("No such file or folder: %s" % path)

    def chat(self, messages):
        text = self.items[min(self.k, len(self.items) - 1)]
        self.k += 1
        return saved_answer(text, "replay")


PROVIDERS = {"anthropic": Anthropic, "gemini": Gemini, "openai": OpenAICompatible}
