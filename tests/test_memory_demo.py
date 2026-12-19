import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import fakeredis

from scripts.check_memory import check_memory


class DemoTests(unittest.TestCase):
    def test_three_layers_can_be_checked_without_real_data_or_an_llm(self):
        redis = fakeredis.FakeRedis(decode_responses=True)
        redis.set("unrelated", "keep")
        with (
            redirect_stdout(io.StringIO()),
            patch(
                "app.agent.build_chat_model",
                side_effect=AssertionError("Demo should not require provider settings"),
            ),
        ):
            result = check_memory(redis)
        self.assertEqual(result["short_term"], "redis")
        self.assertEqual(result["long_term"], "sqlite")
        self.assertEqual(result["messages_after_first_turn"], 2)
        self.assertIn(result["ttl_seconds"], range(1, 61))
        self.assertEqual(
            result["summary"], {"model": "ITEM-DEMO-1", "fault_codes": ["E.20"], "topic": ""}
        )
        self.assertEqual(
            result["queries"],
            [
                "ITEM-DEMO-1 故障 E.20",
                "ITEM-DEMO-1 E.20 它怎么处理？",
                "ITEM-DEMO-1 E.20 上次那个故障呢？",
            ],
        )
        self.assertEqual(redis.keys("*"), ["unrelated"])
