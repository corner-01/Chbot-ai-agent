import unittest
from dataclasses import replace
from types import SimpleNamespace

from integrations.feishu_bot import (
    FeishuConfig,
    FeishuChbotBridge,
    extract_chbot_result,
    feedback_ack_message,
    feedback_prompt,
    parse_feedback_command,
)


class FeishuFeedbackTests(unittest.TestCase):
    def test_extract_result_keeps_request_id(self):
        result = extract_chbot_result(
            {
                "status": "success",
                "request_id": "request-123",
                "data": {"response": "answer"},
            }
        )
        self.assertEqual(result.answer, "answer")
        self.assertEqual(result.request_id, "request-123")

    def test_group_users_do_not_share_memory_or_feedback_targets(self):
        config = replace(FeishuConfig.from_env(require_credentials=False), allowed_chat_ids=set())
        bridge = FeishuChbotBridge(config, api_client=None)
        self.addCleanup(bridge.http.close)

        def receive(user, number):
            message = SimpleNamespace(
                message_id=str(number), chat_id="group-a", chat_type="group", message_type="text",
                mentions=[SimpleNamespace(key="@bot")], content='{"text": "@bot hi"}',
            )
            sender = SimpleNamespace(sender_id=SimpleNamespace(open_id=user))
            bridge.handle_message(SimpleNamespace(event=SimpleNamespace(sender=sender, message=message)))
            return bridge.jobs.get_nowait().session_id

        alice = receive("alice", 1)
        bob = receive("bob", 2)
        self.assertNotEqual(alice, bob)
        self.assertEqual(alice, receive("alice", 3))
        self.assertNotEqual(receive("", 4), receive("", 5))

    def test_parse_positive_and_negative_feedback(self):
        self.assertEqual(parse_feedback_command("有帮助").rating, "up")
        negative = parse_feedback_command("没帮助：缺少操作步骤")
        self.assertEqual(negative.rating, "down")
        self.assertEqual(negative.comment, "缺少操作步骤")
        self.assertIsNone(parse_feedback_command("这个功能有帮助吗？"))

    def test_user_messages_are_readable(self):
        self.assertIn("有帮助", feedback_prompt())
        self.assertIn("没帮助", feedback_prompt())
        self.assertIn("人工复核", feedback_ack_message("down"))


if __name__ == "__main__":
    unittest.main()
