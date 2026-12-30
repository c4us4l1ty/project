"""Tests for chat.py -- run with:  python3 -m unittest -v
(stdlib unittest only, no network: the demo provider is used.)
"""

import io
import json
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
import urllib.error

import chat


def read_text(path, encoding="utf-8"):
    with open(path, encoding=encoding) as fh:
        return fh.read()


SAMPLE = """\
# instructions are a preamble and must be ignored
Q: What is 2 + 2?

A: 4.

Q: And what is 3 + 3?
"""

SAMPLE_ANSWERED = """\
Q: What is 2 + 2?

A: 4.
"""

SAMPLE_SCAFFOLD = """\
Q: What is 2 + 2?

A: 4.

Q: """

MULTILINE = """\
Question: explain recursion.
Give a tiny example please.

Assistant: Recursion is ...
Still the same answer.
"""


class TestParseTurns(unittest.TestCase):
    def test_simple_pairs(self):
        turns = chat.parse_turns(SAMPLE)
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user"])
        self.assertEqual(turns[0]["text"], "What is 2 + 2?")
        self.assertEqual(turns[1]["text"], "4.")
        self.assertEqual(turns[2]["text"], "And what is 3 + 3?")

    def test_pending_detection(self):
        self.assertEqual(chat.pending_question(chat.parse_turns(SAMPLE)), "And what is 3 + 3?")
        self.assertIsNone(chat.pending_question(chat.parse_turns(SAMPLE_ANSWERED)))
        # trailing empty "Q: " scaffold must not count as pending
        self.assertIsNone(chat.pending_question(chat.parse_turns(SAMPLE_SCAFFOLD)))

    def test_aliases_and_multiline(self):
        turns = chat.parse_turns(MULTILINE)
        self.assertEqual(len(turns), 2)
        self.assertIn("tiny example", turns[0]["text"])
        self.assertIn("Still the same answer.", turns[1]["text"])

    def test_preamble_ignored(self):
        turns = chat.parse_turns("# hello\nno markers here\n")
        self.assertEqual(turns, [])


class TestMessages(unittest.TestCase):
    def test_history_and_merge(self):
        spec = chat.resolve_provider({"provider": "demo"})
        turns = chat.parse_turns(SAMPLE)
        msgs = chat.build_messages(turns, spec)
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user"])

    def test_max_turns_caps_history(self):
        spec = chat.resolve_provider({"provider": "demo", "max_turns": "1"})
        turns = chat.parse_turns(SAMPLE)
        msgs = chat.build_messages(turns, spec)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["content"], "And what is 3 + 3?")


class TestPayloads(unittest.TestCase):
    def test_openai_payload_has_system_first(self):
        spec = chat.resolve_provider({"provider": "openai", "api_key": "sk-test"})
        payload = chat.build_openai_payload(spec, [{"role": "user", "content": "hi"}], False)
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertEqual(payload["messages"][1]["content"], "hi")
        self.assertEqual(payload["base_url"] if "base_url" in payload else spec["base_url"],
                         "https://api.openai.com/v1")

    def test_anthropic_payload_separates_system_and_requires_max_tokens(self):
        spec = chat.resolve_provider({"provider": "anthropic", "api_key": "sk-ant-test"})
        payload = chat.build_anthropic_payload(spec, [{"role": "user", "content": "hi"}], False)
        self.assertIn("system", payload)
        self.assertGreater(payload["max_tokens"], 0)
        self.assertTrue(all(m["role"] != "system" for m in payload["messages"]))

    def test_reasoning_off_uses_provider_specific_payload(self):
        messages = [{"role": "user", "content": "hi"}]
        openrouter = chat.resolve_provider({
            "provider": "openrouter", "api_key": "sk-test", "reasoning": "off",
        })
        payload = chat.build_openai_payload(openrouter, messages, False)
        self.assertEqual(payload["reasoning"], {"effort": "none"})

        nvidia = chat.resolve_provider({
            "provider": "nvidia", "api_key": "nvapi-test", "reasoning": "off",
        })
        payload = chat.build_openai_payload(nvidia, messages, False)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("reasoning", payload)

    def test_reasoning_effort_and_default_are_explicit(self):
        spec = chat.resolve_provider({
            "provider": "openrouter", "api_key": "sk-test", "reasoning": "low",
        })
        payload = chat.build_openai_payload(spec, [], False)
        self.assertEqual(payload["reasoning"], {"effort": "low"})
        default = chat.resolve_provider({"provider": "openrouter", "api_key": "sk-test"})
        self.assertNotIn("reasoning", chat.build_openai_payload(default, [], False))

    def test_unsupported_reasoning_setting_fails_clearly(self):
        with self.assertRaises(chat.UsageError):
            chat.resolve_provider({"provider": "nvidia", "api_key": "nvapi-test", "reasoning": "low"})
        with self.assertRaises(chat.UsageError):
            chat.resolve_provider({"provider": "openai", "api_key": "sk-test", "reasoning": "off"})


class TestConfig(unittest.TestCase):
    def test_parse_config_text(self):
        cfg = chat.parse_config_text(
            "# comment\nprovider=openrouter\napi_key = \"sk-123\" \n\nmodel = openai/gpt-4o-mini\n"
        )
        self.assertEqual(cfg["provider"], "openrouter")
        self.assertEqual(cfg["api_key"], "sk-123")
        self.assertEqual(cfg["model"], "openai/gpt-4o-mini")

    def test_utf16_config_is_read_with_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "config.txt")
            with open(path, "wb") as fh:
                fh.write(b"\xff\xfe" + "provider=demo\nmodel=test\n".encode("utf-16-le"))
            with unittest.mock.patch.dict(os.environ, {}, clear=True):
                cfg = chat.load_config(path)
            self.assertEqual(cfg["provider"], "demo")
            self.assertEqual(cfg["model"], "test")

    def test_missing_key_is_friendly_error(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(chat.UsageError):
                chat.resolve_provider({"provider": "openai"})

    def test_env_key_satisfies_provider(self):
        with unittest.mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-env"}, clear=True):
            spec = chat.resolve_provider({"provider": "openai"})
        self.assertEqual(spec["api_key"], "sk-env")

    def test_aliases(self):
        self.assertEqual(chat.resolve_provider({"provider": "claude", "api_key": "x"})["name"], "anthropic")
        self.assertEqual(chat.resolve_provider({"provider": "chatgpt", "api_key": "x"})["name"], "openai")


class TestEndToEndDemo(unittest.TestCase):
    def run_in_tempfile(self, content, *extra_args):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "chat.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            rc = chat.main(["--demo", *extra_args, path])
            with open(path, encoding="utf-8") as fh:
                return rc, fh.read()

    def test_answers_pending_question_in_file(self):
        rc, out = self.run_in_tempfile(SAMPLE)
        self.assertEqual(rc, 0)
        self.assertIn("A: [demo mode", out)
        self.assertIn("You asked: And what is 3 + 3?", out)
        self.assertTrue(out.rstrip().endswith("Q:"), "fresh Q: scaffold left behind")

    def test_nothing_to_answer(self):
        rc, out = self.run_in_tempfile(SAMPLE_ANSWERED)
        self.assertEqual(rc, 1)
        self.assertEqual(out, SAMPLE_ANSWERED, "file must be untouched")

    def test_text_mode_appends_pair(self):
        rc, out = self.run_in_tempfile(SAMPLE_ANSWERED, "--text", "What is 5 + 5?")
        self.assertEqual(rc, 0)
        self.assertIn("Q: What is 5 + 5?", out)
        self.assertIn("A: [demo mode", out)

    def test_second_run_answers_followup_with_history(self):
        rc, out = self.run_in_tempfile(SAMPLE)
        self.assertEqual(rc, 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(out)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("What is the capital of Nepal?\n")
            rc2 = chat.main(["--demo", path])
            with open(path, encoding="utf-8") as fh:
                out2 = fh.read()
        self.assertEqual(rc2, 0)
        self.assertIn("You asked: What is the capital of Nepal?", out2)


class TestCommentAwareCli(unittest.TestCase):
    """PyCharm watcher / terminal mode in code files: answers must be
    comment-prefixed so the file stays valid code."""

    def run_demo(self, content, filename="app.py", *extra_args):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, filename)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            rc = chat.main(["--demo", *extra_args, path])
            with open(path, encoding="utf-8") as fh:
                return rc, fh.read()

    def test_python_file_answer_remains_valid_python(self):
        rc, out = self.run_demo("# Q: say hi\n")
        self.assertEqual(rc, 0)
        self.assertIn("# A: [demo mode", out)
        self.assertIn("\n# You asked: say hi", out)
        self.assertTrue(out.rstrip().endswith("# Q:"))
        compile(out, "app.py", "exec")  # must not raise SyntaxError

    def test_if_pending_silent_success_when_already_answered(self):
        content = "# Q: done\n\n# A: ok\n"
        rc, out = self.run_demo(content, "app.py", "--if-pending")
        self.assertEqual(rc, 0)
        self.assertEqual(out, content)

    def test_if_pending_still_answers_pending_question(self):
        rc, out = self.run_demo("# Q: hi\n", "app.py", "--if-pending")
        self.assertEqual(rc, 0)
        self.assertIn("# A: [demo mode", out)

    def test_text_mode_learns_prefix_from_extension(self):
        rc, out = self.run_demo("", "x.py", "--text", "hello?")
        self.assertEqual(rc, 0)
        self.assertIn("# Q: hello?", out)
        self.assertIn("# A: [demo mode", out)

    def test_markdown_stays_bare(self):
        rc, out = self.run_demo("Q: hi\n", "chat.md")
        self.assertEqual(rc, 0)
        self.assertIn("\nA: [demo mode", out)
        self.assertNotIn("# A:", out)

    def test_prefix_stream(self):
        self.assertEqual("".join(chat.prefix_stream(iter(["a\nb", "\nc"]), "# ")), "a\n# b\n# c")
        self.assertEqual("".join(chat.prefix_stream(iter(["a\n"]), "# ")), "a\n")
        # blank lines inside the answer become "# " lines (same formatting
        # the VSCode extension produces via split-and-join)
        self.assertEqual("".join(chat.prefix_stream(iter(["a\n\nb"]), "# ")), "a\n# \n# b")
        self.assertEqual("".join(chat.prefix_stream(iter(["x"]), "")), "x")

    def test_parse_turn_carries_prefix(self):
        turns = chat.parse_turns("# Q: hi\n\n// A: yo\n\nQ: bare\n")
        self.assertEqual([t.get("prefix") for t in turns], ["# ", "// ", ""])


class TestBugHuntFixes(unittest.TestCase):
    """Regression tests from the pre-merge bug hunt."""

    def test_leading_assistant_turns_dropped(self):
        spec = chat.resolve_provider({"provider": "demo"})
        turns = [{"role": "assistant", "text": "stale"}, {"role": "user", "text": "hi"}]
        msgs = chat.build_messages(turns, spec)
        self.assertEqual([m["role"] for m in msgs], ["user"])
        self.assertEqual(msgs[0]["content"], "hi")

    def test_inline_comment_stripped_from_unquoted_config_value(self):
        cfg = chat.parse_config_text('api_key=sk-123 # mine\nmodel="gpt # x"\n')
        self.assertEqual(cfg["api_key"], "sk-123")
        self.assertEqual(cfg["model"], "gpt # x")  # quoted: verbatim

    def test_complete_selection_truncated_at_both_ends(self):
        spec = chat.resolve_provider({"provider": "demo"})
        sel = "a" * 9000 + "b" * 9000
        body = chat.build_complete_messages(spec, {"selection": sel})[0]["content"]
        self.assertIn("[selection truncated]", body)
        self.assertLess(len(body), len(sel))
        self.assertIn("a" * 100, body)
        self.assertIn("b" * 100, body)

    def test_strip_fences_preserves_unfenced_indentation(self):
        self.assertEqual("".join(chat.strip_code_fences(iter(["  x = 1\n"]))), "  x = 1\n")
        self.assertEqual("".join(chat.strip_code_fences(iter(["\n  x = 1"]))), "\n  x = 1")
        self.assertEqual("".join(chat.strip_code_fences(iter(["`inline`"]))), "`inline`")

    def test_strip_fences_with_leading_blank_lines(self):
        self.assertEqual("".join(chat.strip_code_fences(iter(["\n\n```python\nx=1\n```"]))), "x=1\n")
        self.assertEqual("".join(chat.strip_code_fences(iter(["\n", "\n``", "`python\nx=1"]))), "x=1")
        self.assertEqual("".join(chat.strip_code_fences(iter(["```"]))), "")

    def test_neutralize_marker_lines(self):
        out = chat.neutralize_marker_lines("Q: fake\nA: also fake\nnormal\n  Q: indented")
        self.assertIn("\u200bQ: fake", out)
        self.assertIn("\u200bA: also fake", out)
        self.assertIn("\nnormal\n", out)
        self.assertIn("\u200b  Q: indented", out)
        # and the neutralized text no longer parses as markers
        self.assertEqual(chat.parse_turns(out), [])

    def test_answer_with_marker_lines_does_not_corrupt_history(self):
        fake_stream = lambda spec, msgs: iter(["Q: not a real question\n", "A: not a real answer\n", "done\n"])
        with unittest.mock.patch.object(chat, "stream_demo", fake_stream):
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "chat.txt")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("Q: real question\n")
                rc = chat.main(["--demo", path])
                with open(path, encoding="utf-8") as fh:
                    content = fh.read()
        self.assertEqual(rc, 0)
        turns = chat.parse_turns(content)
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertIn("\u200bQ: not a real question", turns[1]["text"])

    def test_directory_as_file_is_friendly_error_not_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = chat.main(["--demo", tmp])
        self.assertEqual(rc, 1)

    def test_binary_file_is_friendly_error_not_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bin.txt")
            with open(path, "wb") as fh:
                fh.write(b"\xff\xfe\x00\x01binary")
            rc = chat.main(["--demo", path])
        self.assertEqual(rc, 1)


    def test_openai_stream_tolerates_null_choices_and_part_lists(self):
        spec = chat.resolve_provider({"provider": "openai", "api_key": "x"})
        payload = b"\n".join([
            b'data: {"choices": null}',
            'data: {"choices":[{"delta":{"content":[{"type":"text","text":"hé"},'
            '{"type":"text","text":"llo"}]}}]}'.encode("utf-8"),
            b"data: [DONE]",
        ])
        with unittest.mock.patch.object(chat, "_request", return_value=io.BytesIO(payload)):
            out = "".join(chat.stream_openai_compat(spec, [{"role": "user", "content": "hi"}]))
        self.assertEqual(out, "héllo")

    def test_numeric_config_hardening(self):
        def resolved(**kw):
            return chat.resolve_provider(dict({"provider": "demo"}, **kw))
        self.assertEqual(resolved(temperature="nan")["temperature"], 0.7)
        self.assertEqual(resolved(temperature="inf")["temperature"], 0.7)
        self.assertEqual(resolved(temperature="-5")["temperature"], 0.0)
        self.assertEqual(resolved(temperature="99")["temperature"], 2.0)
        self.assertEqual(resolved(timeout="0")["timeout"], 300)
        self.assertEqual(resolved(timeout="-3")["timeout"], 300)
        self.assertEqual(resolved(max_turns="-1")["max_turns"], 20)
        self.assertEqual(resolved(max_turns="0")["max_turns"], 0)
        self.assertIsNone(resolved(max_tokens="-5")["max_tokens"])

    def test_free_cache_rejects_non_list_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cache.json")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": 1, "ids": {"a": 1}}))
            self.assertIsNone(chat._read_free_cache(path))

    def test_vsix_fallback_prunes_node_modules(self):
        import importlib.util
        import zipfile
        root = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location(
            "build_vsix", os.path.join(root, "build-vsix.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            ext = os.path.join(tmp, "ext")
            for rel in (
                "extension.js", "test-extension.js", "node_modules/junk.js",
                ".watch.log", ".env.local", ".free-models-cache.json",
            ):
                path = os.path.join(ext, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("x")
            out = os.path.join(tmp, "out.vsix")
            old_dir, old_out = mod.EXT_DIR, mod.OUT
            mod.EXT_DIR, mod.OUT = ext, out
            try:
                mod.build_with_zipfile("0.0.0")
            finally:
                mod.EXT_DIR, mod.OUT = old_dir, old_out
            names = zipfile.ZipFile(out).namelist()
        self.assertIn("extension/extension.js", names)
        self.assertFalse(any("node_modules" in n for n in names), names)
        self.assertFalse(any("test-extension" in n for n in names), names)
        self.assertFalse(any(".watch" in n or ".env" in n or "free-models" in n for n in names), names)


class TestFreeRouting(unittest.TestCase):
    """route=/provider=free fallback chains + OpenRouter free discovery."""

    def resolve(self, cfg):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            return chat.resolve_route(cfg)

    def fake_specs(self, behavior, calls):
        """Build 2 real specs (openrouter+nvidia) with a fake make_stream."""
        cfg = {"route": "openrouter:openrouter/free,nvidia:meta/llama-3.3-70b-instruct",
               "openrouter_key": "sk-or", "nvidia_key": "nvapi"}
        specs, _notes = self.resolve(cfg)

        def fake_make_stream(spec, messages):
            calls.append(spec["name"])
            action = behavior[spec["name"]]
            if action == "fail404":
                raise chat.UsageError("OpenRouter returned HTTP 404: model gone")
                yield  # unreachable; makes this a generator
            elif action == "empty":
                yield "  \n "
            elif action == "midfail":
                yield "partial "
                raise chat.UsageError("connection reset mid-stream")
            else:
                yield from action
        return specs, fake_make_stream

    # -- route parsing / resolution -------------------------------------
    def test_parse_route_value_splits_on_first_colon_only(self):
        entries = chat.parse_route_value(
            "openrouter:z-ai/glm-5.3:free, nvidia:meta/llama-3.3-70b-instruct, demo"
        )
        self.assertEqual(entries, [
            ("openrouter", "z-ai/glm-5.3:free"),
            ("nvidia", "meta/llama-3.3-70b-instruct"),
            ("demo", None),
        ])

    def test_legacy_single_provider_unchanged(self):
        specs, notes = self.resolve({"provider": "openai", "api_key": "sk-x"})
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["name"], "openai")
        self.assertEqual(notes, [])

    def test_free_preset_chain_shape_and_timeouts(self):
        specs, _ = self.resolve({"provider": "free", "openrouter_key": "sk-or", "nvidia_key": "nvapi"})
        self.assertEqual(specs[0]["name"], "openrouter")
        self.assertEqual(specs[0]["model"], "openrouter/free")
        self.assertTrue(any(s["name"] == "nvidia" for s in specs))
        for s in specs:
            if s["name"] == "openrouter":
                self.assertTrue(s["model"] == "openrouter/free" or s["model"].endswith(":free"), s["model"])
            self.assertEqual(s["timeout"], 60)  # multi-entry default: fail fast

    def test_free_preset_skips_providers_without_keys(self):
        specs, notes = self.resolve({"provider": "free", "nvidia_key": "nvapi"})
        self.assertTrue(specs)
        self.assertTrue(all(s["name"] == "nvidia" for s in specs))
        self.assertTrue(any("openrouter" in n and "skipped" in n for n in notes))

    def test_three_openrouter_keys_plus_nvidia_fast_route(self):
        specs, _ = self.resolve({
            "route": "openrouter:particle-ai/particle-1:free,openrouter:nvidia/nemotron-3.5-lightning:free,nvidia:nvidia/nemotron-3.5-lightning-30b-a3b",
            "openrouter_key": "or-one", "openrouter_keys": "or-two,or-three",
            "nvidia_key": "nvapi-one", "reasoning": "off",
        })
        self.assertEqual(len(specs), 7)
        self.assertEqual([s["account"] for s in specs[:3]], [1, 2, 3])
        self.assertTrue(all(s["reasoning"] == "none" for s in specs))
        self.assertEqual(specs[-1]["name"], "nvidia")
        payload = chat.build_openai_payload(specs[-1], [], False)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})

    def test_route_missing_key_skipped_demo_survives(self):
        specs, notes = self.resolve({"route": "openrouter:openrouter/free,demo"})
        self.assertEqual([s["name"] for s in specs], ["demo"])
        self.assertTrue(any("openrouter" in n for n in notes))

    def test_route_unknown_provider_skipped(self):
        specs, notes = self.resolve({"route": "bogus:model,demo"})
        self.assertEqual([s["name"] for s in specs], ["demo"])
        self.assertTrue(any("unknown provider" in n for n in notes))

    def test_route_all_unusable_raises(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(chat.UsageError) as ctx:
                chat.resolve_route({"route": "bogus:x,openrouter:y"})
        self.assertIn("no usable", str(ctx.exception))

    def test_multi_route_never_sends_shared_api_key_to_wrong_provider(self):
        cfg = {"route": "openrouter:openrouter/free,nvidia:meta/llama-3.3-70b-instruct",
               "api_key": "shared-secret"}
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(chat.UsageError):
                chat.resolve_route(cfg)  # both skipped: shared key not used multi-entry
        cfg["openrouter_key"] = "sk-or-only"
        specs, _ = self.resolve(cfg)
        self.assertEqual([s["name"] for s in specs], ["openrouter"])
        self.assertEqual(specs[0]["api_key"], "sk-or-only")

    def test_single_entry_route_uses_shared_api_key(self):
        specs, _ = self.resolve({"route": "openrouter:openrouter/free", "api_key": "sk-shared"})
        self.assertEqual(specs[0]["api_key"], "sk-shared")

    def test_bare_free_inside_route_expands_and_dedupes(self):
        specs, _ = self.resolve({"route": "free,free,demo",
                                  "openrouter_key": "a", "nvidia_key": "b"})
        pairs = [(s["name"], s["model"]) for s in specs]
        self.assertEqual(len(pairs), len(set(pairs)))
        self.assertEqual(pairs[0], ("openrouter", "openrouter/free"))
        self.assertEqual(pairs[-1], ("demo", specs[-1]["model"]))

    def test_config_timeout_overrides_route_default(self):
        specs, _ = self.resolve({"provider": "free", "openrouter_key": "a",
                                  "nvidia_key": "b", "timeout": "7"})
        self.assertTrue(all(s["timeout"] == 7 for s in specs))

    # -- OpenRouter free discovery ---------------------------------------
    def test_parse_openrouter_free_models_filters(self):
        payload = {"data": [
            {"id": "z-ai/glm-5.3:free", "context_length": 1048576},
            {"id": "some/embed-model:free", "context_length": 1048576},
            {"id": "tiny/model:free", "context_length": 2048},
            {"id": "paid/model", "context_length": 1048576},
            {"id": "voice/tts-thing:free", "context_length": 1048576},
            {"id": "google/gemma-4-31b-it:free", "context_length": 262144},
        ]}
        self.assertEqual(chat.parse_openrouter_free_models(payload),
                         ["z-ai/glm-5.3:free", "google/gemma-4-31b-it:free"])
        self.assertEqual(chat.parse_openrouter_free_models(None), [])
        self.assertEqual(chat.parse_openrouter_free_models({"nope": 1}), [])

    def test_discover_uses_fresh_cache_without_fetching(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"_config_path": os.path.join(tmp, "config.txt")}
            cache = chat._free_cache_path(cfg)
            chat._write_free_cache(cache, chat.time.time(), ["x/y:free"])
            with unittest.mock.patch.object(chat, "_fetch_json",
                                             side_effect=AssertionError("must not fetch")):
                self.assertEqual(chat.discover_openrouter_free(cfg), ["x/y:free"])

    def test_discover_fetches_caches_and_survives_outage(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"_config_path": os.path.join(tmp, "config.txt")}
            payload = {"data": [{"id": "z-ai/glm-5.3:free", "context_length": 999999}]}
            with unittest.mock.patch.object(chat, "_fetch_json", return_value=payload):
                self.assertEqual(chat.discover_openrouter_free(cfg), ["z-ai/glm-5.3:free"])
            # outage afterwards: stale cache still served
            with unittest.mock.patch.object(chat, "_fetch_json", side_effect=OSError("down")):
                self.assertEqual(chat.discover_openrouter_free(cfg), ["z-ai/glm-5.3:free"])
            # and with cache expired + outage: forced-expire by rewriting ts=0
            chat._write_free_cache(chat._free_cache_path(cfg), 0, ["old/model:free"])
            with unittest.mock.patch.object(chat, "_fetch_json", side_effect=OSError("down")):
                self.assertEqual(chat.discover_openrouter_free(cfg), ["old/model:free"])

    # -- routed_stream fallback semantics ----------------------------------
    def test_routed_stream_falls_back_on_pre_token_failure(self):
        calls = []
        specs, fake = self.fake_specs({"openrouter": "fail404", "nvidia": ["hel", "lo"]}, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "hello")
        self.assertEqual(calls, ["openrouter", "nvidia"])
        self.assertTrue(specs[1].get("used"))
        self.assertFalse(specs[0].get("used"))

    def test_routed_stream_empty_response_falls_through_cleanly(self):
        calls = []
        specs, fake = self.fake_specs({"openrouter": "empty", "nvidia": ["ok"]}, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "ok")  # whitespace from the dead attempt never surfaces

    def test_routed_stream_mid_stream_failure_propagates_no_retry(self):
        calls = []
        specs, fake = self.fake_specs({"openrouter": "midfail", "nvidia": ["never"]}, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            gen = chat.routed_stream(specs, lambda s: [])
            self.assertEqual(next(gen), "partial ")
            with self.assertRaises(chat.UsageError):
                next(gen)
        self.assertEqual(calls, ["openrouter"])  # nvidia never attempted

    def test_routed_stream_all_fail_aggregates_errors(self):
        calls = []
        specs, fake = self.fake_specs({"openrouter": "fail404", "nvidia": "empty"}, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            with self.assertRaises(chat.UsageError) as ctx:
                list(chat.routed_stream(specs, lambda s: [], notes=["openrouter:model skipped (no key)"]))
        msg = str(ctx.exception)
        self.assertIn("All route entries failed", msg)
        self.assertIn("404", msg)
        self.assertIn("empty response", msg)
        self.assertIn("skipped", msg)

    # -- pipe + CLI integration ----------------------------------------------
    def test_pipe_route_falls_back_to_demo(self):
        cfg = {"route": "openrouter:openrouter/free,demo"}
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            rc = chat.run_pipe_mode({"mode": "pending", "content": "Q: hi\n"}, cfg, None, None, out)
        events = [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]
        self.assertEqual(rc, 0)
        answer = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertIn("[demo mode", answer)

    def test_cli_route_single_demo_answers_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfgp = os.path.join(tmp, "config.txt")
            with open(cfgp, "w", encoding="utf-8") as fh:
                fh.write("route=demo\n")
            chatp = os.path.join(tmp, "chat.txt")
            with open(chatp, "w", encoding="utf-8") as fh:
                fh.write("Q: hello route\n")
            with unittest.mock.patch.dict(os.environ, {}, clear=True):
                rc = chat.main(["--config", cfgp, chatp])
            self.assertEqual(rc, 0)
            with open(chatp, encoding="utf-8") as fh:
                self.assertIn("A: [demo mode", fh.read())


    def test_route_alias_duplicates_deduped(self):
        cfg = {"route": "chatgpt:gpt-4o-mini,openai:gpt-4o-mini", "openai_key": "k"}
        specs, _ = self.resolve(cfg)
        self.assertEqual(len(specs), 1)
        self.assertEqual(specs[0]["name"], "openai")


    def test_routed_stream_falls_back_on_unexpected_exception(self):
        calls = []
        specs, _notes = self.resolve({
            "route": "openrouter:openrouter/free,nvidia:meta/llama-3.3-70b-instruct",
            "openrouter_key": "sk-or", "nvidia_key": "nvapi"})

        def fake_make_stream(spec, messages):
            calls.append(spec["name"])
            if spec["name"] == "openrouter":
                raise RuntimeError("socket exploded")  # not a UsageError
                yield
            yield "recovered"

        with unittest.mock.patch.object(chat, "make_stream", fake_make_stream):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "recovered")
        self.assertEqual(calls, ["openrouter", "nvidia"])

    def test_build_messages_total_char_cap_drops_oldest(self):
        spec = chat.resolve_provider({"provider": "demo", "max_turns": "0"})
        turns = [
            {"role": "user", "text": "u" * 70_000},
            {"role": "assistant", "text": "a" * 70_000},
            {"role": "user", "text": "now?"},
        ]
        messages = chat.build_messages(turns, spec)
        # Oldest dropped for size, then leading assistant dropped too.
        self.assertEqual(messages, [{"role": "user", "content": "now?"}])


class TestMultiAccount(unittest.TestCase):
    """Several API keys per provider (accounts): expansion + failover."""

    def resolve(self, cfg):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            return chat.resolve_route(cfg)

    def account_specs(self, behavior, calls):
        """2 OpenRouter models x 2 accounts + 1 NVIDIA, fake make_stream
        dispatched on (model, account). behavior values: '429' | '404' |
        'down' | 'slow' | list of chunks."""
        cfg = {
            "route": "openrouter:m/one,openrouter:m/two,nvidia:meta/llama-3.3-70b-instruct",
            "openrouter_keys": "or-k1,or-k2",
            "nvidia_key": "nv-k1",
        }
        specs, _ = self.resolve(cfg)

        def fake_make_stream(spec, messages):
            ident = (spec["model"], spec.get("account"))
            calls.append(ident)
            action = behavior[ident]
            if action == "429":
                raise chat.UsageError("OpenRouter returned HTTP 429: daily cap reached")
                yield  # unreachable; generator marker
            elif action == "404":
                raise chat.UsageError("OpenRouter returned HTTP 404: model gone")
                yield
            elif action == "down":
                raise chat.UsageError("Could not reach OpenRouter at https://x (Name or service not known). Check")
                yield
            elif action == "slow":
                raise chat.UsageError("Could not reach OpenRouter at https://x (timed out). Check")
                yield
            else:
                yield from action
        return specs, fake_make_stream

    # -- provider_keys -----------------------------------------------------
    def test_provider_keys_singular_plural_env_and_dedupe(self):
        cfg = {"openrouter_key": "k1", "openrouter_keys": "k2, k3 ,k1"}
        with unittest.mock.patch.dict(os.environ, {"OPENROUTER_API_KEYS": "k4,k2"}, clear=True):
            self.assertEqual(chat.provider_keys(cfg, "openrouter"), ["k1", "k2", "k3", "k4"])
        with unittest.mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "env1"}, clear=True):
            self.assertEqual(chat.provider_keys({}, "openrouter"), ["env1"])
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(chat.provider_keys({"api_key": "shared"}, "openrouter"), [])

    # -- route expansion -----------------------------------------------------
    def test_route_expands_each_entry_across_accounts_in_order(self):
        cfg = {"route": "openrouter:openrouter/free,nvidia:meta/llama-3.3-70b-instruct",
               "openrouter_keys": "k1,k2,k3", "nvidia_key": "nv1"}
        specs, _ = self.resolve(cfg)
        got = [(s["model"], s["api_key"], s.get("account")) for s in specs]
        self.assertEqual(got, [
            ("openrouter/free", "k1", 1),
            ("openrouter/free", "k2", 2),
            ("openrouter/free", "k3", 3),
            ("meta/llama-3.3-70b-instruct", "nv1", None),
        ])

    def test_free_preset_three_or_accounts_plus_nvidia(self):
        cfg = {"provider": "free", "openrouter_keys": "a,b,c", "nvidia_key": "nv"}
        specs, _ = self.resolve(cfg)
        first3 = specs[:3]
        self.assertEqual([s["model"] for s in first3], ["openrouter/free"] * 3)
        self.assertEqual([s["api_key"] for s in first3], ["a", "b", "c"])
        self.assertEqual([s["account"] for s in first3], [1, 2, 3])
        self.assertTrue(any(s["name"] == "nvidia" for s in specs))
        self.assertTrue(all(s.get("account") is None for s in specs if s["name"] == "nvidia"))

    def test_singular_key_is_account_1_and_plural_appends(self):
        cfg = {"route": "openrouter:openrouter/free",
               "openrouter_key": "first", "openrouter_keys": "second,third"}
        specs, _ = self.resolve(cfg)
        self.assertEqual([s["api_key"] for s in specs], ["first", "second", "third"])
        self.assertEqual([s["account"] for s in specs], [1, 2, 3])

    def test_shared_api_key_not_appended_when_provider_keys_exist(self):
        cfg = {"route": "openrouter:openrouter/free", "api_key": "shared",
               "openrouter_keys": "k1,k2"}
        specs, _ = self.resolve(cfg)
        self.assertEqual([s["api_key"] for s in specs], ["k1", "k2"])

    def test_legacy_single_provider_with_multiple_keys_expands(self):
        cfg = {"provider": "openrouter", "model": "openai/gpt-4o-mini",
               "openrouter_keys": "k1,k2"}
        specs, notes = self.resolve(cfg)
        self.assertEqual(len(specs), 2)
        self.assertEqual([s["account"] for s in specs], [1, 2])
        self.assertTrue(all(s["timeout"] == 60 for s in specs))
        self.assertEqual(notes, [])

    def test_env_plural_keys_expand_in_route(self):
        cfg = {"route": "openrouter:openrouter/free"}
        with unittest.mock.patch.dict(os.environ, {"OPENROUTER_API_KEYS": "e1,e2"}, clear=True):
            specs, _ = chat.resolve_route(cfg)
        self.assertEqual([s["api_key"] for s in specs], ["e1", "e2"])

    # -- routed_stream circuit breaker ---------------------------------------
    def test_429_skips_rest_of_same_account(self):
        calls = []
        behavior = {("m/one", 1): "429", ("m/one", 2): "429",
                    ("m/two", 1): ["never"], ("m/two", 2): ["never"],
                    ("meta/llama-3.3-70b-instruct", None): "429"}
        specs, fake = self.account_specs(behavior, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            with self.assertRaises(chat.UsageError) as ctx:
                list(chat.routed_stream(specs, lambda s: []))
        # m/two attempts never happened: both accounts already proven capped
        self.assertEqual(calls, [("m/one", 1), ("m/one", 2),
                                 ("meta/llama-3.3-70b-instruct", None)])
        msg = str(ctx.exception)
        self.assertIn("account 1", msg)
        self.assertIn("account 2", msg)
        self.assertIn("skipped (same account already failed", msg)

    def test_404_does_not_skip_account(self):
        calls = []
        behavior = {("m/one", 1): "404", ("m/one", 2): "404",
                    ("m/two", 1): ["a", "b"], ("m/two", 2): ["never"],
                    ("meta/llama-3.3-70b-instruct", None): ["never"]}
        specs, fake = self.account_specs(behavior, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "ab")
        self.assertEqual(calls, [("m/one", 1), ("m/one", 2), ("m/two", 1)])
        self.assertTrue(specs[2].get("used"))

    def test_unreachable_host_skips_provider_but_not_others(self):
        calls = []
        behavior = {("m/one", 1): "down", ("m/one", 2): ["never"],
                    ("m/two", 1): ["never"], ("m/two", 2): ["never"],
                    ("meta/llama-3.3-70b-instruct", None): ["ok"]}
        specs, fake = self.account_specs(behavior, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "ok")
        self.assertEqual(calls, [("m/one", 1), ("meta/llama-3.3-70b-instruct", None)])

    def test_timeout_does_not_skip_provider(self):
        calls = []
        behavior = {("m/one", 1): "slow", ("m/one", 2): ["via acct2"],
                    ("m/two", 1): ["never"], ("m/two", 2): ["never"],
                    ("meta/llama-3.3-70b-instruct", None): ["never"]}
        specs, fake = self.account_specs(behavior, calls)
        with unittest.mock.patch.object(chat, "make_stream", fake):
            out = "".join(chat.routed_stream(specs, lambda s: []))
        self.assertEqual(out, "via acct2")
        self.assertEqual(calls, [("m/one", 1), ("m/one", 2)])

    def test_pipe_multi_account_fallback(self):
        cfg = {"route": "openrouter:openrouter/free,openrouter:backup/model,demo",
               "openrouter_keys": "dead-key,also-dead"}
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            rc = chat.run_pipe_mode({"mode": "pending", "content": "Q: hi\n"}, cfg, None, None, out)
        events = [json.loads(l) for l in out.getvalue().splitlines() if l.strip()]
        self.assertEqual(rc, 0)
        answer = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertIn("[demo mode", answer)


class TestWatchMode(unittest.TestCase):
    """Zero-install --watch: roots, filtering, save->answer loop."""

    def demo_stream_for(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            specs, notes = chat.resolve_route({"route": "demo"})
        return chat.stream_factory(specs, notes)

    def test_roots_from_args_then_config_skipping_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a"); b = os.path.join(tmp, "b")
            os.mkdir(a); os.mkdir(b)
            cfg = {"watch": f"{b}, {tmp}/nope,"}
            self.assertEqual(chat.default_watch_roots(cfg, [a]), [a, b])
            self.assertEqual(chat.default_watch_roots(cfg, []), [b])

    def test_roots_default_user_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("Desktop", "Documents", "Downloads"):
                os.mkdir(os.path.join(tmp, name))
            with unittest.mock.patch.dict(os.environ, {"HOME": tmp}, clear=True):
                roots = chat.default_watch_roots({})
            self.assertEqual(roots, [os.path.join(tmp, n)
                                     for n in ("Desktop", "Documents", "Downloads")])

    def test_iter_watch_files_filters_junk(self):
        with tempfile.TemporaryDirectory() as tmp:
            def touch(rel):
                path = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("x")
                return path
            keep = {touch("notes.txt"), touch("code.py"), touch("sub/deep.md")}
            touch("data.json")                 # not a chat format
            touch("node_modules/pkg/readme.txt")
            touch(".hidden/secret.txt")
            big = touch("big.log")
            with open(big, "r+b") as fh:
                fh.truncate(chat.WATCH_MAX_BYTES + 1)
            self.assertEqual(set(chat.iter_watch_files([tmp])), keep)

    def test_answer_pending_file_true_then_false(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Q: hello watcher\n")
            stream_for = self.demo_stream_for()
            self.assertTrue(chat.answer_pending_file(path, stream_for))
            with open(path, encoding="utf-8") as fh:
                self.assertIn("A: [demo mode", fh.read())
            self.assertFalse(chat.answer_pending_file(path, stream_for))

    def test_run_watch_answers_file_saved_after_start(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            stop = threading.Event()
            thread = threading.Thread(
                target=chat.run_watch,
                args=({}, self.demo_stream_for(), [tmp]),
                kwargs=dict(interval=0.05, settle=0.15, stop_event=stop,
                            log=lambda msg: None),
                daemon=True,
            )
            thread.start()
            try:
                time.sleep(0.3)  # let the watcher baseline the empty folder
                notes = os.path.join(tmp, "notes.txt")
                with open(notes, "w", encoding="utf-8") as fh:
                    fh.write("Q: hello watcher\n")
                other = os.path.join(tmp, "plain.txt")
                with open(other, "w", encoding="utf-8") as fh:
                    fh.write("no question here\n")
                deadline = time.time() + 4
                answered = False
                while time.time() < deadline:
                    with open(notes, encoding="utf-8") as fh:
                        if "A: [demo mode" in fh.read():
                            answered = True
                            break
                    time.sleep(0.05)
                self.assertTrue(answered, "watcher never answered the saved file")
            finally:
                stop.set()
                thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
            with open(other, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "no question here\n")


    def test_run_watch_stop_file_stops_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            stop_path = os.path.join(tmp, ".watch-stop")
            with open(stop_path, "w", encoding="utf-8") as fh:
                fh.write("")
            logs = []
            rc = chat.run_watch({}, self.demo_stream_for(), [tmp], interval=0.05,
                                settle=0.15, stop_file=stop_path, log=logs.append)
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.exists(stop_path))
            self.assertTrue(any("stopped" in m for m in logs))


    def test_iter_skips_dotfiles_and_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("real.txt", ".hidden.txt", "~$lock.docx.txt", ".DS_Store"):
                with open(os.path.join(tmp, name), "w", encoding="utf-8") as fh:
                    fh.write("Q: hi\n")
            found = [os.path.basename(p) for p in chat.iter_watch_files([tmp])]
            self.assertEqual(found, ["real.txt"])

    def test_relative_watch_roots_resolve_against_config_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "school")
            os.mkdir(sub)
            cfg = {"watch": "school", "_config_path": os.path.join(tmp, "config.txt")}
            self.assertEqual(chat.default_watch_roots(cfg), [sub])

    def test_answer_pending_file_latin1_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "wb") as fh:
                fh.write("Q: café fermé?\n".encode("cp1252"))
            self.assertTrue(chat.answer_pending_file(path, self.demo_stream_for()))
            with open(path, "rb") as fh:  # original cp1252 bytes stay untouched
                self.assertIn("A: [demo mode", fh.read().decode("cp1252"))

    def test_watch_lock_fresh_blocks_and_stale_takes_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = os.path.join(tmp, ".watch.lock")
            with open(lock, "w", encoding="utf-8") as fh:
                fh.write("12345")
            logs = []
            rc = chat.run_watch({}, self.demo_stream_for(), [tmp], interval=0.05,
                                lock_file=lock, log=logs.append)
            self.assertEqual(rc, 1)
            self.assertTrue(any("already running" in m for m in logs))
            old = time.time() - 3600
            os.utime(lock, (old, old))
            rc = chat.run_watch({}, self.demo_stream_for(), [tmp], interval=0.05,
                                max_ticks=1, lock_file=lock, log=lambda m: None)
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.exists(lock))  # released on clean exit

    def test_append_watch_log_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".watch.log")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x" * 50)
            chat.append_watch_log(path, "fresh line", max_bytes=10)
            with open(path + ".old", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "x" * 50)
            with open(path, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "fresh line\n")


    def test_stale_stop_file_cleared_by_new_lock_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            stop_path = os.path.join(tmp, ".watch-stop")
            lock = os.path.join(tmp, ".watch.lock")
            with open(stop_path, "w", encoding="utf-8") as fh:
                fh.write("")
            logs = []
            rc = chat.run_watch({}, self.demo_stream_for(), [tmp], interval=0.05,
                                max_ticks=1, stop_file=stop_path, lock_file=lock,
                                log=logs.append)
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.exists(stop_path))
            self.assertFalse(any("stopped" in m for m in logs))

    def test_whitespace_only_answer_marked_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Q: hi\n")
            chat.answer_into_file(path, "\nA: ", lambda: iter(["  \n "]), "\n", "")
            with open(path, encoding="utf-8") as fh:
                self.assertIn("(empty response from the model)", fh.read())


@unittest.skipUnless(shutil.which("sh"), "needs sh")
class TestLinuxAutostart(unittest.TestCase):
    """install-autostart.sh: XDG files + helper stick discovery."""

    def test_installer_helper_discovery_and_remove(self):
        import subprocess
        repo = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            pend = os.path.join(tmp, "media", "testuser", "USB", "PendriveAI")
            os.makedirs(pend)
            marker = os.path.join(tmp, "launched")
            for name in ("chat.py", "config.txt"):
                with open(os.path.join(pend, name), "w", encoding="utf-8") as fh:
                    fh.write("")
            with open(os.path.join(pend, "watch-quiet.sh"), "w", encoding="utf-8") as fh:
                fh.write(f'#!/bin/sh\ntouch "{marker}"\n')
            shutil.copy(os.path.join(repo, "install-autostart.sh"), pend)
            env = dict(os.environ, HOME=home, USER="testuser")
            env.pop("XDG_CONFIG_HOME", None)
            script = os.path.join(pend, "install-autostart.sh")
            r = subprocess.run(["sh", script], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            auto = os.path.join(home, ".config", "autostart")
            desktop = os.path.join(auto, "pendrive-ai-watcher.desktop")
            helper = os.path.join(auto, "pendrive-ai-watch-loop.sh")
            rel = os.path.join(auto, "pendrive-ai-watch-loop.rel")
            for path in (desktop, helper, rel):
                self.assertTrue(os.path.isfile(path), path)
            with open(rel, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "/PendriveAI/")
            bases = os.path.join(tmp, "media", "testuser")
            env2 = dict(env, PENDRIVE_AI_MOUNT_BASES=bases)
            r = subprocess.run(["sh", helper], env=env2, capture_output=True, text=True, timeout=15)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.isfile(marker))  # helper found the stick + launched watcher
            r = subprocess.run(["sh", script, "-Remove"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            for path in (desktop, helper, rel):
                self.assertFalse(os.path.exists(path), path)


    def test_answer_into_file_records_unexpected_errors_with_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Q: hi\n")

            def boom():
                yield "partial"
                raise RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                chat.answer_into_file(path, "\nA: ", boom, "\n", "")
            with open(path, encoding="utf-8") as fh:
                content = fh.read()
            self.assertIn("(error: boom)", content)
            self.assertTrue(content.rstrip().endswith("Q:"), content)
            # ...and the file stays parseable with no phantom pending turn
            self.assertIsNone(chat.pending_turn(chat.parse_turns(content)))


class TestCommentMarkers(unittest.TestCase):
    def test_hash_comment_markers_in_python_files(self):
        turns = chat.parse_turns("# Q: what does this do?\n\n# A: it prints hello.\n")
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertEqual(chat.pending_question(turns), None)

    def test_slash_comment_markers_and_pending(self):
        turns = chat.parse_turns("// Q: explain this function\n")
        self.assertEqual(chat.pending_question(turns), "explain this function")


class TestPipeMode(unittest.TestCase):
    def run_pipe(self, request):
        out = io.StringIO()
        rc = chat.run_pipe_mode(request, {"provider": "demo"}, None, None, out)
        events = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        return rc, events

    def test_pipe_pending_streams_deltas_then_done(self):
        rc, events = self.run_pipe({"mode": "pending", "content": "Q: hi there\n"})
        self.assertEqual(rc, 0)
        self.assertEqual(events[-1]["type"], "done")
        answer = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertIn("[demo mode", answer)
        self.assertIn("hi there", answer)

    def test_pipe_preserves_leading_whitespace_before_content(self):
        out = io.StringIO()
        with unittest.mock.patch.object(
            chat, "make_stream", return_value=iter(["  ", "\n", "answer"])
        ):
            rc = chat.run_pipe_mode(
                {"mode": "pending", "content": "Q: hi"},
                {"provider": "demo"}, None, None, out,
            )
        self.assertEqual(rc, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(
            "".join(event["text"] for event in events if event["type"] == "delta"),
            "  \nanswer",
        )

    def test_pipe_pending_without_question_is_error_event(self):
        rc, events = self.run_pipe({"mode": "pending", "content": "Q: done?\n\nA: yes.\n"})
        self.assertEqual(rc, 1)
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("No unanswered Q", events[-1]["message"])

    def test_pipe_text_mode(self):
        rc, events = self.run_pipe({"mode": "text", "content": "", "text": "why is the sky blue?"})
        self.assertEqual(rc, 0)
        answer = "".join(e["text"] for e in events if e["type"] == "delta")
        self.assertIn("why is the sky blue?", answer)

    def test_pipe_unknown_mode_is_error_event(self):
        rc, events = self.run_pipe({"mode": "bogus", "content": ""})
        self.assertEqual(rc, 1)
        self.assertEqual(events[-1]["type"], "error")


class TestCompleteMode(unittest.TestCase):
    def test_complete_messages_carry_instruction_and_context(self):
        spec = chat.resolve_provider({"provider": "demo"})
        msgs = chat.build_complete_messages(spec, {
            "instruction": "sort by second element",
            "fileName": "app.py",
            "codeBefore": "items = [(1, 2)]\n",
            "selection": "items.sort()",
            "codeAfter": "print(items)\n",
        })
        body = msgs[0]["content"]
        self.assertIn("sort by second element", body)
        self.assertIn("items.sort()", body)
        self.assertIn("do not repeat it", body)
        self.assertTrue(all(m["role"] == "user" for m in msgs))

    def test_strip_code_fences_streaming(self):
        chunks = ["```python\nprint(1\n", ")\n``", "`"]
        self.assertEqual("".join(chat.strip_code_fences(iter(chunks))), "print(1\n)\n")

    def test_strip_code_fences_noop_without_fences(self):
        chunks = ["print(1)\n", "print(2)\n"]
        self.assertEqual("".join(chat.strip_code_fences(iter(chunks))), "print(1)\nprint(2)\n")

    def test_strip_code_fences_single_chunk(self):
        chunks = ["```\ncode```"]
        self.assertEqual("".join(chat.strip_code_fences(iter(chunks))), "code")


class FakeResponse:
    """Minimal stand-in for an HTTPResponse: context manager + line iterator."""
    def __init__(self, lines):
        self._lines = lines
        self.request = None
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def __iter__(self):
        return iter(self._lines)


def fake_urlopen_factory(lines, captured):
    def _fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.headers)
        captured["body"] = req.data
        return FakeResponse(lines)
    return _fake_urlopen


class TestStreamingProviders(unittest.TestCase):
    """Prove the SSE parsers + request shape with a mocked urlopen."""

    def test_openai_compatible_sse(self):
        lines = [
            b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n',
            b'data: {"choices":[{"delta":{"content":"world"}}]}\n',
            b"data: [DONE]\n",
        ]
        captured = {}
        spec = chat.resolve_provider({"provider": "openrouter", "api_key": "sk-test"})
        with unittest.mock.patch.object(chat.urllib.request, "urlopen",
                                         fake_urlopen_factory(lines, captured)):
            out = "".join(chat.stream_openai_compat(spec, [{"role": "user", "content": "hi"}]))
        self.assertEqual(out, "Hello world")
        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer sk-test")

    def test_anthropic_native_sse(self):
        lines = [
            b"event: content_block_delta\n",
            b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hello "}}\n',
            b'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Claude"}}\n',
            b'data: {"type":"message_stop"}\n',
        ]
        captured = {}
        spec = chat.resolve_provider({"provider": "anthropic", "api_key": "sk-ant-test"})
        with unittest.mock.patch.object(chat.urllib.request, "urlopen",
                                         fake_urlopen_factory(lines, captured)):
            out = "".join(chat.stream_anthropic(spec, [{"role": "user", "content": "hi"}]))
        self.assertEqual(out, "Hello Claude")
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(captured["headers"]["X-api-key"], "sk-ant-test")

    def test_http_error_becomes_friendly_message(self):
        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {},
                                         io.BytesIO(b'{"error":"bad key"}'))
        spec = chat.resolve_provider({"provider": "openai", "api_key": "sk-bad"})
        with unittest.mock.patch.object(chat.urllib.request, "urlopen", boom):
            with self.assertRaises(chat.UsageError) as ctx:
                list(chat.stream_openai_compat(spec, [{"role": "user", "content": "hi"}]))
        self.assertIn("401", str(ctx.exception))
        self.assertIn("bad key", str(ctx.exception))



class TestProductionHardening(unittest.TestCase):
    """Regression tests for the adversarial production-hardening pass."""

    def test_explicit_missing_config_is_an_error_not_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "typo.txt")
            with unittest.mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(chat.UsageError):
                    chat.load_config(missing)

    def test_placeholder_key_fails_locally_but_demo_still_works(self):
        with self.assertRaises(chat.UsageError):
            chat.resolve_provider({"provider": "openai", "api_key": "PASTE_YOUR_API_KEY_HERE"})
        spec = chat.resolve_provider({"provider": "demo", "api_key": "PASTE_YOUR_API_KEY_HERE"})
        self.assertEqual(spec["api_key"], "")

    def test_valid_specific_key_overrides_stale_shared_placeholder(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            spec = chat.resolve_provider({
                "provider": "openrouter",
                "api_key": "PASTE_YOUR_API_KEY_HERE",
                "openrouter_key": "sk-real",
            })
        self.assertEqual(spec["api_key"], "sk-real")

    def test_legacy_provider_specific_key_is_used(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            specs, _ = chat.resolve_route({"provider": "openrouter", "openrouter_key": "sk-real"})
        self.assertEqual(specs[0]["api_key"], "sk-real")

    def test_route_cli_model_and_provider_overrides_win(self):
        cfg = {"route": "openrouter:openrouter/free,demo", "openrouter_key": "k"}
        with unittest.mock.patch.dict(os.environ, {}, clear=True):
            specs, _ = chat.resolve_route(cfg, cli_model="override/model")
            self.assertEqual(specs[0]["model"], "override/model")
            specs, _ = chat.resolve_route(cfg, cli_provider="demo")
            self.assertEqual([s["name"] for s in specs], ["demo"])

    def test_anthropic_temperature_uses_its_api_maximum(self):
        spec = chat.resolve_provider({"provider": "anthropic", "api_key": "x", "temperature": "1.5"})
        self.assertEqual(spec["temperature"], 1.0)

    def test_non_finite_watch_interval_is_normalized(self):
        import math
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.object(chat.time, "sleep") as sleep:
            rc = chat.run_watch({}, None, [tmp], interval=float("nan"), max_ticks=1,
                                log=lambda message: None)
        self.assertEqual(rc, 0)
        self.assertTrue(math.isfinite(sleep.call_args[0][0]))

    def test_pipe_rejects_non_object_and_non_string_fields(self):
        for request in ([1, 2], {"mode": "pending", "content": 42}):
            out = io.StringIO()
            rc = chat.run_pipe_mode(request, {"provider": "demo"}, None, None, out)
            self.assertEqual(rc, 1)
            events = [json.loads(line) for line in out.getvalue().splitlines()]
            self.assertEqual(events[-1]["type"], "error")
            self.assertNotIn("AttributeError", events[-1]["message"])

    def test_sse_error_events_are_not_silent_empty_answers(self):
        cases = [
            ("openai", b'data: {"error":{"message":"bad quota","code":429}}\n', "429"),
            ("anthropic", b'data: {"type":"error","error":{"message":"Overloaded"}}\n', "Overloaded"),
        ]
        for provider, payload, expected in cases:
            spec = chat.resolve_provider({"provider": provider, "api_key": "x"})
            with unittest.mock.patch.object(chat, "_request", return_value=io.BytesIO(payload)):
                with self.assertRaises(chat.UsageError) as ctx:
                    list(chat.make_stream(spec, [{"role": "user", "content": "hi"}]))
            self.assertIn(expected, str(ctx.exception))

    def test_pretty_json_and_multiline_sse_are_decoded(self):
        spec = chat.resolve_provider({"provider": "openai", "api_key": "x"})
        pretty = io.BytesIO(b'{\n  "choices": [{"message": {"content": "pretty answer"}}]\n}\n')
        with unittest.mock.patch.object(chat, "_request", return_value=pretty):
            self.assertEqual("".join(chat.stream_openai_compat(spec, [])), "pretty answer")
        sse = io.BytesIO(
            b'data: {\n'
            b'data:   "choices": [{"delta": {"content": "split answer"}}]\n'
            b'data: }\n'
            b'data: [DONE]\n'
        )
        with unittest.mock.patch.object(chat, "_request", return_value=sse):
            self.assertEqual("".join(chat.stream_openai_compat(spec, [])), "split answer")

    def test_malformed_sse_is_an_error(self):
        spec = chat.resolve_provider({"provider": "openai", "api_key": "x"})
        with unittest.mock.patch.object(chat, "_request", return_value=io.BytesIO(b"data: not-json\n")):
            with self.assertRaises(chat.UsageError):
                list(chat.stream_openai_compat(spec, []))

    def test_single_line_fences_do_not_drop_code(self):
        for chunks, expected in [
            (["```x=1```"], "x=1"),
            (["```python x=1"], "x=1"),
            (["```x=1```\n"], "x=1"),
        ]:
            self.assertEqual("".join(chat.strip_code_fences(iter(chunks))), expected)

    def test_single_oversized_turn_is_bounded(self):
        spec = chat.resolve_provider({"provider": "demo", "max_turns": "0"})
        messages = chat.build_messages([{"role": "user", "text": "x" * 200000}], spec)
        self.assertLessEqual(len(messages[0]["content"]), chat.MAX_HISTORY_CHARS)
        self.assertIn("truncated", messages[0]["content"])

    def test_multiline_error_keeps_python_valid_and_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# Q: hi\n")

            def boom():
                yield "partial"
                raise chat.UsageError("all failed:\n  - first\n  - second")

            with self.assertRaises(chat.UsageError):
                chat.answer_into_file(path, "\n# A: ", boom, "\n", "# ")
            content = read_text(path)
            compile(content, path, "exec")
            self.assertTrue(content.rstrip().endswith("Q:"))
            self.assertIsNone(chat.pending_turn(chat.parse_turns(content)))

    def test_keyboard_interrupt_returns_130_and_restores_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# Q: hi\n")

            def interrupted(spec, messages):
                yield "partial"
                raise KeyboardInterrupt()

            with unittest.mock.patch.object(chat, "stream_demo", interrupted):
                rc = chat.main(["--demo", path])
            self.assertEqual(rc, 130)
            content = read_text(path)
            compile(content, path, "exec")
            self.assertTrue(content.rstrip().endswith("Q:"))

    def test_html_markers_are_closed_and_markup_is_not_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "page.html")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("<!-- Q: hello? --> <p>same-line markup</p>\n<p>markup stays here</p>\n")
            self.assertEqual(chat.pending_question(chat.parse_turns(read_text(path))), "hello?")
            self.assertEqual(chat.main(["--demo", path]), 0)
            content = read_text(path)
            self.assertEqual(content.count("<!--"), content.count("-->"))
            turns = chat.parse_turns(content)
            self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
            self.assertNotIn("<p>markup", turns[0]["text"])
            self.assertNotIn("same-line markup", turns[0]["text"])

    def test_html_error_cannot_leave_an_unclosed_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "page.html")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("<!-- Q: hi -->\n")

            def boom():
                raise RuntimeError("bad\nQ: fake")

            with self.assertRaises(RuntimeError):
                chat.answer_into_file(path, "\n<!-- A: ", boom, "\n", "<!-- ")
            content = read_text(path)
            self.assertEqual(content.count("<!--"), content.count("-->"))
            self.assertIsNone(chat.pending_turn(chat.parse_turns(content)))

    def test_multiline_text_question_stays_commented_and_neutralized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("")
            rc = chat.main(["--demo", "--text", "first\nQ: injected\nthird", path])
            self.assertEqual(rc, 0)
            content = read_text(path)
            compile(content, path, "exec")
            self.assertIn("\u200bQ: injected", content)

    def test_crlf_answer_stream_uses_crlf(self):
        output = "".join(chat.prefix_stream(iter(["a\nb"]), "# ", "\r\n"))
        self.assertNotIn("\n", output.replace("\r\n", ""))

    def test_completion_does_not_neutralize_code_markers(self):
        out = io.StringIO()
        request = {"mode": "complete", "instruction": "return code", "codeBefore": "", "selection": "", "codeAfter": ""}
        with unittest.mock.patch.object(
            chat, "make_stream", return_value=iter(["Q: this is code\rA: also code\r"])
        ):
            rc = chat.run_pipe_mode(request, {"provider": "demo"}, None, None, out)
        self.assertEqual(rc, 0)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        deltas = [event["text"] for event in events if event["type"] == "delta"]
        self.assertEqual("".join(deltas), "Q: this is code\nA: also code\n")
        self.assertNotIn("\u200b", "".join(deltas))

    def test_unbounded_leading_whitespace_is_rejected(self):
        out = io.StringIO()
        with unittest.mock.patch.object(chat, "make_stream", return_value=iter([" " * 5000])):
            rc = chat.run_pipe_mode(
                {"mode": "pending", "content": "Q: hi"},
                {"provider": "demo"}, None, None, out,
            )
        self.assertEqual(rc, 1)
        self.assertIn("only whitespace", out.getvalue())

    def test_empty_pipe_response_is_an_error(self):
        out = io.StringIO()
        with unittest.mock.patch.object(chat, "make_stream", return_value=iter(["  \n "])):
            rc = chat.run_pipe_mode({"mode": "pending", "content": "Q: hi"},
                                    {"provider": "demo"}, None, None, out)
        self.assertEqual(rc, 1)
        events = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("empty response", events[-1]["message"])

    def test_free_model_parser_tolerates_malformed_payloads(self):
        self.assertEqual(chat.parse_openrouter_free_models({"data": {}}), [])
        self.assertEqual(chat.parse_openrouter_free_models({"data": [None, {"id": "x:free", "context_length": "bad"}]}), [])

    def test_watch_lock_is_released_when_startup_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = os.path.join(tmp, ".watch.lock")

            def bad_log(message):
                raise RuntimeError("log failed")

            with self.assertRaises(RuntimeError):
                chat.run_watch({}, None, [tmp], lock_file=lock, log=bad_log)
            self.assertFalse(os.path.exists(lock))



class TestEncodingAndProtocolEdges(unittest.TestCase):
    def test_code_filename_comment_defaults(self):
        self.assertEqual(chat.default_comment_prefix("Dockerfile"), "# ")
        self.assertEqual(chat.default_comment_prefix("Makefile"), "# ")
        self.assertEqual(chat.default_comment_prefix("script.ps1"), "# ")
        self.assertEqual(chat.default_comment_prefix("source.cxx"), "// ")
        self.assertEqual(chat.default_comment_prefix("notes"), "")

    def test_bare_question_in_code_is_rejected_without_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            original = "Q: hello\n"
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(original)
            errors = io.StringIO()
            with unittest.mock.patch("sys.stderr", errors):
                self.assertEqual(chat.main(["--demo", path]), 1)
            self.assertIn("# Q:", errors.getvalue())
            self.assertEqual(read_text(path), original)

    def test_cp1252_file_is_appended_in_same_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            original = "Q: café?\n".encode("cp1252")
            with open(path, "wb") as fh:
                fh.write(original)
            self.assertEqual(chat.main(["--demo", path]), 0)
            with open(path, "rb") as fh:
                raw = fh.read()
            self.assertTrue(raw.startswith(original))
            self.assertIn("café", raw.decode("cp1252"))
            self.assertNotIn("\ufffd", raw.decode("cp1252"))

    def test_unencodable_answer_is_an_error_not_silent_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "wb") as fh:
                fh.write(b"Q: hello\n")

            def answer():
                yield "emoji: \U0001f600"

            with self.assertRaises(chat.UsageError):
                chat.answer_into_file(path, "\nA: ", answer, "\n", "", "cp1252")
            with open(path, "rb") as fh:
                raw = fh.read()
            self.assertIn(b"not supported", raw)
            self.assertNotIn(b"emoji:", raw)

    def test_file_read_has_a_bounded_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "large.txt")
            with open(path, "wb") as fh:
                fh.write(b"123456")
            with self.assertRaises(chat.UsageError):
                chat.read_text_file(path, max_bytes=4)

    def test_invalid_legacy_bytes_are_rejected_not_replaced(self):
        with self.assertRaises(UnicodeDecodeError):
            chat._decode_file_bytes(b"Q: invalid\n\x81")

    def test_utf16_file_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "wb") as fh:
                fh.write(b"\xff\xfe" + "Q: hello?\n".encode("utf-16-le"))
            self.assertEqual(chat.main(["--demo", path]), 0)
            content, encoding = chat.read_text_file(path)
            self.assertEqual(encoding, "utf-16-le")
            self.assertIn("A: [demo mode", content)
            self.assertEqual([t["role"] for t in chat.parse_turns(content)], ["user", "assistant"])

    def test_cr_only_sse_and_split_utf8(self):
        spec = chat.resolve_provider({"provider": "openai", "api_key": "x"})
        payload = b'data: {"choices":[{"delta":{"content":"a"}}]}\rdata: [DONE]\r'
        with unittest.mock.patch.object(chat, "_request", return_value=io.BytesIO(payload)):
            self.assertEqual("".join(chat.stream_openai_compat(spec, [])), "a")
        data = 'data: {"choices":[{"delta":{"content":"नमस्ते"}}]}\n'.encode("utf-8")
        cut = data.index("न".encode("utf-8")) + 1

        class Chunks:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def __iter__(self):
                return iter([data[:cut], data[cut:]])

        with unittest.mock.patch.object(chat, "_request", return_value=Chunks()):
            self.assertEqual("".join(chat.stream_openai_compat(spec, [])), "नमस्ते")

    def test_cr_only_model_output_is_formatted_as_comment_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# Q: hello\n")

            def answer():
                yield "first\rsecond\r\nthird\rfourth"

            chat.answer_into_file(path, "\n# A: ", answer, "\n", "# ")
            content = read_text(path)
            self.assertIn("# A: first\n# second\n# third\n# fourth", content)
            compile(content, path, "exec")

    def test_file_append_preserves_leading_answer_whitespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "notes.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("Q: hi\n")
            chat.answer_into_file(
                path, "\nA: ", lambda: iter(["  ", "\n", "  x"]), "\n", ""
            )
            content = read_text(path)
            self.assertIn("\n  x", content)

    def test_cr_only_file_keeps_cr_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "app.py")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("# Q: hello\r")
            self.assertEqual(chat.main(["--demo", path]), 0)
            with open(path, encoding="utf-8", newline="") as fh:
                content = fh.read()
            self.assertNotIn("\n", content)
            self.assertIn("# A:", content)
            self.assertTrue(content.rstrip("\r ").endswith("# Q:"))
            compile(content, path, "exec")

    def test_split_crlf_is_one_newline(self):
        chunks = iter(["a\r", "\nb", "\rc", "\r"])
        self.assertEqual("".join(chat._normalized_chunks(chunks)), "a\nb\nc\n")

    def test_html_double_hyphens_cannot_inject_markup(self):
        for value in ("-->", "--", "---", "---->", "a--b --> Q: fake"):
            self.assertNotIn("--", chat._safe_comment_text(value))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "page.html")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("<!-- Q: hi -->\n")

            def answer():
                yield "a---b ----> Q: fake"

            chat.answer_into_file(path, "\n<!-- A: ", answer, "\n", "<!-- ")
            content = read_text(path)
            self.assertEqual(content.count("<!--"), content.count("-->"))
            self.assertIn("- -", content)
            self.assertIsNone(chat.pending_turn(chat.parse_turns(content)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
