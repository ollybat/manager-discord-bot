"""The look, as far as a computer can check it: clean text, no old embeds, and a map that lists every file.

docs/LOOK.md explains the style. The transcript keeps a layout of its own, so it is left out.
"""

import ast
import re
import unittest
from pathlib import Path

from spinback.brand import icons

ROOT = Path(__file__).resolve().parents[1]
FILES = [path for path in sorted((ROOT / "spinback").rglob("*.py")) if path.name != "transcript.py"]
READS_THEM = {"assistant.py"}  # takes long dashes out of what the AI writes
WITHOUT_ICON = {"🔊", "⚪"}  # a voice channel in a text for the AI, a colour nothing shows


def words_in(path):
    """Every piece of text in a file, without the ones that explain the code."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    explained = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in explained:
            yield node.lineno, node.value


class LookTests(unittest.TestCase):
    def test_no_long_dashes_middle_dots_or_curly_quotes(self):
        for path in FILES:
            if path.name in READS_THEM:
                continue
            for line, words in words_in(path):
                self.assertNotRegex(words, "[—–·•“”‘’]", f"{path.name}:{line}")

    def test_every_message_is_a_card(self):
        for path in FILES:
            source = path.read_text(encoding="utf-8")
            self.assertNotRegex(source, r"discord\.Embed\(|discord\.ui\.View\b", path.name)

    def test_a_heading_has_one_emoji_at_most(self):
        emoji = re.compile("[\U0001f300-\U0001faff\u2600-\u27bf\u231a-\u23ff]\ufe0f?")
        for path in FILES:
            for line, words in words_in(path):
                for heading in re.findall(r"^#{2,3} .*$", words, re.MULTILINE):
                    self.assertLessEqual(len(emoji.findall(heading)), 1, f"{path.name}:{line}: {heading}")

    def test_every_emoji_on_a_heading_or_a_button_has_its_own_icon(self):
        own = {part.replace("\ufe0f", "") for row in icons.ICONS.values() for part in row.split()}
        wanted = re.compile(r'(?:emoji="|#{2,3} )([\U0001f300-\U0001faff\u2600-\u27bf\u231a-\u23ff])')
        for path in FILES:
            for found in wanted.findall(path.read_text(encoding="utf-8")):
                self.assertIn(found, own | WITHOUT_ICON, path.name)

    def test_every_file_says_what_it_is_and_is_on_the_map(self):
        project_map = (ROOT / "docs" / "PROJECT_MAP.md").read_text(encoding="utf-8")
        for path in sorted((ROOT / "spinback").rglob("*.py")):
            name = path.relative_to(ROOT).as_posix()
            self.assertTrue(ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))), name)
            if path.name != "__init__.py":
                self.assertIn(f"`{name}`", project_map, "docs/PROJECT_MAP.md")
        for name in re.findall(r"`(spinback/[\w/]+\.py)`", project_map):
            self.assertTrue((ROOT / name).exists(), f"docs/PROJECT_MAP.md lists {name}, which is gone")


if __name__ == "__main__":
    unittest.main()
