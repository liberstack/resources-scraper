import unittest

from main import (
    deduplicate_resources,
    is_allowed_license,
    render_markdown,
)


class ResourceTests(unittest.TestCase):
    def test_license_allowlist(self):
        allowed = {"MIT", "Apache-2.0"}
        self.assertTrue(is_allowed_license({"spdx_id": "MIT"}, allowed))
        self.assertFalse(is_allowed_license({"spdx_id": "NOASSERTION"}, allowed))
        self.assertFalse(is_allowed_license(None, allowed))

    def test_deduplicate_urls(self):
        resources = [
            {"title": "One", "url": "https://example.com/"},
            {"title": "Duplicate", "url": "https://example.com"},
            {"title": "Two", "url": "https://another.example/resource"},
        ]
        result = deduplicate_resources(resources)
        self.assertEqual(len(result), 2)

    def test_markdown_output(self):
        resources = [{
            "title": "Python Tutorial",
            "url": "https://example.com/python",
            "category": "Python",
            "description": "Learn Python.",
            "source": "Example",
            "access": "Gratuito",
            "license": "MIT",
            "kind": "Tutorial",
        }]
        output = render_markdown(resources, generated_at="2026-12-11 12:00 UTC")
        self.assertIn("# Free Programming Learning Resources", output)
        self.assertIn("## Python", output)
        self.assertIn("Python Tutorial", output)
        self.assertIn("MIT", output)


if __name__ == "__main__":
    unittest.main()
