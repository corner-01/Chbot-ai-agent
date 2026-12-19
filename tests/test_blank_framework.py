import os
import unittest
from unittest.mock import patch

from langchain_core.documents import Document

from app.answers import knowledge_chunks
from app.demo import Handbook


class BlankFrameworkTest(unittest.TestCase):
    def test_no_seed(self):
        with patch.dict(os.environ, {"CHBOT_LOCAL_KNOWLEDGE": ""}):
            self.assertEqual(Handbook().search(""), [])

    def test_no_default_system_message(self):
        class Capture:
            def stream(self, items):
                self.messages = items
                return iter(())

        model = Capture()
        with patch.dict(os.environ, {"CHBOT_SYSTEM_PROMPT": ""}):
            list(knowledge_chunks("query", [Document(page_content="text")], {}, model))
            self.assertEqual([m.type for m in model.messages], ["human"])
        with patch.dict(os.environ, {"CHBOT_SYSTEM_PROMPT": "local-only"}):
            list(knowledge_chunks("query", [Document(page_content="text")], {}, model))
            self.assertEqual(model.messages[0].content, "local-only")
