"""Contract checks for proxy chat verification, without a model or network."""

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from scripts import smoke


def event(payload):
    return f"data: {json.dumps(payload)}\n\n"


def answer(content):
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


HEADERS = {"content-type": "text/event-stream; charset=utf-8"}
TEXT = event({"choices": [{"delta": {"content": "ok"}}]})
DONE = "data: [DONE]\n\n"


class SmokeInferenceTests(unittest.TestCase):
    def test_json_requires_nonblank_assistant_text(self):
        self.assertEqual(smoke.json_chat_status(200, answer("ok")), "ok")
        for body in (
            None, [], {}, {"choices": {}}, {"choices": [None]},
            {"choices": [{"message": "wrong"}]},
            {"choices": [{"message": {"role": "user", "content": "echo"}}]},
            answer(None), answer([]), answer(123), answer(" \t\n"),
            {**answer("partial"), "error": {"message": "private"}},
        ):
            with self.subTest(body=body):
                result = smoke.json_chat_status(200, body)
                self.assertNotEqual(result, "ok")
                self.assertNotIn("private", result)

    def test_stream_accepts_control_events_and_multiline_data(self):
        raw = (
            ": heartbeat\n\n"
            + event({"choices": [{"delta": {"role": "assistant", "content": None}}]})
            + 'data: {"choices":\ndata: [{"delta":{"content":"sí"}}]}\n\n'
            + event({"choices": [{"delta": {}, "finish_reason": "stop"}]})
            + event({"choices": [], "usage": {"total_tokens": 10}})
            + DONE + ": keepalive\n\n"
        ).replace("\n", "\r\n")
        self.assertEqual(smoke.parse_sse(raw)["content"], "sí")
        self.assertEqual(smoke.sse_stream_status(200, HEADERS, raw), "ok")
        self.assertEqual(smoke.sse_stream_status(200, HEADERS, event(answer("ok")) + DONE), "ok")

    def test_stream_rejects_empty_or_corrupt_answers(self):
        for raw in (
            "", DONE, TEXT, TEXT + DONE.rstrip(), TEXT + DONE + DONE, DONE + TEXT,
            TEXT + DONE + TEXT, TEXT + "data: broken\n\n" + DONE,
            TEXT + "event: error\ndata: {}\n\n" + DONE,
            event({"error": {"message": "private"}}) + DONE,
            TEXT + event({"error": {"message": "private"}}) + DONE,
            event({"choices": [], "usage": {}}) + DONE,
            event({"choices": [{"delta": {"role": "assistant"}}]}) + DONE,
            event({"choices": [{"finish_reason": "stop"}]}) + DONE,
            event(answer(" \n")) + DONE,
        ):
            with self.subTest(raw=raw):
                result = smoke.sse_stream_status(200, HEADERS, raw)
                self.assertNotEqual(result, "ok")
                self.assertNotIn("private", result)

    def test_bad_chunks_cannot_hide_between_text_and_done(self):
        for item in (
            None, [], {}, {"choices": {}}, {"choices": [None]},
            {"choices": [{"delta": "invalid"}]},
            {"choices": [{"delta": {"content": ["invalid"]}}]},
            {"choices": [{"message": {"role": "user", "content": "echo"}}]},
        ):
            with self.subTest(item=item):
                raw = TEXT + event(item) + DONE
                self.assertNotEqual(smoke.sse_stream_status(200, HEADERS, raw), "ok")

    def test_status_and_media_type(self):
        for status in (401, 503):
            self.assertIn(str(status), smoke.json_chat_status(status, answer("ok")))
            self.assertIn(str(status), smoke.sse_stream_status(status, HEADERS, TEXT + DONE))
        for media_type in ("application/json", "text/event-stream-invalid"):
            headers = {"Content-Type": media_type}
            self.assertNotEqual(smoke.sse_stream_status(200, headers, TEXT + DONE), "ok")

    def test_smoke_exit_code_covers_json_stream_and_vision(self):
        models = {"data": [{"id": "local"}]}
        valid = answer("ok")
        for chat, stream, vision, expected in (
            (valid, TEXT + DONE, valid, 0),
            (answer(" "), TEXT + DONE, valid, 1),
            (valid, event({"error": "private"}) + DONE, valid, 1),
            (valid, TEXT + DONE, {"choices": [None]}, 1),
        ):
            with (
                self.subTest(chat=chat, stream=stream, vision=vision),
                patch.object(smoke, "_wait_backend_ready", return_value=True),
                patch.object(smoke, "http_get_json", side_effect=[
                    (200, {"status": "ok"}), (200, models), (200, models),
                ]),
                patch.object(smoke, "http_post_json", side_effect=[(200, chat), (200, vision)]),
                patch.object(smoke, "http_post_stream", return_value=(200, HEADERS, stream)),
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(smoke.run_happy_path(vision=True), expected)
                self.assertEqual("SMOKE PASSED" in out.getvalue(), expected == 0)
                self.assertNotIn("private", out.getvalue())
