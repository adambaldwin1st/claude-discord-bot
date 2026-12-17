import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lambda"))
sys.modules.setdefault("boto3", mock.MagicMock())
import handler  # noqa: E402


def event(body, headers=None, method="POST"):
    return {"httpMethod": method, "headers": {"Authorization": "Bearer s3cret"} if headers is None else headers,
            "body": json.dumps(body) if body is not None else ""}


class HandlerTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(handler, "get_secret", return_value="s3cret")
        p.start()
        self.addCleanup(p.stop)

    def call(self, body, **kw):
        r = handler.lambda_handler(event(body, **kw), None)
        return r["statusCode"], (json.loads(r["body"]) if r["body"] else None)

    def test_rejects_missing_or_wrong_secret(self):
        self.assertEqual(self.call({}, headers={})[0], 401)
        self.assertEqual(self.call({}, headers={"Authorization": "Bearer nope"})[0], 401)

    def test_accepts_x_api_key(self):
        s, b = self.call({"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"X-Api-Key": "s3cret"})
        self.assertEqual((s, b["result"]), (200, {}))

    def test_get_not_allowed(self):
        self.assertEqual(self.call(None, method="GET")[0], 405)

    def test_initialize_and_tools_list(self):
        s, b = self.call({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(b["result"]["protocolVersion"], "2025-06-18")
        s, b = self.call({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in b["result"]["tools"]}
        self.assertIn("edit_message", names)

    def test_notification_gets_202(self):
        self.assertEqual(self.call({"jsonrpc": "2.0", "method": "notifications/initialized"})[0], 202)

    def test_edit_refuses_others_messages(self):
        with mock.patch.object(handler, "discord", return_value={"author": {"id": "human"}}), \
             mock.patch.object(handler, "bot_user_id", return_value="bot"):
            s, b = self.call({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                              "params": {"name": "edit_message",
                                         "arguments": {"channel_id": "1", "message_id": "2", "content": "x"}}})
        self.assertTrue(b["result"]["isError"])

    def test_missing_args(self):
        s, b = self.call({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                          "params": {"name": "post_message", "arguments": {}}})
        self.assertEqual(b["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
