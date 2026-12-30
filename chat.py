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
import http.client
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request

VERSION = "1.0.0"

# Keep requests bounded even when a user points the tool at a huge file or
# an editor sends an accidentally enormous completion request.  These are
# character limits (not token limits), and are deliberately conservative so
# a single oversized turn never becomes an opaque provider HTTP 400.
MAX_HISTORY_CHARS = 120_000
MAX_PIPE_REQUEST_CHARS = 4_000_000
MAX_FILE_BYTES = 20_000_000
MAX_LEADING_WHITESPACE_CHARS = 4_096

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


def _string(value, default=""):
    """Return a string for config/JSON values without leaking AttributeError."""
    if value is None:
        return default
    return value if isinstance(value, str) else str(value)


def _is_placeholder_key(value):
    """True for the template values shipped in config.example.txt.

    Real provider keys are intentionally not guessed at by prefix: doing so
    would reject valid keys.  Only unmistakable documentation placeholders
    are rejected, with an actionable error instead of a remote 401.
    """
    value = _string(value).strip().lower()
    if not value:
        return False
    markers = (
        "paste", "your_api_key", "your api key", "your_key_here",
        "api_key_here", "key_here", "change_me", "changeme",
        "placeholder", "<your", "tbd", "xxxtest", "xxxxxxxx",
    )
    return any(marker in value for marker in markers)


def _validate_api_key(value, label="API key"):
    value = _string(value).strip()
    if _is_placeholder_key(value):
        raise UsageError(
            f"{label} is still a placeholder from config.example.txt. "
            "Replace it with a real key (or leave the line commented out)."
        )
    return value


def _expand_path(path):
    return os.path.abspath(os.path.expanduser(os.path.expandvars(_string(path))))


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def parse_config_text(text):
    """Parse simple ``key=value`` lines with optional quoted values.

    A comment may follow a quoted value too (``api_key="abc" # key``).
    Unknown non-assignment lines are ignored for backwards compatibility
    with hand-written config files; malformed assignments simply cannot
    accidentally become provider settings.
    """
    cfg = {}
    for raw in _string(text).splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().lower()
        if not key:
            continue
        value = value.strip()
        # Find the closing quote, allowing a trailing comment/whitespace.
        if value and value[0] in "\"'":
            quote = value[0]
            end = value.find(quote, 1)
            if end >= 0:
                value = value[1:end]
            elif len(value) >= 2 and value[-1] == quote:
                value = value[1:-1]
        else:
            # An unquoted inline comment starts at whitespace + '#'.  '#'
            # inside an API key/model is retained when not preceded by space.
            hash_idx = value.find(" #")
            if hash_idx != -1:
                value = value[:hash_idx].rstrip()
        cfg[key] = value
    return cfg


def find_config_file(explicit=None):
    """Locate config.txt: explicit arg -> $AI_CONFIG -> next to this
    script (i.e. the pendrive root) -> ./config.txt.

    This function only locates existing files.  ``load_config`` adds strict
    errors for explicitly named paths, so a typo cannot silently select a
    different provider configuration.
    """
    candidates = []
    if explicit:
        candidates.append(_expand_path(explicit))
    if os.environ.get("AI_CONFIG"):
        candidates.append(_expand_path(os.environ["AI_CONFIG"]))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.txt"))
    candidates.append(os.path.join(os.getcwd(), "config.txt"))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def load_config(explicit=None):
    explicit_path = explicit or os.environ.get("AI_CONFIG")
    if explicit_path and not os.path.isfile(_expand_path(explicit_path)):
        raise UsageError(f"Configuration file not found: {_expand_path(explicit_path)}")
    path = find_config_file(explicit)
    cfg = {}
    if path:
        try:
            content, _file_encoding = read_text_file(path)
            cfg = parse_config_text(content)
        except UsageError as e:
            raise UsageError(f"Cannot read configuration file {path}: {e}") from e
        except (OSError, UnicodeError) as e:
            raise UsageError(f"Cannot read configuration file {path}: {e}") from e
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
    """Merge config + env into a concrete, validated provider description."""
    name = _string(cli_provider or cfg.get("provider") or "openrouter").strip().lower()
    name = PROVIDER_ALIASES.get(name, name)
    if name not in PROVIDERS:
        known = ", ".join(sorted(PROVIDERS))
        raise UsageError(f"Unknown provider {name!r}. Known providers: {known}.")
    spec = dict(PROVIDERS[name])
    spec["name"] = name

    # API key: generic config/env first, then the provider-specific config
    # key.  The latter is important for the documented single-key legacy
    # setup (provider=openrouter + openrouter_key=...), not just multi-account
    # routes.  Route expansion passes an explicit key in ``api_key``.
    shared_key = _string(cfg.get("api_key")).strip()
    specific_key = _string(cfg.get(f"{name}_key")).strip()
    plural_key = ""
    for part in _string(cfg.get(f"{name}_keys")).split(","):
        if part.strip():
            plural_key = part.strip()
            break
    env_key = os.environ.get(spec.get("env_key"), "").strip() if spec.get("env_key") else ""
    candidates = [shared_key, specific_key, plural_key, env_key]
    if cfg.get("_explicit_api_key"):
        # A route/account key is an explicit choice: never replace a bad key
        # with a different account's key during failover.
        api_key = shared_key
    else:
        # Prefer the first usable key, so a stale shared placeholder cannot
        # hide a valid provider-specific key or environment override.
        api_key = next(
            (value for value in candidates if value and not _is_placeholder_key(value)),
            "",
        )
        if not api_key:
            api_key = next((value for value in candidates if value), "")
    if name in ("demo", "ollama"):
        # These providers never require a key; in particular --demo must work
        # with an untouched config.example.txt full of placeholders.
        spec["api_key"] = ""
    else:
        spec["api_key"] = _validate_api_key(api_key, f"{spec['label']} API key")

    spec["model"] = _string(cli_model or cfg.get("model") or spec["model"]).strip()
    if not spec["model"]:
        raise UsageError(f"Model for {spec['label']} is empty.")
    spec["base_url"] = _string(cfg.get("base_url") or spec["base_url"]).strip().rstrip("/")
    if spec["base_url"] and not re.match(r"^https?://", spec["base_url"], re.IGNORECASE):
        raise UsageError(f"base_url must start with http:// or https://: {spec['base_url']!r}")
    spec["system_prompt"] = _string(cfg.get("system_prompt") or DEFAULT_SYSTEM_PROMPT)

    try:
        temp = float(cfg.get("temperature", "0.7"))
        max_temp = 1.0 if name == "anthropic" else 2.0
        spec["temperature"] = min(max(temp, 0.0), max_temp) if math.isfinite(temp) else 0.7
    except (TypeError, ValueError):
        spec["temperature"] = 0.7
    try:
        parsed_tokens = int(cfg.get("max_tokens")) if cfg.get("max_tokens") else None
        spec["max_tokens"] = parsed_tokens if parsed_tokens and parsed_tokens > 0 else None
    except (TypeError, ValueError, OverflowError):
        spec["max_tokens"] = None
    try:
        parsed_turns = int(cfg.get("max_turns", "20"))
        spec["max_turns"] = parsed_turns if parsed_turns >= 0 else 20
    except (TypeError, ValueError, OverflowError):
        spec["max_turns"] = 20
    try:
        parsed_timeout = float(cfg.get("timeout") or 300)
        spec["timeout"] = parsed_timeout if math.isfinite(parsed_timeout) and parsed_timeout >= 1 else 300
    except (TypeError, ValueError, OverflowError):
        spec["timeout"] = 300

    # Optional direct-answer mode for the cloud APIs used by the fast route.
    # Keep this opt-in: older configs and the default free chain are unchanged.
    reasoning = _string(cfg.get("reasoning")).strip().lower()
    reasoning = {
        "off": "none", "false": "none", "0": "none",
        "on": "on", "true": "on", "yes": "on", "1": "on",
    }.get(reasoning, reasoning)
    if reasoning and reasoning not in ("none", "on", "low", "minimal", "medium", "high", "xhigh", "max"):
        raise UsageError("reasoning must be off/none, on, or an effort: low, minimal, medium, high, xhigh, max")
    if reasoning and name not in ("openrouter", "nvidia"):
        raise UsageError("reasoning= is only supported for OpenRouter and NVIDIA NIM")
    if name == "nvidia" and reasoning not in ("", "none", "on"):
        raise UsageError("NVIDIA NIM supports reasoning=off/none or on; use an OpenRouter model for effort levels")
    spec["reasoning"] = reasoning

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
    models = payload.get("data")
    if not isinstance(models, list):
        return ids
    for model in models:
        if not isinstance(model, dict):
            continue
        mid = str(model.get("id") or "")
        if not mid.endswith(":free"):
            continue
        if any(bad in mid.lower() for bad in banned):
            continue
        try:
            context_length = float(model.get("context_length") or 0)
        except (TypeError, ValueError, OverflowError):
            context_length = 0
        if not math.isfinite(context_length) or context_length < 16000:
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
        if not math.isfinite(ts) or ts < 0 or not isinstance(data.get("ids"), list):
            return None
        ids = [x.strip() for x in data["ids"] if isinstance(x, str) and x.strip()]
        return (ts, list(dict.fromkeys(ids))) if ids else None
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
    if cached and 0 <= now - cached[0] < FREE_CACHE_TTL:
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
        value = _string(value).strip()
        if value and value not in keys:
            keys.append(value)

    add(cfg.get(f"{name}_key"))
    for part in _string(cfg.get(f"{name}_keys")).split(","):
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
    """Resolve an ordered, non-empty list of provider specs.

    Explicit CLI/provider-request overrides take precedence over ``route=``.
    Otherwise ``route=`` and ``provider=free`` expand to a fallback chain;
    the legacy single-provider form also supports one or many per-provider
    keys without losing the key to the generic ``api_key`` setting.
    """
    notes = []
    try:
        timeout_value = float(cfg.get("timeout") or 0)
        timeout_set = math.isfinite(timeout_value) and timeout_value > 0
    except (TypeError, ValueError, OverflowError):
        timeout_set = False
    raw_route = _string(cfg.get("route")).strip()
    provider_override = bool(_string(cli_provider).strip())
    eff = _string(cli_provider or cfg.get("provider") or "").strip().lower()
    eff = PROVIDER_ALIASES.get(eff, eff)
    entries = None
    # A command-line/provider-request override is deliberately stronger than
    # a configured route.  This also makes --demo work with any config file.
    if not provider_override and raw_route:
        entries = parse_route_value(raw_route)
    elif not provider_override and eff == "free":
        entries = list(FREE_ROUTE)
        if _cfg_bool(cfg.get("auto_free")):
            discovered = discover_openrouter_free(cfg)
            if discovered:
                entries = [("openrouter", m) for m in discovered] + entries
    if not entries:
        legacy_name = PROVIDER_ALIASES.get(eff, eff) or "openrouter"
        legacy_keys = provider_keys(cfg, legacy_name) if legacy_name in PROVIDERS else []
        if legacy_name in ("demo", "ollama"):
            legacy_keys = []
        if legacy_keys:
            specs = []
            for idx, key in enumerate(legacy_keys):
                sub = dict(cfg)
                sub["api_key"] = key
                sub["_explicit_api_key"] = True
                try:
                    spec = resolve_provider(sub, legacy_name, cli_model)
                except UsageError as e:
                    if len(legacy_keys) == 1:
                        raise
                    notes.append(f"{legacy_name} account {idx + 1} skipped ({str(e).splitlines()[0]})")
                    continue
                if len(legacy_keys) > 1:
                    spec["account"] = idx + 1
                specs.append(spec)
            if not specs:
                raise UsageError("No usable API key for " + legacy_name + ".\n" +
                                 "\n".join(f"  - {n}" for n in notes))
            if not timeout_set and len(specs) > 1:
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
        # Each route entry is tried against every configured account.  A
        # shared api_key is only used for a single-entry route, never sent to
        # a different provider in a multi-provider chain.
        if name in ("demo", "ollama"):
            keys = [""]
        else:
            keys = provider_keys(cfg, name)
            if not keys and len(uniq) == 1:
                shared = _string(cfg.get("api_key")).strip()
                if shared:
                    keys = [shared]
            if not keys:
                notes.append(
                    f"route: {name}:{model or 'default model'} skipped "
                    f"(No API key found for {PROVIDERS[name]['label']}. Set "
                    f"{name}_key=/ {name}_keys= in config.txt or the "
                    f"{PROVIDERS[name].get('env_key')} environment variable.)"
                )
                continue
        for idx, key in enumerate(keys):
            sub = dict(cfg)
            sub["api_key"] = key
            sub["_explicit_api_key"] = True
            try:
                # cli_model is an explicit override; otherwise a route's
                # model (or the configured default for a bare provider) wins.
                effective_model = cli_model if _string(cli_model).strip() else model
                spec = resolve_provider(sub, name, effective_model)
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
        dedupe_key = (spec["name"], spec["model"], spec.get("api_key") or "", spec["base_url"])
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
        held_chars = 0
        try:
            for chunk in make_stream(spec, messages_factory(spec)):
                chunk = _string(chunk)
                if not produced and not chunk:
                    continue
                if not produced:
                    held.append(chunk)
                    if chunk.strip():
                        produced = True
                        yield from held
                        held = []
                    else:
                        held_chars += len(chunk)
                        if held_chars > MAX_LEADING_WHITESPACE_CHARS:
                            raise UsageError("response contains only whitespace")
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

def _strip_comment_continuation(line, prefix):
    """Remove the protocol comment token from a continuation line."""
    if not prefix:
        return line
    token = prefix.strip()
    stripped = line.lstrip()
    if not token or not stripped.startswith(token):
        return line
    rest = stripped[len(token):]
    if rest.startswith(" "):
        rest = rest[1:]
    return rest


def _html_comment_body(line):
    """Return inner text and whether an HTML comment line is closed.

    Anything after the first closing delimiter is document markup, not
    conversation text, even when it shares the comment's line.
    """
    stripped = line.strip()
    if not stripped.startswith("<!--"):
        return None
    body = stripped[4:]
    end = body.find("-->")
    closed = end >= 0
    if closed:
        body = body[:end]
    if body.startswith(" "):
        body = body[1:]
    return body, closed


def parse_turns(text):
    """Split file text into user/assistant turns.

    Besides bare and line-comment markers, HTML/XML files may use complete
    comments (``<!-- Q: ... -->``).  In that format only comment lines are
    protocol content; ordinary markup after a closed Q:/A: comment is not
    accidentally sent as part of the question or answer.
    """
    turns = []
    current = None
    for line in _string(text).splitlines():
        m = MARKER_RE.match(line)
        if m:
            marker = m.group(2).lower()
            role = "user" if marker in USER_MARKERS else "assistant"
            prefix = (m.group(1) + " ") if m.group(1) else ""
            body = _marker_body(m)
            html_closed = bool(prefix.strip() == "<!--" and "-->" in m.group(3))
            current = {
                "role": role, "prefix": prefix, "lines": [body],
                "html": prefix.strip() == "<!--", "html_closed": html_closed,
            }
            turns.append(current)
            continue
        if current is None:
            continue
        if current.get("html"):
            comment = _html_comment_body(line)
            if comment is not None:
                body, closed = comment
                current["lines"].append(body)
                current["html_closed"] = closed
            elif not current.get("html_closed"):
                # Backwards compatibility with the old unclosed HTML form.
                current["lines"].append(line)
            # Raw HTML/markup after a properly closed comment is document
            # content, not conversation history.
            continue
        current["lines"].append(_strip_comment_continuation(line, current.get("prefix", "")))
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
    ".py": "# ", ".pyw": "# ", ".pyi": "# ", ".sh": "# ", ".bash": "# ",
    ".zsh": "# ", ".fish": "# ", ".ksh": "# ", ".ps1": "# ",
    ".psm1": "# ", ".psd1": "# ", ".rb": "# ", ".pl": "# ", ".pm": "# ",
    ".r": "# ", ".yaml": "# ", ".yml": "# ", ".toml": "# ", ".ini": "# ",
    ".cfg": "# ", ".tf": "# ", ".dockerfile": "# ",
    ".js": "// ", ".mjs": "// ", ".cjs": "// ", ".ts": "// ", ".tsx": "// ",
    ".jsx": "// ", ".java": "// ", ".c": "// ", ".cc": "// ", ".cxx": "// ",
    ".h": "// ", ".hh": "// ", ".hpp": "// ", ".hxx": "// ", ".cpp": "// ",
    ".cs": "// ", ".go": "// ",
    ".rs": "// ", ".php": "// ", ".swift": "// ", ".kt": "// ", ".scala": "// ",
    ".dart": "// ", ".groovy": "// ", ".elm": "-- ",
    ".sql": "-- ", ".lua": "-- ", ".hs": "-- ",
    ".html": "<!-- ", ".htm": "<!-- ", ".xhtml": "<!-- ", ".xml": "<!-- ",
}


def comment_suffix_for(prefix):
    """HTML/XML comments need a closing delimiter on every comment line."""
    return " -->" if _string(prefix).strip() == "<!--" else ""


def _safe_comment_text(value):
    """Keep model/user text from closing or invalidating an HTML comment.

    Replace each maximal run of two or more hyphens, rather than just the
    first pair: replacing only non-overlapping pairs can leave ``--`` behind
    in inputs such as ``---`` or ``---->``.
    """
    return re.sub(r"-{2,}", "- -", _string(value))


def complete_marker(prefix, marker, value=""):
    """Format a complete Q:/A: marker, including HTML comment closure."""
    suffix = comment_suffix_for(prefix)
    if suffix:
        value = _safe_comment_text(value)
    return f"{prefix}{marker}: {value}{suffix}"


def opening_answer_marker(prefix):
    """Format the opening A: marker; its answer closes on the first line.

    For HTML this deliberately remains open until ``prefix_stream`` writes
    the first answer line, rather than producing an empty closed comment.
    """
    return f"{prefix}A: "


def question_marker(prefix, text, nl="\n"):
    """Format a possibly multi-line Q: block without leaking raw code lines."""
    lines = _normalize_newlines(text).split("\n")
    first = complete_marker(prefix, "Q", lines[0])
    if len(lines) == 1:
        return first
    return first + nl + _format_block("\n".join(lines[1:]), prefix, nl)


def _marker_body(match):
    body = match.group(3)
    if match.group(1) == "<!--":
        # Accept both the old unclosed form and proper HTML comments.  A
        # closing delimiter ends the protocol body; trailing markup is ignored.
        body = body.split("-->", 1)[0].rstrip()
    return body


def default_comment_prefix(path):
    """Return the conventional line-comment prefix for a code filename."""
    path = _string(path)
    ext = os.path.splitext(path)[1].lower()
    if ext:
        return EXT_COMMENT_PREFIX.get(ext, "")
    basename = os.path.basename(path).lower()
    if basename in {"dockerfile", "containerfile", "makefile", "gnumakefile"}:
        return "# "
    return ""


def comment_prefix_for(path, turns):
    """Comment prefix ('# ', '// ', ...) for answers appended to `path`:
    reuse the style of the file's existing markers when present."""
    for turn in reversed(turns):
        if turn.get("prefix"):
            return turn["prefix"]
    return default_comment_prefix(path)


def pending_comment_prefix(path, turns, pending):
    """Return the pending marker's style, rejecting unsafe bare code markers.

    Code files must use a comment for the question itself.  Silently adding
    only a commented answer would leave the original bare marker as source
    code (and can even execute it), so ask the user to correct the marker.
    Text, Markdown, and extensionless text files intentionally keep the bare
    protocol; known code filenames require a comment style.
    """
    if pending.get("prefix"):
        return pending["prefix"]
    prefix = default_comment_prefix(path)
    if prefix:
        hint = prefix.strip()
        raise UsageError(
            f"Use '{hint} Q: ...' for the question in this code file; "
            "a bare Q: is only valid in text/Markdown files."
        )
    return ""


def _truncate_history_text(text, limit=MAX_HISTORY_CHARS):
    """Bound one turn while retaining both ends and an explicit marker."""
    text = _string(text)
    if len(text) <= limit:
        return text
    marker = "\n\n[... truncated to fit the context limit ...]"
    if limit <= len(marker):
        return text[:limit]
    remaining = limit - len(marker)
    head = remaining // 2
    tail = remaining - head
    return text[:head] + marker + (text[-tail:] if tail else "")


def build_messages(turns, spec, extra_user_text=None):
    """Turn list -> bounded provider messages.

    Old turns are dropped first, then a single oversized turn is truncated
    with an explicit marker.  Thus even ``max_turns=0`` and a multi-megabyte
    question cannot produce an accidentally oversized API request.
    """
    history = list(turns)
    if extra_user_text is not None:
        history.append({"role": "user", "text": _string(extra_user_text)})
    if spec["max_turns"] and len(history) > spec["max_turns"]:
        history = history[-spec["max_turns"]:]
    while len(history) > 1 and sum(len(_string(t.get("text"))) for t in history) > MAX_HISTORY_CHARS:
        history = history[1:]
    while history and history[0].get("role") == "assistant":
        history = history[1:]  # chat APIs require the first message to be a user turn
    messages = []
    for turn in history:
        text = _truncate_history_text(turn.get("text"), MAX_HISTORY_CHARS)
        if messages and messages[-1]["role"] == turn.get("role"):
            messages[-1]["content"] += "\n\n" + text
        else:
            messages.append({"role": turn.get("role"), "content": text})
    # Merging same-role turns can add separators; enforce the bound once
    # more without dropping the most recent user turn.
    for message in messages:
        message["content"] = _truncate_history_text(message["content"], MAX_HISTORY_CHARS)
    return messages

def build_openai_payload(spec, messages, stream):
    payload = {
        "model": spec["model"],
        "messages": [{"role": "system", "content": spec["system_prompt"]}] + messages,
        "temperature": spec["temperature"],
        "stream": stream,
        **({"max_tokens": spec["max_tokens"]} if spec["max_tokens"] else {}),
    }
    reasoning = spec.get("reasoning", "")
    if not reasoning:
        return payload
    if spec["name"] == "nvidia":
        # NVIDIA NIM uses its chat template rather than OpenRouter's
        # normalized reasoning object.  The sample API documents this switch.
        payload["chat_template_kwargs"] = {"enable_thinking": reasoning == "on"}
    elif reasoning == "on":
        payload["reasoning"] = {"enabled": True}
    else:
        payload["reasoning"] = {"effort": reasoning}
    return payload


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
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json"}
    headers.update(extra_headers)
    body = json.dumps(payload).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        return urllib.request.urlopen(req, timeout=spec.get("timeout", 300))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500].strip()
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict) and parsed.get("error"):
                error = parsed["error"]
                detail = error.get("message", detail) if isinstance(error, dict) else str(error)
        except (json.JSONDecodeError, AttributeError):
            pass
        raise UsageError(f"{spec['label']} returned HTTP {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise UsageError(
            f"Could not reach {spec['label']} at {url} ({e.reason}). "
            "Check your internet connection / base_url."
        ) from e
    except (TimeoutError, OSError, http.client.HTTPException, ValueError) as e:
        reason = "timed out" if isinstance(e, TimeoutError) else (str(e) or type(e).__name__)
        raise UsageError(
            f"Could not reach {spec['label']} at {url} ({reason}). "
            "Check your internet connection / base_url."
        ) from e


def _content_to_text(value):
    """Coerce string/part-list/dict provider content to plain text."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("text", "content"):
            if key in value:
                return _content_to_text(value[key])
        return ""
    if isinstance(value, list):
        parts = []
        for part in value:
            if isinstance(part, dict):
                parts.append(_content_to_text(part))
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


_DONE_EVENT = object()
_INCOMPLETE_JSON = object()


def _iter_response_lines(resp):
    """Yield decoded LF, CRLF, or CR lines across arbitrary transport chunks."""
    buffer = b""
    first_line = True

    def decode(line):
        nonlocal first_line
        text = line.decode("utf-8", "replace")
        if first_line:
            text = text.lstrip("\ufeff")
            first_line = False
        return text

    for raw in resp:
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        buffer += bytes(raw)
        start = 0
        index = 0
        while index < len(buffer):
            byte = buffer[index]
            if byte not in (10, 13):  # LF / CR
                index += 1
                continue
            if byte == 13 and index + 1 == len(buffer):
                # Wait for the next chunk to distinguish CR from CRLF.
                break
            line = buffer[start:index]
            if byte == 13 and buffer[index + 1] == 10:
                index += 1
            yield decode(line)
            index += 1
            start = index
        buffer = buffer[start:]
    if buffer:
        if buffer.endswith(b"\r"):
            buffer = buffer[:-1]
        if buffer:
            yield decode(buffer)

def _json_could_be_incomplete(text):
    """Whether more SSE data lines could complete this JSON value."""
    text = text.lstrip()
    if not text.startswith(("{", "[")):
        return False
    stack = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            if stack:
                stack.pop()
    return bool(stack or in_string)


def _provider_error(label, error):
    if isinstance(error, dict):
        message = error.get("message") or error.get("error") or error.get("type") or str(error)
        code = error.get("code") or error.get("status")
        if code is not None and str(code).isdigit():
            message = f"HTTP {code}: {message}"
    else:
        message = str(error)
    return UsageError(f"{label} returned an error: {message}")


def _iter_provider_events(resp, label):
    """Parse both SSE and a complete/non-streaming JSON response.

    SSE data may be split over multiple ``data:`` lines.  Valid JSON is
    emitted as soon as it is complete; malformed events are reported rather
    than silently turning into a misleading empty answer.
    """
    pending = []
    raw_json = ""

    def parse_pending(require=False):
        nonlocal pending
        if not pending:
            return _INCOMPLETE_JSON
        payload = "\n".join(pending)
        if payload.strip() == "[DONE]":
            pending = []
            return _DONE_EVENT
        try:
            event = json.loads(payload)
        except json.JSONDecodeError as e:
            if require:
                pending = []
                excerpt = payload[:240].replace("\n", " ")
                raise UsageError(f"{label} returned malformed SSE data: {excerpt} ({e})") from e
            return _INCOMPLETE_JSON
        pending = []
        return event

    for line in _iter_response_lines(resp):
        stripped = line.strip()
        if not stripped:
            if pending:
                event = parse_pending(require=True)
                if event is _DONE_EVENT:
                    return
                yield event
            continue
        if stripped.startswith("data:"):
            payload = stripped[5:].strip()
            if raw_json.strip():
                try:
                    event = json.loads(raw_json)
                except json.JSONDecodeError as e:
                    raise UsageError(f"{label} returned malformed JSON: {e}") from e
                raw_json = ""
                yield event
            if pending and not _json_could_be_incomplete("\n".join(pending)):
                event = parse_pending(require=True)
                if event is _DONE_EVENT:
                    return
                yield event
            if not payload:
                continue
            pending.append(payload)
            event = parse_pending(require=False)
            if event is not _INCOMPLETE_JSON:
                if event is _DONE_EVENT:
                    return
                yield event
            continue
        if pending:
            event = parse_pending(require=True)
            if event is _DONE_EVENT:
                return
            yield event
        if stripped.startswith(("event:", "id:", "retry:", ":")):
            continue
        raw_json = (raw_json + "\n" if raw_json else "") + line
        try:
            event = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        raw_json = ""
        yield event
    if pending:
        event = parse_pending(require=True)
        if event is _DONE_EVENT:
            return
        yield event
    if raw_json.strip():
        try:
            event = json.loads(raw_json)
        except json.JSONDecodeError as e:
            raise UsageError(f"{label} returned malformed JSON: {e}") from e
        yield event


def _response_events(resp, spec):
    try:
        yield from _iter_provider_events(resp, spec["label"])
    except UsageError:
        raise
    except (OSError, http.client.HTTPException) as e:
        reason = "timed out" if isinstance(e, TimeoutError) else (str(e) or type(e).__name__)
        raise UsageError(f"Could not reach {spec['label']} ({reason})") from e


def stream_openai_compat(spec, messages):
    """Yield text chunks from an OpenAI-compatible chat-completions API."""
    url = spec["base_url"] + "/chat/completions"
    headers = {}
    if spec.get("api_key"):
        headers["Authorization"] = f"Bearer {spec['api_key']}"
    if spec["name"] == "openrouter":
        headers["X-Title"] = "Pendrive AI Chat"
    resp = _request(spec, url, build_openai_payload(spec, messages, True), headers)
    with resp:
        for event in _response_events(resp, spec):
            if event is None:
                continue
            if not isinstance(event, dict):
                raise UsageError(f"{spec['label']} returned a non-object JSON event")
            if event.get("error"):
                raise _provider_error(spec["label"], event["error"])
            choices = event.get("choices")
            if choices is None:
                continue
            if not isinstance(choices, list):
                raise UsageError(f"{spec['label']} returned invalid choices")
            if not choices:
                continue
            choice = choices[0]
            if not isinstance(choice, dict):
                raise UsageError(f"{spec['label']} returned an invalid choice")
            delta = choice.get("delta")
            message = choice.get("message")
            if isinstance(delta, dict):
                content = delta.get("content")
            elif isinstance(message, dict):
                content = message.get("content")
            else:
                content = None
            text = _content_to_text(content)
            if text:
                yield text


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
        for event in _response_events(resp, spec):
            if event is None:
                continue
            if not isinstance(event, dict):
                raise UsageError(f"{spec['label']} returned a non-object JSON event")
            if event.get("error") or event.get("type") == "error":
                raise _provider_error(spec["label"], event.get("error") or event)
            event_type = event.get("type")
            if event_type == "message_stop":
                return
            if event_type == "content_block_delta":
                delta = event.get("delta") or {}
                if not isinstance(delta, dict):
                    raise UsageError(f"{spec['label']} returned an invalid content delta")
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield _string(delta["text"])
                continue
            if event_type == "content_block_start":
                block = event.get("content_block") or {}
                if isinstance(block, dict) and block.get("type") == "text":
                    text = _content_to_text(block.get("text"))
                    if text:
                        yield text
                continue
            # A server that ignored stream=true returns one complete Message.
            if "content" in event:
                text = _content_to_text(event.get("content"))
                if text:
                    yield text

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
    """Code-completion request -> bounded messages (instruction + context)."""
    if not isinstance(request, dict):
        raise UsageError("Completion request must be a JSON object.")

    def field(name, default=""):
        value = request.get(name)
        if value is None:
            return default
        if not isinstance(value, str):
            raise UsageError(f"Completion field {name!r} must be a string.")
        return value

    def clip(value, limit, keep_end=False):
        if len(value) <= limit:
            return value
        if keep_end:
            return value[-limit:]
        return value[:limit]

    instruction = field("instruction").strip() or "Complete the code."
    instruction = clip(instruction, 4000)
    before = clip(field("codeBefore"), 8000, keep_end=True)
    selection = field("selection")
    if len(selection) > 12000:  # keep both ends of a huge selection
        selection = selection[:6000] + "\n# ... [selection truncated] ...\n" + selection[-6000:]
    after = clip(field("codeAfter"), 4000)
    filename = clip(field("fileName"), 500)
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

def _single_line_fence_body(buffer):
    """Recover code from a fence closed on the same line (or an inline one)."""
    stripped = buffer.strip()
    if not stripped.startswith("```"):
        return buffer
    if stripped == "```":
        return ""
    if len(stripped) > 6 and stripped.endswith("```"):
        body = stripped[3:-3].strip()
    else:
        body = stripped[3:].strip()
    languages = {
        "python", "py", "javascript", "js", "typescript", "ts", "bash",
        "sh", "shell", "json", "html", "xml", "cpp", "c", "java", "go",
        "rust", "ruby", "sql", "text", "plaintext", "markdown", "md",
        "yaml", "yml", "php", "csharp", "cs", "swift", "kotlin", "lua", "r",
    }
    parts = body.split(None, 1)
    if len(parts) == 2 and parts[0].lower() in languages:
        return parts[1]
    if len(parts) == 1 and parts[0].lower() in languages:
        return ""
    return body


def strip_code_fences(chunks):
    """Remove a leading/trailing Markdown fence without losing inline code.

    The first line is buffered only until it can be classified.  The final
    three characters are held back so a closing fence split across network
    chunks is still recognized.
    """
    iterator = iter(chunks)
    buffer = ""
    for chunk in iterator:
        buffer += _string(chunk)
        stripped = buffer.lstrip()
        if not stripped:
            continue
        if stripped.startswith("```") or not stripped.strip("`"):
            if "\n" in stripped:
                break
            continue
        break
    original_buffer = buffer
    stripped_buffer = buffer.lstrip()
    if stripped_buffer.startswith("```"):
        # Leading whitespace before a Markdown fence is formatting, not code.
        buffer = stripped_buffer
        if "\n" in buffer:
            first_line, rest = buffer.split("\n", 1)
            inline = first_line.strip()
            # A fence opened and closed on one line is code, not an opening
            # fence line to discard (with or without a trailing newline).
            if len(inline) > 6 and inline.endswith("```"):
                buffer = _single_line_fence_body(first_line)
                if rest:
                    buffer += "\n" + rest
            elif not rest.strip():
                buffer = _single_line_fence_body(first_line)
                if rest:
                    buffer += "\n" + rest
            else:
                buffer = rest
        else:
            buffer = _single_line_fence_body(buffer)
    else:
        # No fence: preserve all leading whitespace and blank lines verbatim.
        buffer = original_buffer
    tail = buffer
    for chunk in iterator:
        tail += _string(chunk)
        if len(tail) > 3:
            yield tail[:-3]
            tail = tail[-3:]
    stripped = tail.rstrip()
    if stripped.endswith("```"):
        if stripped[:-3]:
            yield stripped[:-3]
    elif tail:
        yield tail

def _pipe_emit(out, obj):
    out.write(json.dumps(obj) + "\n")
    out.flush()


def _validate_pipe_request(request):
    if not isinstance(request, dict):
        raise UsageError("Pipe request must be a JSON object.")
    string_fields = (
        "mode", "provider", "model", "content", "text", "instruction",
        "fileName", "codeBefore", "selection", "codeAfter",
    )
    for field in string_fields:
        value = request.get(field)
        if value is not None and not isinstance(value, str):
            raise UsageError(f"Pipe field {field!r} must be a string.")
    mode = request.get("mode") or "pending"
    if mode not in ("pending", "text", "complete"):
        raise UsageError(f"Unknown pipe mode {mode!r}")


def run_pipe_mode(request, cfg, cli_provider, cli_model, out):
    """Serve one validated JSON request; stream JSON lines to ``out``."""
    try:
        _validate_pipe_request(request)
        mode = request.get("mode") or "pending"
        # Explicit process/CLI overrides beat fields in the JSON request;
        # editor-supplied provider/model still work when no CLI override exists.
        specs, notes = resolve_route(
            cfg,
            cli_provider or request.get("provider"),
            cli_model or request.get("model"),
        )

        def stream_for(factory):
            if len(specs) == 1:
                return make_stream(specs[0], factory(specs[0]))
            return routed_stream(specs, factory, notes)

        content = request.get("content") or ""
        if mode == "complete":
            def complete_factory(spec):
                return build_complete_messages(
                    dict(spec, system_prompt=COMPLETE_SYSTEM_PROMPT), request
                )
            # Completion is source code, not chat protocol.  Do not add
            # zero-width guards to lines such as "Q: ..." in the code;
            # normalize line endings before fence stripping instead.
            stream = strip_code_fences(
                _normalized_chunks(stream_for(complete_factory))
            )
        elif mode == "text":
            question = (request.get("text") or "").strip()
            if not question:
                raise UsageError("text/question is empty")
            turns = parse_turns(content)
            stream = neutralize_stream(stream_for(
                lambda s: build_messages(turns, s, extra_user_text=question)))
        else:  # pending
            turns = parse_turns(content)
            if pending_question(turns) is None:
                raise UsageError(
                    "No unanswered Q: found in this file. "
                    "Add a line like 'Q: your question' first (in code files: '# Q: ...')."
                )
            stream = neutralize_stream(stream_for(
                lambda s: build_messages(turns, s)))
        produced = False
        held = []
        held_chars = 0
        for chunk in stream:
            chunk = _string(chunk)
            if not produced and not chunk:
                continue
            if not produced:
                held.append(chunk)
                if not chunk.strip():
                    # Hold leading whitespace until real content arrives;
                    # otherwise it may be meaningful source indentation.
                    held_chars += len(chunk)
                    if held_chars > MAX_LEADING_WHITESPACE_CHARS:
                        raise UsageError("response contains only whitespace")
                    continue
                produced = True
                for pending_chunk in held:
                    _pipe_emit(out, {"type": "delta", "text": pending_chunk})
                held = []
                continue
            _pipe_emit(out, {"type": "delta", "text": chunk})
        if not produced:
            raise UsageError("empty response from the model")
        _pipe_emit(out, {"type": "done"})
        return 0
    except UsageError as e:
        _pipe_emit(out, {"type": "error", "message": str(e)})
        return 1
    except BrokenPipeError:
        return 1  # consumer (editor) went away; nothing useful left to say
    except KeyboardInterrupt:
        _pipe_emit(out, {"type": "error", "message": "interrupted"})
        return 130
    except Exception as e:  # the extension host should never see a crash
        _pipe_emit(out, {"type": "error", "message": f"{type(e).__name__}: {e}"})
        return 1


# --------------------------------------------------------------------------
# writing answers back into the file
# --------------------------------------------------------------------------

def _decode_file_bytes(data):
    """Return ``(text, append_encoding)`` without changing existing bytes."""
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding = "utf-32-le" if data.startswith(b"\xff\xfe") else "utf-32-be"
        return data.decode("utf-32"), encoding
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16-le" if data.startswith(b"\xff\xfe") else "utf-16-be"
        return data.decode("utf-16"), encoding
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8"
    if b"\x00" in data:
        index = data.index(b"\x00")
        raise UnicodeDecodeError("utf-8", data, index, index + 1, "binary NUL byte")
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        # Notepad's legacy ANSI output is common on Windows pendrives.
        # Strict decoding is important: replacement characters would make a
        # binary or damaged file look like a valid question and could send
        # corrupted text to a provider.  Undefined CP1252 bytes are rejected.
        return data.decode("cp1252"), "cp1252"


def read_text_file(path, max_bytes=MAX_FILE_BYTES):
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise UsageError(
                f"File is too large to process safely: {path} "
                f"(limit: {max_bytes} bytes)."
            )
        return _decode_file_bytes(data)


def _append_encoding(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise UsageError(
                    f"File is too large to process safely: {path} "
                    f"(limit: {MAX_FILE_BYTES} bytes)."
                )
    except FileNotFoundError:
        return "utf-8"
    try:
        return _decode_file_bytes(data)[1]
    except UnicodeDecodeError:
        return "utf-8"


def detect_newline(text):
    """Choose the file's existing newline convention, including CR-only files."""
    text = _string(text)
    if "\r\n" in text:
        return "\r\n"
    if "\n" in text:
        return "\n"
    if "\r" in text:
        return "\r"
    return "\n"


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
    normalized = _normalize_newlines(text)
    return "\n".join(_zwsp_guard(line) for line in normalized.split("\n"))


def _normalized_chunks(chunks):
    """Yield text with LF, CRLF, and CR normalized to LF.

    A trailing CR is held until the next chunk so a CRLF split between
    network reads is not accidentally emitted as two newlines.
    """
    pending = ""
    for chunk in chunks:
        pending += _string(chunk)
        output = []
        index = 0
        while index < len(pending):
            char = pending[index]
            if char == "\r":
                if index + 1 == len(pending):
                    break
                output.append("\n")
                index += 2 if pending[index + 1] == "\n" else 1
            elif char == "\n":
                output.append("\n")
                index += 1
            else:
                end = index
                while end < len(pending) and pending[end] not in "\r\n":
                    end += 1
                output.append(pending[index:end])
                index = end
        if output:
            yield "".join(output)
        pending = pending[index:]
    if pending:
        yield pending.replace("\r\n", "\n").replace("\r", "\n")


def neutralize_stream(chunks):
    """Line-buffered, newline-normalizing version of the marker guard."""
    buffer = ""
    for normalized in _normalized_chunks(chunks):
        buffer += normalized
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            yield _zwsp_guard(line) + "\n" if line else "\n"
    if buffer:
        yield _zwsp_guard(buffer)


def _normalize_newlines(text):
    return _string(text).replace("\r\n", "\n").replace("\r", "\n")


def _format_block(text, comment_prefix, nl="\n"):
    """Format a complete block with a comment on every line.

    Unlike ``prefix_stream``, this includes the prefix on the first line;
    it is used for errors and other new blocks, not for the already-open A:
    head written by the caller.
    """
    suffix = comment_suffix_for(comment_prefix)
    lines = _normalize_newlines(text).split("\n")
    formatted = []
    for line in lines:
        if suffix:
            # A literal --> would close an HTML comment early and could
            # inject markup/text into the document.
            line = _safe_comment_text(line)
        formatted.append(f"{comment_prefix}{line}{suffix}")
    return nl.join(formatted)


def prefix_stream(chunks, comment_prefix, nl="\n"):
    """Stream an answer with comment formatting on every subsequent line.

    The first line's prefix is already present in the caller's ``A:`` head.
    For HTML/XML, ``comment_suffix_for`` also closes each comment line and
    prevents a model-supplied ``-->`` from breaking out of the comment.
    ``nl`` preserves the file's existing CRLF/LF convention.
    """
    suffix = comment_suffix_for(comment_prefix)
    buffer = ""
    first_line = True
    for normalized in _normalized_chunks(chunks):
        buffer += normalized
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            if suffix:
                line = _safe_comment_text(line)
            if not first_line and comment_prefix:
                yield comment_prefix
            yield line + suffix + nl
            first_line = False
    if buffer:
        if suffix:
            buffer = _safe_comment_text(buffer)
        if not first_line and comment_prefix:
            yield comment_prefix
        yield buffer + suffix


def answer_into_file(path, head, chunk_factory, nl, comment_prefix="", encoding=None):
    """Append a streamed answer and a fresh Q: scaffold safely.

    Errors, including KeyboardInterrupt, are written as comment-formatted
    lines and the scaffold is restored before the original exception is
    re-raised.  Thus even a failed request cannot leave an unclosed HTML
    comment, an invalid Python file, or a phantom pending question.
    """
    suffix = comment_suffix_for(comment_prefix)
    encoding = encoding or _append_encoding(path)
    with open(path, "ab") as fh:
        def write(text, errors="strict"):
            try:
                data = _string(text).encode(encoding, errors=errors)
            except UnicodeEncodeError as e:
                if errors == "strict":
                    raise UsageError(
                        f"The answer contains characters not supported by the file's "
                        f"{encoding} encoding. Save the file as UTF-8 and try again."
                    ) from e
                raise
            fh.write(data)

        write(head)
        fh.flush()
        got_any = False
        wrote_any = False

        def tracked():
            nonlocal got_any
            held = []
            held_chars = 0
            for piece in neutralize_stream(chunk_factory()):
                if not got_any and not piece:
                    continue
                if not got_any:
                    held.append(piece)
                    if not piece.strip():
                        # Do not emit whitespace for an empty/error response,
                        # but preserve it if real content follows (notably
                        # indentation at the start of a code answer).
                        held_chars += len(piece)
                        if held_chars > MAX_LEADING_WHITESPACE_CHARS:
                            raise UsageError("response contains only whitespace")
                        continue
                    got_any = True
                    for pending_piece in held:
                        yield pending_piece
                    held = []
                    continue
                yield piece

        try:
            for chunk in prefix_stream(tracked(), comment_prefix, nl):
                write(chunk)
                fh.flush()
                wrote_any = True
            if not got_any:
                for chunk in prefix_stream(
                    iter(["(empty response from the model)"]), comment_prefix, nl
                ):
                    write(chunk)
                    fh.flush()
                    wrote_any = True
        except BaseException as e:
            # BaseException is intentional: Ctrl+C/SystemExit must not leave
            # an open A: marker or lose the next-question scaffold.
            message = str(e) or ("interrupted" if isinstance(e, KeyboardInterrupt) else type(e).__name__)
            safe_message = neutralize_marker_lines(_normalize_newlines(message))
            if not wrote_any and suffix:
                write(suffix, errors="replace")  # close the still-open HTML A: head
            write(nl + nl, errors="replace")
            write(_format_block(f"(error: {safe_message})", comment_prefix, nl), errors="replace")
            write(nl + nl + complete_marker(comment_prefix, "Q"), errors="replace")
            fh.flush()
            raise
        write(nl + nl + complete_marker(comment_prefix, "Q"))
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
        content, file_encoding = read_text_file(path)
    except UnicodeDecodeError:
        # Binary/invalid UTF-16 files are skipped rather than being appended
        # to with a different encoding.  Legacy cp1252 is handled above.
        return False
    nl = detect_newline(content)
    turns = parse_turns(content)
    pending = pending_turn(turns)
    if pending is None:
        return False
    cp = pending_comment_prefix(path, turns, pending)
    head = separator(content, nl) + opening_answer_marker(cp)
    answer_into_file(path, head,
                     lambda: stream_for(lambda s: build_messages(turns, s)), nl, cp,
                     encoding=file_encoding)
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
    for candidate in _string(cfg.get("watch")).split(","):
        add(candidate)
    if not roots:
        home = os.path.expanduser("~")
        for name in ("Desktop", "Documents", "Downloads"):
            add(os.path.join(home, name))
    return roots


def _iter_watch_file_sigs(roots):
    """Yield ``(path, signature)`` for candidate files under ``roots``.

    Symlinks are skipped so a watched folder cannot escape into unrelated
    directories, and overlapping roots are scanned only once per pass.
    """
    allowed = set(EXT_COMMENT_PREFIX) | {".txt", ".md", ".markdown", ".text", ".log", ""}
    yielded = set()
    for root in roots:
        if os.path.islink(root):
            continue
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
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if name not in WATCH_EXCLUDE_DIRS and not name.startswith("."):
                            stack.append(entry.path)
                        continue
                    if name.startswith(".") or name.startswith("~$"):
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if os.path.splitext(name)[1].lower() not in allowed:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_size > WATCH_MAX_BYTES:
                        continue
                    path = os.path.abspath(entry.path)
                    if path in yielded:
                        continue
                    yielded.add(path)
                    yield path, (st.st_mtime_ns, st.st_size)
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


def _lock_is_active(path, stale_after):
    """Check both heartbeat age and, when possible, owner PID liveness."""
    try:
        with open(path, encoding="utf-8") as fh:
            pid = int(fh.read().strip())
    except (OSError, ValueError):
        pid = None
    if pid and pid > 0:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            pass
        except PermissionError:
            return True
        except OSError:
            pass
    try:
        return time.time() - os.path.getmtime(path) < stale_after
    except OSError:
        return False


def _acquire_watch_lock(path, log, stale_after):
    """Atomically acquire the single-instance watcher lock.

    A fresh/live lock blocks a second watcher.  A stale/dead lock is removed
    and recreated with O_EXCL, so two simultaneous starters cannot both win.
    An unwritable lock path retains the documented unlocked fallback.
    """
    try:
        if os.path.exists(path) and _lock_is_active(path, stale_after):
            log("Another Pendrive AI watcher is already running; not starting a second one.")
            return False
        if os.path.exists(path):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
            fh.flush()
        return True
    except FileExistsError:
        log("Another Pendrive AI watcher is already running; not starting a second one.")
        return False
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
    """Poll saved files, answer stable pending questions, and always clean up."""
    try:
        interval = float(interval)
    except (TypeError, ValueError, OverflowError):
        interval = 1.0
    if not math.isfinite(interval) or interval <= 0:
        interval = 1.0
    try:
        settle = float(settle)
    except (TypeError, ValueError, OverflowError):
        settle = 0.8
    if not math.isfinite(settle) or settle < 0:
        settle = 0.8
    if log is None:
        def log(message):
            print(message, flush=True)

    def heartbeat():
        if lock_owned:
            try:
                os.utime(lock_file, None)
            except OSError:
                pass

    lock_owned = False
    if lock_file:
        lock_owned = _acquire_watch_lock(lock_file, log, max(15.0, interval * 5))
        if not lock_owned:
            return 1
        if stop_file:
            try:
                os.remove(stop_file)  # stale stop signal from a previous watcher
            except OSError:
                pass
    try:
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
                return 0
            heartbeat()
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
                heartbeat()
                try:
                    if answer_pending_file(path, stream_for):
                        log(f"Answered: {path}")
                except Exception as e:  # one bad file must not kill the watcher
                    log(f"watch: skipped {path}: {str(e).splitlines()[0] if str(e) else e}")
                heartbeat()
            if stop_event is not None:
                stop_event.wait(interval)
            else:
                time.sleep(interval)
        return 0
    finally:
        if lock_owned:
            _release_watch_lock(lock_file)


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
        if args.pipe:
            _pipe_emit(sys.stdout, {"type": "error", "message": str(e)})
        else:
            print(f"error: {e}", file=sys.stderr)
        return 1
    if args.demo:
        cfg["provider"] = "demo"
        cfg.pop("route", None)
        args.provider = "demo"  # strongest override, including pipe requests

    # --- pipe mode (VSCode extension): JSON in on stdin, JSONL out --------
    if args.pipe:
        try:
            if sys.stdin is None:
                raise UsageError("stdin is unavailable")
            raw_request = sys.stdin.read(MAX_PIPE_REQUEST_CHARS + 1)
            if len(raw_request) > MAX_PIPE_REQUEST_CHARS:
                raise UsageError("Pipe request is too large.")
            request = json.loads(raw_request)
        except (json.JSONDecodeError, UnicodeError, UsageError) as e:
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
        except (TypeError, ValueError, OverflowError):
            interval = 1.0
        if not math.isfinite(interval):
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
            file_encoding = "utf-8"
            if os.path.isfile(args.file):
                try:
                    content, file_encoding = read_text_file(args.file)
                except (OSError, UnicodeDecodeError, UsageError) as e:
                    print(f"error: cannot read {args.file}: {e}", file=sys.stderr)
                    return 1
            nl = detect_newline(content)
            turns = parse_turns(content)
            qtext = neutralize_marker_lines(args.text.strip())
            cp = comment_prefix_for(args.file, turns)
            head = (
                separator(content, nl)
                + question_marker(cp, qtext, nl)
                + nl + nl + opening_answer_marker(cp)
            )
            try:
                answer_into_file(args.file, head,
                                 lambda: stream_for(lambda s: build_messages(turns, s, extra_user_text=qtext)),
                                 nl, cp, encoding=file_encoding)
            except UsageError as e:
                print(f"error: {e}", file=sys.stderr)
                return 1
            except OSError as e:
                print(f"error: cannot write {args.file}: {e}", file=sys.stderr)
                return 1
            except KeyboardInterrupt:
                print("\nInterrupted.", file=sys.stderr)
                return 130
            except Exception as e:
                print(f"error: {e}", file=sys.stderr)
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
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            return 130
        except (BrokenPipeError, OSError) as e:
            print(f"\nerror: {e}", file=sys.stderr)
            return 1
        except Exception as e:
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
        content, file_encoding = read_text_file(args.file)
    except (OSError, UnicodeDecodeError, UsageError) as e:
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
    try:
        cp = pending_comment_prefix(args.file, turns, pending)
        head = separator(content, nl) + opening_answer_marker(cp)
        answer_into_file(args.file, head,
                         lambda: stream_for(lambda s: build_messages(turns, s)), nl, cp,
                         encoding=file_encoding)
    except UsageError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: cannot write {args.file}: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Answered in {args.file} via {used_label()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(1)
