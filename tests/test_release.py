import unittest

from scripts.check_release import check_blob, check_path


class ReleaseTests(unittest.TestCase):
    def test_private_files_and_symlinks_are_rejected(self):
        for name in (
            "data/conversation.md",
            "knowledge_data/manual.md",
            "local_skills/a/SKILL.md",
            ".env",
            "web/.env.local",
            "web/src/case.json",
            "evaluation/results/summary.csv",
            "docs/photo.jpg",
            "models/weights.bin",
            "logs/private.txt",
            "docs/key.pem",
        ):
            self.assertTrue(check_path(name, "100644"), name)
        self.assertTrue(check_path("app/module.py", "120000"))
        for name in ("web/package.json", ".env.example", "app/web.py", "docs/images/mobile.png"):
            self.assertFalse(check_path(name, "100644"), name)

    def test_secrets_do_not_appear_in_findings(self):
        for credential in ("ghp_" + "a" * 32, "sk-" + "z" * 28, "-----BEGIN " + "PRIVATE KEY-----"):
            finding = check_blob("README.md", credential.encode())
            self.assertTrue(finding)
            self.assertNotIn(credential, finding)
        self.assertTrue(check_blob(".env.example", b"CHBOT_API_KEY=example-key"))
        self.assertFalse(check_blob(".env.example", b"CHBOT_API_KEY=\n"))
        self.assertTrue(check_blob("docs/sample.md", b"abc\0xyz"))
