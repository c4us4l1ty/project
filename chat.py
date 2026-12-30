#!/usr/bin/env python3
"""
Pendrive AI Chat -- chat with an AI inside a plain text file.

Type a question after "Q:" in any .txt file, run this script on that
file (the bundled VSCode/Zed tasks do it for you), and the answer is
streamed in right below as "A: ...". Next question goes after the next
"Q:" -- the whole conversation lives in the file, and previous Q/A
pairs are sent to the model as history.

Zero dependencies: only the Python 3 standard library is used, so
there is nothing to `pip install` and nothing to download except
Python itself (preinstalled on almost every Linux/macOS machine;
on Windows the `py` launcher usually ships with it -- see chat.ps1
for a no-Python fallback).

Usage:
    python3 chat.py chat.txt                 # answer the pending Q:
    python3 chat.py --text "why is sky blue?" chat.txt
                                             # append a new Q/A pair
    python3 chat.py --text "why is sky blue?"# print answer to stdout
    python3 chat.py --demo chat.txt          # offline fake answer
    python3 chat.py --pipe                   # editor extension mode (JSON stdin/stdout)

Configuration (first match wins):
    --config PATH | $AI_CONFIG | config.txt next to this script |
    ./config.txt in the current directory | environment variables
    (AI_PROVIDER / AI_API_KEY / AI_MODEL, or provider specific keys
    like OPENROUTER_API_KEY). See config.example.txt.

Providers: openrouter | openai (ChatGPT) | anthropic (Claude) |
           nvidia (NIM) | ollama (local) | demo (offline fake) |
           free (built-in OpenRouter+NVIDIA free fallback chain) |
           or route=provider:model,provider:model,... in config
"""

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

VERSION = "1.0.0"

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful assistant chatting inside a plain-text file. "
    "Answer concisely and clearly. Plain text or Markdown is fine."
)

# provider -> defaults. Everything here can be overridden in config.txt
# (provider=, api_key=, model=, base_url=).
PROVIDERS = {
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "env_key": "OPENROUTER_API_KEY",
        "label": "OpenRouter",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "env_key": "OPENAI_API_KEY",
        "label": "OpenAI (ChatGPT)",
    },
    "anthropic": {
        # Native Messages API (the OpenAI-compat endpoint at
        # https://api.anthropic.com/v1 is only meant for testing).
        "base_url": "https://api.anthropic.com/v1/messages",
        "model": "claude-sonnet-4-5",
        "env_key": "ANTHROPIC_API_KEY",
        "label": "Anthropic (Claude)",
    },
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "model": "meta/llama-3.1-8b-instruct",
        "env_key": "NVIDIA_API_KEY",
        "label": "NVIDIA NIM",
    },
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.2",
        "env_key": None,  # local, no key needed
        "label": "Ollama (local)",
    },
    "demo": {
        "base_url": "",
        "model": "demo",
        "env_key": None,  # offline fake, no key/network needed
        "label": "Demo (offline)",
    },
}

PROVIDER_ALIASES = {
    "chatgpt": "openai",
    "gpt": "openai",
    "claude": "anthropic",
    "nim": "nvidia",
    "open-router": "openrouter",
}

USER_MARKERS = {"q", "question", "you", "user"}
ASSISTANT_MARKERS = {"a", "answer", "assistant"}
# A marker may be bare ("Q: ...", as in chat.md / notes.txt) or tucked
# behind a comment token ("# Q: ..." in Python, "// Q: ..." in JS), so
# the same protocol works inside code files without breaking syntax.
MARKER_RE = re.compile(
    r"^\s*(#|//|--|<!--)?\s*(Q|Question|You|User|A|Assistant|Answer)\s*:\s?(.*)$",
    re.IGNORECASE,
)

COMPLETE_SYSTEM_PROMPT = (
    "You are a code completion engine inside a text editor. The user "
    "gives you a file and an instruction. Output ONLY the completed "
    "code: no explanations, no markdown fences, no commentary. Match "
    "the style and indentation of the surrounding code."
)


class UsageError(Exception):
    """Friendly, user-facing error (bad config, missing key, ...)."""


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def parse_config_text(text):
    """Parse simple `key=value` lines (# comments allowed)."""
    cfg = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]  # quoted: keep everything inside verbatim
        else:
            hash_idx = value.find(" #")  # unquoted: strip trailing inline comment
            if hash_idx != -1:
                value = value[:hash_idx].rstrip()
        cfg[key] = value
    return cfg


def find_config_file(explicit=None):
    """Locate config.txt: explicit arg -> $AI_CONFIG -> next to this
    script (i.e. the pendrive root) -> ./config.txt."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("AI_CONFIG"):
        candidates.append(os.environ["AI_CONFIG"])
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.txt"))
    candidates.append(os.path.join(os.getcwd(), "config.txt"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def load_config(explicit=None):
    path = find_config_file(explicit)
    cfg = {}
    if path:
        with open(path, encoding="utf-8-sig") as fh:
            cfg = parse_config_text(fh.read())
    # Environment overrides config file.
    env_map = {
        "provider": "AI_PROVIDER",
        "api_key": "AI_API_KEY",
        "model": "AI_MODEL",
        "base_url": "AI_BASE_URL",
    }
    for key, env_name in env_map.items():
        if os.environ.get(env_name):
            cfg[key] = os.environ[env_name]
    cfg["_config_path"] = path
    return cfg


def resolve_provider(cfg, cli_provider=None, cli_model=None):
    """Merge config + env into a concrete provider description."""
    name = (cli_provider or cfg.get("provider") or "openrouter").strip().lower()
    name = PROVIDER_ALIASES.get(name, name)
    if name not in PROVIDERS:
        known = ", ".join(sorted(PROVIDERS))
        raise UsageError(f"Unknown provider {name!r}. Known providers: {known}.")
    spec = dict(PROVIDERS[name])
    spec["name"] = name

    # API key: config -> generic env -> provider-specific env.
    api_key = cfg.get("api_key", "").strip()
    if not api_key and spec.get("env_key"):
        api_key = os.environ.get(spec["env_key"], "").strip()
    spec["api_key"] = api_key

    spec["model"] = (cli_model or cfg.get("model") or spec["model"]).strip()
    spec["base_url"] = (cfg.get("base_url") or spec["base_url"]).strip().rstrip("/")
    spec["system_prompt"] = cfg.get("system_prompt") or DEFAULT_SYSTEM_PROMPT

    try:
        temp = float(cfg.get("temperature", "0.7"))
        spec["temperature"] = min(max(temp, 0.0), 2.0) if math.isfinite(temp) else 0.7
    except (TypeError, ValueError):
        spec["temperature"] = 0.7
    try:
        parsed_tokens = int(cfg.get("max_tokens")) if cfg.get("max_tokens") else None
        spec["max_tokens"] = parsed_tokens if parsed_tokens and parsed_tokens > 0 else None
    except (TypeError, ValueError):
        spec["max_tokens"] = None
    try:
        parsed_turns = int(cfg.get("max_turns", "20"))
        spec["max_turns"] = parsed_turns if parsed_turns >= 0 else 20
    except (TypeError, ValueError):
        spec["max_turns"] = 20
    try:
        parsed_timeout = int(cfg.get("timeout") or 300)
        spec["timeout"] = parsed_timeout if parsed_timeout >= 1 else 300
    except (TypeError, ValueError):
        spec["timeout"] = 300

    if name not in ("demo", "ollama") and not api_key:
        where = cfg.get("_config_path") or "your config.txt"
        raise UsageError(
            f"No API key found for {spec['label']}.\n"
            f"  Put it in {where}:   api_key=YOUR_KEY_HERE\n"
            f"  (copy config.example.txt to config.txt and fill it in),\n"
            f"  or set the {spec.get('env_key') or 'AI_API_KEY'} environment variable."
        )
    return spec


# --------------------------------------------------------------------------
# free-model routing: ordered fallback chain (route= / provider=free)
# --------------------------------------------------------------------------

# Built-in free fallback chain. OpenRouter's `openrouter/free` router lets
# OpenRouter itself pick a working free model server-side; the specific
# :free entries and the NVIDIA entries (separate infra + quota pool) are
# client-side fallbacks for when a free model is removed, rate-limited,
# or down. NOTE: OpenRouter counts failed attempts toward its daily free
# cap (50/day without credits), so the router-first order matters.
FREE_ROUTE = [
    ("openrouter", "openrouter/free"),
    ("openrouter", "z-ai/glm-5.3:free"),
    ("openrouter", "nvidia/nemotron-3.5-lightning:free"),
    ("openrouter", "google/gemma-4-31b-it:free"),
    ("openrouter", "prime-intellect/intellect-4:free"),
    ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b"),
    ("nvidia", "meta/llama-3.3-70b-instruct"),
    ("nvidia", "deepseek-ai/deepseek-v4.1-flash"),
    ("nvidia", "openai/gpt-oss-120b"),
]

FREE_CACHE_TTL = 24 * 3600  # seconds


def _cfg_bool(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def parse_route_value(text):
    """'openrouter:openrouter/free, nvidia:meta/llama-3.3-70b-instruct'
    -> [('openrouter', 'openrouter/free'), ('nvidia', 'meta/llama-3.3-70b-instruct')].
    Split on the FIRST colon only (models contain ':' like ':free').
    A bare provider name means 'that provider, its default model'."""
    entries = []
    for raw in text.split(","):
        raw = raw.strip()
        if not raw:
            continue
        if ":" in raw:
            provider, model = raw.split(":", 1)
            entries.append((provider.strip().lower(), model.strip() or None))
        else:
            entries.append((raw.lower(), None))
    return entries


def parse_openrouter_free_models(payload):
    """Filter an OpenRouter /models payload down to free chat model IDs."""
    ids = []
    if not isinstance(payload, dict):
        return ids
    banned = ("embed", "rerank", "whisper", "tts", "speech", "transcri", "audio", "image", "video")
    for model in payload.get("data") or []:
        mid = str(model.get("id") or "")
        if not mid.endswith(":free"):
            continue
        if any(bad in mid.lower() for bad in banned):
            continue
        if (model.get("context_length") or 0) < 16000:
            continue
        ids.append(mid)
    return ids


def _fetch_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _free_cache_path(cfg):
    base = cfg.get("_config_path")
    directory = (
        os.path.dirname(os.path.abspath(base)) if base
        else os.path.dirname(os.path.abspath(__file__))
    )
    return os.path.join(directory, ".free-models-cache.json")


def _read_free_cache(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        ts = float(data["ts"])
        if not isinstance(data.get("ids"), list):
            return None
        ids = [str(x) for x in data["ids"]]
        return (ts, ids) if ids else None
    except Exception:
        return None


def _write_free_cache(path, ts, ids):
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"ts": ts, "ids": ids}, fh)
    except Exception:
        pass  # read-only pendrive etc.: discovery just won't cache


def discover_openrouter_free(cfg):
    """Today's OpenRouter :free chat models (cached 24h beside the config).
    Returns [] on any failure -- callers fall back to the static chain."""
    cache_path = _free_cache_path(cfg)
    now = time.time()
    cached = _read_free_cache(cache_path)
    if cached and now - cached[0] < FREE_CACHE_TTL:
        return cached[1]
    try:
        payload = _fetch_json("https://openrouter.ai/api/v1/models", timeout=8)
        ids = parse_openrouter_free_models(payload)
    except Exception:
        return cached[1] if cached else []
    if ids:
        _write_free_cache(cache_path, now, ids)
    return ids


def provider_keys(cfg, name):
    """All API keys configured for provider `name`, in account order.

    Sources, in order: <provider>_key= (account 1), <provider>_keys=
    (comma-separated, accounts 2..n), then the env vars
    <PROVIDER>_API_KEY and <PROVIDER>_API_KEYS. Duplicates removed.
    The shared api_key= is deliberately NOT included here; callers
    decide when it may be used (single-entry routes only)."""
    keys = []

    def add(value):
        value = (value or "").strip()
        if value and value not in keys:
            keys.append(value)

    add(cfg.get(f"{name}_key"))
    for part in (cfg.get(f"{name}_keys") or "").split(","):
        add(part)
    env_key = PROVIDERS.get(name, {}).get("env_key")
    if env_key:
        add(os.environ.get(env_key))
        for part in (os.environ.get(env_key + "S") or "").split(","):
            add(part)
    return keys


def spec_label(spec):
    """'OpenRouter account 2 (z-ai/glm-5.3:free)'-style label for errors/logs."""
    account = spec.get("account")
    who = f"{spec['label']} account {account}" if account else spec["label"]
    return f"{who} ({spec['model']})"


def resolve_route(cfg, cli_provider=None, cli_model=None):
    """Resolve the ordered list of provider specs to try.

    Returns (specs, notes): specs is non-empty; notes describes skipped
    entries (unknown provider, missing key). Without route/free config
    this is the legacy single-provider behaviour -- except that several
    keys for that provider (<provider>_keys=...) expand to one spec per
    account, tried in order."""
    notes = []
    timeout_set = bool(cfg.get("timeout")) and str(cfg.get("timeout")).strip() not in ("", "0")
    raw_route = (cfg.get("route") or "").strip()
    eff = (cli_provider or cfg.get("provider") or "").strip().lower()
    eff = PROVIDER_ALIASES.get(eff, eff)
    entries = None
    if raw_route:
        entries = parse_route_value(raw_route)
    elif eff == "free":
        entries = list(FREE_ROUTE)
        if _cfg_bool(cfg.get("auto_free")):
            discovered = discover_openrouter_free(cfg)
            if discovered:
                entries = [("openrouter", m) for m in discovered] + entries
    if not entries:
        legacy_name = PROVIDER_ALIASES.get(eff, eff) or "openrouter"
        legacy_keys = provider_keys(cfg, legacy_name) if legacy_name in PROVIDERS else []
        if len(legacy_keys) > 1:
            specs = []
            for idx, key in enumerate(legacy_keys):
                sub = dict(cfg)
                sub["api_key"] = key
                spec = resolve_provider(sub, cli_provider, cli_model)
                spec["account"] = idx + 1
                specs.append(spec)
            if not timeout_set:
                for spec in specs:
                    spec["timeout"] = 60  # failover chain: fail fast per account
            return specs, notes
        return [resolve_provider(cfg, cli_provider, cli_model)], notes

    # Expand bare "free" entries inside an explicit route.
    expanded = []
    for prov, model in entries:
        if PROVIDER_ALIASES.get(prov, prov) == "free" and model is None:
            expanded.extend(FREE_ROUTE)
        else:
            expanded.append((prov, model))
    seen, uniq = set(), []
    for prov, model in expanded:
        if (prov, model) not in seen:
            seen.add((prov, model))
            uniq.append((prov, model))

    specs = []
    for prov, model in uniq:
        name = PROVIDER_ALIASES.get(prov, prov)
        if name not in PROVIDERS:
            notes.append(f"route: unknown provider {prov!r} skipped")
            continue
        # Account keys for this provider, in order (<provider>_key= is
        # account 1, <provider>_keys=a,b,c adds accounts 2..n; env vars
        # work too). Each route entry is tried against every account in
        # turn, so one account's quota/key problem fails over to the next
        # account. A single shared api_key is only honoured when the
        # route has one entry and no per-provider keys, so a key is never
        # sent to the wrong provider.
        keys = provider_keys(cfg, name)
        if not keys and len(uniq) == 1:
            shared = (cfg.get("api_key") or "").strip()
            if shared:
                keys = [shared]
        if not keys and name not in ("demo", "ollama"):
            notes.append(
                f"route: {name}:{model or 'default model'} skipped "
                f"(No API key found for {PROVIDERS[name]['label']}. Set "
                f"{name}_key=/ {name}_keys= in config.txt or the "
                f"{PROVIDERS[name].get('env_key')} environment variable.)"
            )
            continue
        if not keys:
            keys = [""]
        for idx, key in enumerate(keys):
            sub = dict(cfg)
            sub["api_key"] = key
            try:
                spec = resolve_provider(sub, name, model)
            except UsageError as e:
                notes.append(
                    f"route: {name}:{model or 'default model'} skipped ({str(e).splitlines()[0]})"
                )
                continue
            if len(keys) > 1:
                spec["account"] = idx + 1
            if (len(uniq) > 1 or len(keys) > 1) and not timeout_set:
                spec["timeout"] = 60  # fail fast per entry; the chain is the safety net
            specs.append(spec)
    # Aliases can duplicate an entry (route=chatgpt:x,openai:x): drop exact
    # repeats so one account is never billed twice for the same attempt.
    deduped, seen_specs = [], set()
    for spec in specs:
        dedupe_key = (spec["name"], spec["model"], spec.get("api_key") or "")
        if dedupe_key not in seen_specs:
            seen_specs.add(dedupe_key)
            deduped.append(spec)
    specs = deduped
    if not specs:
        raise UsageError(
            "route: no usable provider/model entries.\n"
            + "\n".join(f"  - {n}" for n in notes)
        )
    return specs, notes


def routed_stream(specs, messages_factory, notes=()):
    """Yield text from the first spec that produces a real answer.

    Fallback policy (worst-case oriented):
    - Failure BEFORE any non-whitespace output (404 model gone, 429 rate
      limit, 401/403 key problems, timeout, connection refused, empty
      response) -> silently try the next entry. Downstream provably
      never sees the failed attempt (whitespace-only output is held
      back until real content arrives).
    - Failure AFTER real content streamed -> raised as-is; retrying
      would corrupt the partial answer already shown/written.
    - Every entry failing -> one UsageError summarising each attempt.
    - Account/provider circuit breaker: an HTTP 401/402/403/429 means
      that ACCOUNT is out (bad key, quota exhausted) -- its remaining
      entries are skipped instantly instead of burning a quota-counted
      attempt each. "Could not reach" (DNS/connection/TLS; not a
      timeout) means the PROVIDER host is down -- skip its remaining
      entries (all accounts) and move on.
    The winning spec gets spec["used"] = True.
    """
    failures = [f"skipped: {n}" for n in notes]
    dead_accounts = {}   # (provider, api_key) -> first error line
    dead_providers = {}  # provider name -> first error line
    for spec in specs:
        account_id = (spec["name"], spec.get("api_key") or "")
        if spec["name"] in dead_providers:
            failures.append(
                f"{spec_label(spec)}: skipped (provider unreachable: "
                f"{dead_providers[spec['name']]})"
            )
            continue
        if account_id in dead_accounts:
            failures.append(
                f"{spec_label(spec)}: skipped (same account already "
                f"failed: {dead_accounts[account_id]})"
            )
            continue
        produced = False
        held = []
        try:
            for chunk in make_stream(spec, messages_factory(spec)):
                if not produced:
                    held.append(chunk)
                    if "".join(held).strip():
                        produced = True
                        yield from held
                        held = []
                    continue
                yield chunk
        except Exception as e:
            # Any pre-content failure (HTTP status, timeout surfacing as
            # a raw socket error, malformed chunk, ...) falls through to
            # the next entry; post-content failures still propagate.
            if produced:
                raise
            msg = str(e) or repr(e)
            if any(code in msg for code in ("HTTP 401", "HTTP 402", "HTTP 403", "HTTP 429")):
                dead_accounts[account_id] = msg.splitlines()[0]
            elif "Could not reach" in msg and "timed out" not in msg:
                dead_providers[spec["name"]] = msg.splitlines()[0]
            failures.append(f"{spec_label(spec)}: {e}")
            continue
        if produced:
            spec["used"] = True
            return
        failures.append(f"{spec_label(spec)}: empty response")
    raise UsageError(
        "All route entries failed:\n" + "\n".join(f"  - {f}" for f in failures)
    )


# --------------------------------------------------------------------------
# chat file format:  lines starting with "Q:" / "A:" (aliases allowed)
# --------------------------------------------------------------------------

def parse_turns(text):
    """Split file text into [{'role': 'user'|'assistant', 'text': str}].

    Anything before the first marker is a preamble and is ignored.
    Empty turns (like the trailing "Q: " scaffold we leave ready for
    the next question) are dropped.
    """
    turns = []
    current = None
    for line in text.splitlines():
        m = MARKER_RE.match(line)
        if m:
            marker = m.group(2).lower()
            role = "user" if marker in USER_MARKERS else "assistant"
            # comment token in front of the marker ("# " / "// " / ...), or ""
            prefix = (m.group(1) + " ") if m.group(1) else ""
            current = {"role": role, "prefix": prefix, "lines": [m.group(3)]}
            turns.append(current)
        elif current is not None:
            current["lines"].append(line)
    cleaned = []
    for turn in turns:
        body = "\n".join(turn["lines"]).strip()
        if body:
            cleaned.append({"role": turn["role"], "prefix": turn["prefix"], "text": body})
    return cleaned


def pending_turn(turns):
    """The last user turn dict if it has no assistant reply yet, else None."""
    if turns and turns[-1]["role"] == "user":
        return turns[-1]
    return None


def pending_question(turns):
    """The last user turn if it has no assistant reply yet, else None."""
    turn = pending_turn(turns)
    return turn["text"] if turn else None


# File extension -> line-comment prefix, used to format answers when a
# file has no existing comment markers to learn the style from.
EXT_COMMENT_PREFIX = {
    ".py": "# ", ".sh": "# ", ".bash": "# ", ".rb": "# ", ".pl": "# ",
    ".pm": "# ", ".r": "# ", ".yaml": "# ", ".yml": "# ",
    ".js": "// ", ".mjs": "// ", ".ts": "// ", ".java": "// ", ".c": "// ",
    ".h": "// ", ".cpp": "// ", ".hpp": "// ", ".cs": "// ", ".go": "// ",
    ".rs": "// ", ".php": "// ", ".swift": "// ", ".kt": "// ", ".scala": "// ",
    ".sql": "-- ", ".lua": "-- ", ".hs": "-- ",
    ".html": "<!-- ", ".xml": "<!-- ",
}


def comment_prefix_for(path, turns):
    """Comment prefix ('# ', '// ', ...) for answers appended to `path`:
    reuse the style of the file's existing markers when present."""
    for turn in reversed(turns):
        if turn.get("prefix"):
            return turn["prefix"]
    ext = os.path.splitext(path or "")[1].lower()
    return EXT_COMMENT_PREFIX.get(ext, "")


def build_messages(turns, spec, extra_user_text=None):
    """Turn list -> provider messages, capped at max_turns, with any
    consecutive same-role turns merged (some APIs insist on alternating)."""
    history = list(turns)
    if extra_user_text is not None:
        history.append({"role": "user", "text": extra_user_text})
    if spec["max_turns"] and len(history) > spec["max_turns"]:
        history = history[-spec["max_turns"]:]
    # Total-size guard: a weeks-old chat file must not grow past every
    # model's context window forever (that failure is unrecoverable --
    # we always send the whole history). Drop oldest turns first.
    while len(history) > 1 and sum(len(t["text"]) for t in history) > 120_000:
        history = history[1:]
    while history and history[0]["role"] == "assistant":
        history = history[1:]  # chat APIs require the first message to be a user turn
    messages = []
    for turn in history:
        if messages and messages[-1]["role"] == turn["role"]:
            messages[-1]["content"] += "\n\n" + turn["text"]
        else:
            messages.append({"role": turn["role"], "content": turn["text"]})
    return messages


def build_openai_payload(spec, messages, stream):
    return {
        "model": spec["model"],
        "messages": [{"role": "system", "content": spec["system_prompt"]}] + messages,
        "temperature": spec["temperature"],
        "stream": stream,
        **({"max_tokens": spec["max_tokens"]} if spec["max_tokens"] else {}),
    }


def build_anthropic_payload(spec, messages, stream):
    return {
        "model": spec["model"],
        "max_tokens": spec["max_tokens"] or 1024,
        "system": spec["system_prompt"],
        "messages": messages,
        "temperature": spec["temperature"],
        "stream": stream,
    }


# --------------------------------------------------------------------------
# HTTP streaming (stdlib urllib only)
# --------------------------------------------------------------------------

def _request(spec, url, payload, extra_headers):
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    headers.update(extra_headers)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        return urllib.request.urlopen(req, timeout=spec.get("timeout", 300))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500].strip()
        raise UsageError(f"{spec['label']} returned HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise UsageError(
            f"Could not reach {spec['label']} at {url} ({e.reason}). "
            "Check your internet connection / base_url."
        ) from e


def _content_to_text(value):
    """Provider content may be a string, None, or an OpenAI-style parts
    list ([{"type": "text", "text": ...}, ...]). Coerce to plain text;
    anything unrecognized becomes "" (never crashes the stream)."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for part in value:
            if isinstance(part, dict):
                text = part.get("text") or part.get("content") or ""
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


def stream_openai_compat(spec, messages):
    """Yield text chunks from an OpenAI-compatible chat-completions API."""
    url = spec["base_url"] + "/chat/completions"
    headers = {"Authorization": f"Bearer {spec['api_key']}"}
    if spec["name"] == "openrouter":
        headers["X-Title"] = "Pendrive AI Chat"
    resp = _request(spec, url, build_openai_payload(spec, messages, True), headers)
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            if line.startswith("data:"):
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                delta = {}
                if choices and isinstance(choices[0], dict):
                    delta = choices[0].get("delta") or {}
                text = _content_to_text(delta.get("content"))
                if text:
                    yield text
            elif line.startswith("{"):
                # Server ignored stream=true and sent one JSON body.
                try:
                    data = json.loads(line)
                    content = _content_to_text(data["choices"][0]["message"].get("content"))
                    if content:
                        yield content
                except (json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError):
                    continue


def stream_anthropic(spec, messages):
    """Yield text chunks from the native Anthropic Messages API."""
    headers = {
        "x-api-key": spec["api_key"],
        "anthropic-version": "2023-06-01",
    }
    resp = _request(
        spec, spec["base_url"], build_anthropic_payload(spec, messages, True), headers
    )
    with resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:])
            except json.JSONDecodeError:
                continue
            if event.get("type") == "content_block_delta":
                delta = event.get("delta", {})
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield delta["text"]
            elif event.get("type") == "message_stop":
                break


def stream_demo(spec, messages):
    """Offline fake answer, streamed word by word (no network, no key)."""
    last = messages[-1]["content"] if messages else ""
    answer = (
        "[demo mode - no API was called]\n"
        f"You asked: {last[:300]}\n\n"
        "This is a pretend answer so you can test the whole loop offline. "
        "To get real answers, copy config.example.txt to config.txt in this "
        "folder, paste your API key there, set provider= (openrouter, "
        "openai, anthropic or nvidia), save, and run me again."
    )
    for word in answer.split(" "):
        yield word + " "


def make_stream(spec, messages):
    if spec["name"] == "demo":
        return stream_demo(spec, messages)
    if spec["name"] == "anthropic":
        return stream_anthropic(spec, messages)
    return stream_openai_compat(spec, messages)


# --------------------------------------------------------------------------
# --pipe mode: machine protocol used by the VSCode extension
# (stdin: one JSON request; stdout: JSON lines -- delta/done/error)
# --------------------------------------------------------------------------

def build_complete_messages(spec, request):
    """Code-completion request -> messages (instruction + context)."""
    instruction = (request.get("instruction") or "Complete the code.").strip()
    before = (request.get("codeBefore") or "")[-8000:]
    selection = request.get("selection") or ""
    if len(selection) > 12000:  # keep both ends of a huge selection
        selection = selection[:6000] + "\n# ... [selection truncated] ...\n" + selection[-6000:]
    after = (request.get("codeAfter") or "")[:4000]
    filename = request.get("fileName") or ""
    parts = []
    if filename:
        parts.append(f"File: {filename}")
    parts.append(f"Instruction: {instruction}")
    if before:
        parts.append("--- code before the cursor/selection ---\n" + before)
    if selection:
        parts.append("--- code to complete or rewrite ---\n" + selection)
    else:
        parts.append("--- code to continue from the cursor ---\n"
                     "(output code that continues immediately from here)")
    if after:
        parts.append("--- code after (context only; do not repeat it) ---\n" + after)
    parts.append("Output only the code, nothing else.")
    return [{"role": "user", "content": "\n\n".join(parts)}]


def strip_code_fences(chunks):
    """Drop a leading ```lang fence line and trailing ``` from a stream.

    Holds back the last 3 characters so a closing fence split across
    chunks is still recognised. Yields the (possibly unchanged) code.
    """
    iterator = iter(chunks)
    buffer = ""
    # Phase 1: gather until the first non-blank content can be classified
    # (leading blank lines must not hide a fence; a possible fence needs
    # its full first line before we decide).
    for chunk in iterator:
        buffer += chunk
        stripped = buffer.lstrip()
        if not stripped:
            continue  # only whitespace so far; keep gathering
        if stripped.startswith("```") or not stripped.strip("`"):
            if "\n" in stripped:
                break
            continue
        break  # definitely not a fence
    buffer = buffer.lstrip()
    if buffer.startswith("```"):
        nl = buffer.find("\n")
        buffer = buffer[nl + 1:] if nl >= 0 else ""
    # (any leading blank lines are dropped; harmless for code completion)
    tail = buffer
    for chunk in iterator:
        tail += chunk
        if len(tail) > 3:
            yield tail[:-3]
            tail = tail[-3:]
    stripped = tail.rstrip()
    if stripped.endswith("```"):
        yield stripped[:-3]
    elif tail:
        yield tail


def _pipe_emit(out, obj):
    out.write(json.dumps(obj) + "\n")
    out.flush()


def run_pipe_mode(request, cfg, cli_provider, cli_model, out):
    """Serve one JSON request; stream JSON lines to `out`. Returns exit code."""
    try:
        specs, notes = resolve_route(
            cfg,
            request.get("provider") or cli_provider,
            request.get("model") or cli_model,
        )

        def stream_for(factory):
            if len(specs) == 1:
                return make_stream(specs[0], factory(specs[0]))
            return routed_stream(specs, factory, notes)

        mode = request.get("mode") or "pending"
        if mode == "complete":
            def complete_factory(spec):
                return build_complete_messages(
                    dict(spec, system_prompt=COMPLETE_SYSTEM_PROMPT), request
                )
            stream = strip_code_fences(stream_for(complete_factory))
        elif mode == "text":
            question = (request.get("text") or "").strip()
            if not question:
                raise UsageError("text/question is empty")
            turns = parse_turns(request.get("content") or "")
            stream = neutralize_stream(stream_for(
                lambda s: build_messages(turns, s, extra_user_text=question)))
        elif mode == "pending":
            turns = parse_turns(request.get("content") or "")
            if pending_question(turns) is None:
                raise UsageError(
                    "No unanswered Q: found in this file. "
                    "Add a line like 'Q: your question' first (in code files: '# Q: ...')."
                )
            stream = neutralize_stream(stream_for(
                lambda s: build_messages(turns, s)))
        else:
            raise UsageError(f"Unknown pipe mode {mode!r}")
        for chunk in stream:
            _pipe_emit(out, {"type": "delta", "text": chunk})
        _pipe_emit(out, {"type": "done"})
        return 0
    except UsageError as e:
        _pipe_emit(out, {"type": "error", "message": str(e)})
        return 1
    except BrokenPipeError:
        return 1  # consumer (editor) went away; nothing useful left to say
    except Exception as e:  # the extension host should never see a crash
        _pipe_emit(out, {"type": "error", "message": f"{type(e).__name__}: {e}"})
        return 1


# --------------------------------------------------------------------------
# writing answers back into the file
# --------------------------------------------------------------------------

def detect_newline(text):
    return "\r\n" if "\r\n" in text else "\n"


def separator(content, nl):
    """Newlines needed so the next block starts after a blank line."""
    if not content:
        return ""
    if content.endswith(nl + nl):
        return ""
    if content.endswith(nl):
        return nl
    return nl + nl


def _zwsp_guard(line):
    """Prefix a marker-looking line with U+200B (zero-width space) so it
    stays visible text but is no longer parsed as a Q:/A: marker. This
    stops model answers (or pasted selections) that contain lines like
    'Q: ...' from corrupting the conversation history on re-parse."""
    return ("\u200b" + line) if MARKER_RE.match(line) else line


def neutralize_marker_lines(text):
    return "\n".join(_zwsp_guard(line) for line in text.split("\n"))


def neutralize_stream(chunks):
    """Line-buffered version of neutralize_marker_lines for streams."""
    buffer = ""
    for chunk in chunks:
        buffer += chunk
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            yield _zwsp_guard(line) + "\n" if line else "\n"
    if buffer:
        yield _zwsp_guard(buffer)


def prefix_stream(chunks, comment_prefix):
    """Yield chunks with `comment_prefix` inserted at every line start
    after the first, so a multi-line answer stays valid commented code
    (e.g. every line of the answer in a .py file starts with '# ')."""
    if not comment_prefix:
        yield from chunks
        return
    buffer = ""
    at_line_start = False
    for chunk in chunks:
        if at_line_start and chunk:
            yield comment_prefix
            at_line_start = False
        buffer += chunk
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            yield line + "\n"
            at_line_start = True
            if buffer:
                yield comment_prefix
                at_line_start = False
    if buffer:
        yield buffer


def answer_into_file(path, head, chunk_factory, nl, comment_prefix=""):
    """Append head (e.g. blank line + 'A: '), stream the answer in
    (comment-prefixed per line when comment_prefix is given), then
    leave a fresh 'Q: ' scaffold for the next question."""
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(head)
        fh.flush()
        got_any = False

        def tracked():
            nonlocal got_any
            for piece in neutralize_stream(chunk_factory()):
                if piece.strip():  # whitespace-only replies don't count as answers
                    got_any = True
                yield piece

        try:
            for chunk in prefix_stream(tracked(), comment_prefix):
                fh.write(chunk)
                fh.flush()
            if not got_any:
                fh.write("(empty response from the model)")
        except Exception as e:
            # Record the failure in the file (any exception type, not
            # just UsageError) and leave the next-question scaffold so
            # the file stays reusable; then propagate.
            fh.write(f"{nl}{nl}{comment_prefix}(error: {e})")
            fh.write(f"{nl}{nl}{comment_prefix}Q: ")
            fh.flush()
            raise
        fh.write(f"{nl}{nl}{comment_prefix}Q: ")
        fh.flush()


# --------------------------------------------------------------------------
# zero-install watcher (--watch): no editor extension required.
# Polls folders (Desktop/Documents/Downloads by default, or watch= in
# config / dirs on the command line) for files whose contents changed
# and that contain an unanswered Q:. Works in every editor -- and in
# Notepad -- because it only cares about the file on disk, not the app.
# --------------------------------------------------------------------------

WATCH_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".cache", ".npm", ".tox", ".pytest_cache", ".mypy_cache", "target",
    "AppData", "$Recycle.Bin", "System Volume Information",
}
WATCH_MAX_BYTES = 2_000_000


def stream_factory(specs, notes=()):
    """(factory(spec) -> messages) -> chunk iterator, with routing."""
    def stream_for(factory):
        if len(specs) == 1:
            return make_stream(specs[0], factory(specs[0]))
        return routed_stream(specs, factory, notes)
    return stream_for


def answer_pending_file(path, stream_for):
    """Answer the pending Q: in `path` if there is one. Returns True if
    an answer was appended. UsageError/OSError propagate (answer_into_
    file records the error inside the file first, like the CLI path)."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            content = fh.read()
    except UnicodeDecodeError:
        # Legacy Windows editors (Notepad ANSI) may write cp1252; the
        # watcher should still answer rather than skip forever. We only
        # append, never rewrite existing bytes, so replacement chars in
        # the parsed copy cannot corrupt the user's file.
        with open(path, "rb") as fh:
            content = fh.read().decode("utf-8", "replace")
    nl = detect_newline(content)
    turns = parse_turns(content)
    pending = pending_turn(turns)
    if pending is None:
        return False
    cp = pending.get("prefix", "")
    head = separator(content, nl) + f"{cp}A: "
    answer_into_file(path, head,
                     lambda: stream_for(lambda s: build_messages(turns, s)), nl, cp)
    return True


def default_watch_roots(cfg, extra=()):
    """Folders the watcher monitors: explicit command-line dirs first,
    then watch= in config (comma-separated), else the usual user folders."""
    roots = []

    def add(candidate):
        candidate = os.path.expandvars(os.path.expanduser(str(candidate).strip()))
        if candidate and not os.path.isabs(candidate):
            # Relative watch= paths are relative to the config file's
            # folder (the pendrive), not wherever the watcher was launched.
            base = os.path.dirname(os.path.abspath(cfg["_config_path"])) if cfg.get("_config_path") else None
            if base:
                candidate = os.path.join(base, candidate)
        if candidate and os.path.isdir(candidate) and candidate not in roots:
            roots.append(candidate)

    for candidate in extra or ():
        add(candidate)
    for candidate in (cfg.get("watch") or "").split(","):
        add(candidate)
    if not roots:
        home = os.path.expanduser("~")
        for name in ("Desktop", "Documents", "Downloads"):
            add(os.path.join(home, name))
    return roots


def _iter_watch_file_sigs(roots):
    """Yield (path, signature) for candidate files under roots, one
    stat per file (scandir). Junk/hidden dirs pruned; dotfiles and
    editor temp files (~$..., .DS_Store) skipped; oversized skipped."""
    allowed = set(EXT_COMMENT_PREFIX) | {".txt", ".md", ".markdown", ".text", ".log", ""}
    for root in roots:
        stack = [root]
        while stack:
            dirpath = stack.pop()
            try:
                entries = list(os.scandir(dirpath))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if name not in WATCH_EXCLUDE_DIRS and not name.startswith("."):
                            stack.append(entry.path)
                        continue
                    if name.startswith(".") or name.startswith("~$"):
                        continue
                    if not entry.is_file():
                        continue
                    if os.path.splitext(name)[1].lower() not in allowed:
                        continue
                    st = entry.stat()
                    if st.st_size > WATCH_MAX_BYTES:
                        continue
                    yield entry.path, (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue


def iter_watch_files(roots):
    """Yield candidate text/code files under roots (junk dirs pruned)."""
    for path, _sig in _iter_watch_file_sigs(roots):
        yield path


def append_watch_log(path, message, max_bytes=1_000_000):
    """Append one line to the quiet-mode log, rotating once past max_bytes
    (a pendrive watcher can run for weeks; the log must not grow forever).
    Never raises: logging must not kill the watcher."""
    try:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".old")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(message + "\n")
    except OSError:
        pass


def _acquire_watch_lock(path, log, stale_after):
    """Single-instance guard: a second watcher racing the first would
    append duplicate answers. A fresh lock (heartbeat-refreshed by its
    owner) blocks; a stale lock (crashed owner) is taken over; an
    unwritable lock path (read-only stick) proceeds unlocked."""
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < stale_after:
            log("Another Pendrive AI watcher is already running; not starting a second one.")
            return False
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
        return True
    except OSError:
        log("watch: cannot write lock file; continuing without single-instance lock.")
        return True


def _release_watch_lock(path):
    try:
        with open(path, encoding="utf-8") as fh:
            if fh.read().strip() == str(os.getpid()):
                os.remove(path)
    except OSError:
        pass


def run_watch(cfg, stream_for, roots, interval=1.0, settle=0.8,
              stop_event=None, max_ticks=None, log=None, stop_file=None, lock_file=None):
    """Poll `roots` for saved files with an unanswered Q: and answer them.

    A changed file is only acted on once its signature has been stable
    for `settle` seconds (editors save in bursts; never read half-written
    files). Files present at startup are baselined, not answered -- only
    changes after startup trigger answers, and our own answers never
    retrigger (the appended A: leaves no pending Q:). Never dies because
    of one bad/locked/binary file. Ctrl+C (or stop_event) stops cleanly.
    Returns 0."""
    if log is None:
        def log(message):  # flush: the watcher console is the UI
            print(message, flush=True)
    lock_owned = False
    if lock_file:
        lock_owned = _acquire_watch_lock(lock_file, log, max(15.0, interval * 5))
        if not lock_owned:
            return 1
        if stop_file:
            try:
                os.remove(stop_file)  # stale stop signal from a previous, dead watcher
            except OSError:
                pass
    seen = {}
    for path, sig in _iter_watch_file_sigs(roots):
        seen[path] = sig
    log("Pendrive AI watcher running (zero-install mode). Watching:")
    for root in roots:
        log(f"  {root}")
    log("Type 'Q: ...' (in code: '# Q: ...') in any file there and save. Ctrl+C to stop.")
    settling = {}  # path -> (signature, first-seen monotonic time)
    tick = 0
    while stop_event is None or not stop_event.is_set():
        if stop_file and os.path.exists(stop_file):
            try:
                os.remove(stop_file)
            except OSError:
                pass
            log("Watcher stopped (stop file).")
            if lock_owned:
                _release_watch_lock(lock_file)
            return 0
        if lock_owned:
            try:
                os.utime(lock_file, None)  # heartbeat for the single-instance lock
            except OSError:
                pass
        tick += 1
        if max_ticks is not None and tick > max_ticks:
            break
        current = set()
        changed = []
        for path, sig in _iter_watch_file_sigs(roots):
            current.add(path)
            if seen.get(path) != sig:
                changed.append((path, sig))
        for path in list(seen):
            if path not in current:
                del seen[path]
                settling.pop(path, None)
        now = time.monotonic()
        for path, sig in changed:
            first = settling.get(path)
            if first is None or first[0] != sig:
                settling[path] = (sig, now)
                continue
            if now - first[1] < settle:
                continue
            del settling[path]
            seen[path] = sig
            try:
                if answer_pending_file(path, stream_for):
                    log(f"Answered: {path}")
            except Exception as e:  # one bad file must not kill the watcher
                log(f"watch: skipped {path}: {str(e).splitlines()[0] if str(e) else e}")
        if stop_event is not None:
            stop_event.wait(interval)
        else:
            time.sleep(interval)
    if lock_owned:
        _release_watch_lock(lock_file)
    return 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="chat.py",
        description="Answer the pending 'Q:' in a text file, in place.",
        epilog="Providers: openrouter | openai | anthropic | nvidia | ollama | demo",
    )
    parser.add_argument("file", nargs="?", help="chat .txt file to answer in")
    parser.add_argument("--text", metavar="QUESTION",
                        help="append this as a new Q: and answer it")
    parser.add_argument("--config", metavar="PATH", help="config file (default: config.txt beside chat.py)")
    parser.add_argument("--provider", help="override provider from config/env")
    parser.add_argument("--model", help="override model from config/env")
    parser.add_argument("--demo", action="store_true", help="offline fake answer (no key/network)")
    parser.add_argument("--if-pending", action="store_true",
                        help="exit 0 silently when there is no unanswered Q: (for editor file watchers)")
    parser.add_argument("--watch", nargs="*", metavar="DIR",
                        help="zero-install mode: monitor folders (default: Desktop/Documents/Downloads "
                             "or watch= in config) and answer any saved file with an unanswered Q:. "
                             "No editor extension needed. Ctrl+C to stop.")
    parser.add_argument("--quiet", action="store_true",
                        help="with --watch: no console output; log to .watch.log beside chat.py "
                             "instead (background mode; stop with stop-watch.bat / Task Manager)")
    parser.add_argument("--pipe", action="store_true",
                        help="editor mode: read one JSON request from stdin, stream JSON lines to stdout")
    parser.add_argument("--version", action="version", version=f"pendrive-ai-chat {VERSION}")
    args = parser.parse_args(argv)

    # pythonw (windowless) runs have no stdout/stderr; give prints somewhere safe.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

    try:
        cfg = load_config(args.config)
    except Exception as e:  # unreadable config file etc.
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.demo:
        cfg["provider"] = "demo"

    # --- pipe mode (VSCode extension): JSON in on stdin, JSONL out --------
    if args.pipe:
        try:
            request = json.loads(sys.stdin.read())
        except json.JSONDecodeError as e:
            _pipe_emit(sys.stdout, {"type": "error", "message": f"bad JSON request: {e}"})
            return 1
        return run_pipe_mode(request, cfg, args.provider, args.model, sys.stdout)

    try:
        specs, route_notes = resolve_route(cfg, args.provider, args.model)
    except UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    spec = specs[0]  # for labels; routed_stream marks the actual winner via spec["used"]
    for note in route_notes:
        print(f"warning: {note}", file=sys.stderr)

    stream_for = stream_factory(specs, route_notes)

    def used_label():
        used = next((s for s in specs if s.get("used")), spec)
        suffix = f" (route of {len(specs)}, first success)" if len(specs) > 1 else ""
        return f"{spec_label(used)}{suffix}"

    # --- mode 0: --watch (zero-install filesystem watcher) ----------------
    if args.watch is not None:
        watch_dirs = list(args.watch) + ([args.file] if args.file else [])
        roots = default_watch_roots(cfg, watch_dirs)
        if not roots:
            print("error: --watch found no folders to watch. "
                  "Pass folders or set watch= in config.txt.", file=sys.stderr)
            return 1
        try:
            interval = float(cfg.get("watch_interval") or 1.0)
        except ValueError:
            interval = 1.0
        interval = min(max(interval, 0.3), 10.0)
        watch_log = None
        base = os.path.dirname(os.path.abspath(__file__))
        stop_file = os.path.join(base, ".watch-stop")  # honoured in every watch mode
        if args.quiet:
            log_path = os.path.join(base, ".watch.log")

            def watch_log(message):
                append_watch_log(log_path, message)
        lock_file = os.path.join(base, ".watch.lock")
        try:
            return run_watch(cfg, stream_for, roots, interval=interval,
                             log=watch_log, stop_file=stop_file, lock_file=lock_file)
        except KeyboardInterrupt:
            print("\nWatcher stopped.")
            return 0

    # --- mode 1: --text QUESTION [FILE] -----------------------------------
    if args.text is not None:
        if not args.text.strip():
            print("error: --text is empty", file=sys.stderr)
            return 1
        if args.file:
            content = ""
            if os.path.isfile(args.file):
                try:
                    with open(args.file, encoding="utf-8-sig") as fh:
                        content = fh.read()
                except (OSError, UnicodeDecodeError) as e:
                    print(f"error: cannot read {args.file}: {e}", file=sys.stderr)
                    return 1
            nl = detect_newline(content)
            turns = parse_turns(content)
            qtext = neutralize_marker_lines(args.text.strip())
            cp = comment_prefix_for(args.file, turns)
            head = (
                separator(content, nl)
                + f"{cp}Q: {qtext}{nl}{nl}{cp}A: "
            )
            try:
                answer_into_file(args.file, head,
                                 lambda: stream_for(lambda s: build_messages(turns, s, extra_user_text=qtext)),
                                 nl, cp)
            except UsageError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            except OSError as e:
                print(f"error: cannot write {args.file}: {e}", file=sys.stderr)
                return 1
            print(f"Answered in {args.file} via {used_label()}")
            return 0
        try:
            for chunk in stream_for(lambda s: build_messages([], s, extra_user_text=args.text.strip())):
                sys.stdout.write(chunk)
                sys.stdout.flush()
        except UsageError as e:
            print(f"\nerror: {e}", file=sys.stderr)
            return 1
        print()
        return 0

    # --- mode 2: answer pending Q: in FILE --------------------------------
    if not args.file:
        parser.print_help(sys.stderr)
        return 2
    if not os.path.isfile(args.file):
        print(f"error: file not found: {args.file}", file=sys.stderr)
        return 1
    try:
        with open(args.file, encoding="utf-8-sig") as fh:
            content = fh.read()
    except (OSError, UnicodeDecodeError) as e:
        print(f"error: cannot read {args.file}: {e}", file=sys.stderr)
        return 1
    nl = detect_newline(content)
    turns = parse_turns(content)
    pending = pending_turn(turns)
    if pending is None:
        if args.if_pending:
            return 0  # watcher mode: nothing to do is success, stay silent
        if not turns:
            print(
                "error: no 'Q:' question found in this file.\n"
                "Add a line like:  Q: What is the capital of Nepal?",
                file=sys.stderr,
            )
        else:
            print(
                "error: nothing to answer - the last Q: already has an A:.\n"
                "Type your next question after the trailing 'Q: ' and run again.",
                file=sys.stderr,
            )
        return 1
    cp = pending.get("prefix", "")
    head = separator(content, nl) + f"{cp}A: "
    try:
        answer_into_file(args.file, head,
                         lambda: stream_for(lambda s: build_messages(turns, s)), nl, cp)
    except UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: cannot write {args.file}: {e}", file=sys.stderr)
        return 1
    print(f"Answered in {args.file} via {used_label()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
