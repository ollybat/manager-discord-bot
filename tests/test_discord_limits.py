"""Every literal text sent to Discord components must fit Discord's limits, or the whole message fails."""

import ast
import pathlib
import unittest

# (component, keyword) -> max characters, per Discord's API docs.
LIMITS = {
    ("TextInput", "label"): 45,
    ("TextInput", "placeholder"): 100,
    ("Select", "placeholder"): 150,
    ("SelectOption", "label"): 100,
    ("SelectOption", "description"): 100,
    ("Button", "label"): 80,
    ("button", "label"): 80,
    ("Modal", "title"): 45,
}


def _name(node):
    func = node.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _text(value):
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    if isinstance(value, ast.JoinedStr):  # f-string: count only the fixed parts
        return "".join(v.value for v in value.values if isinstance(v, ast.Constant))
    return None


class DiscordLimitTests(unittest.TestCase):
    def test_component_text_fits_discord_limits(self):
        problems = []
        for path in sorted(pathlib.Path("spinback").rglob("*.py")):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for keyword in node.keywords:
                        limit = LIMITS.get((_name(node), keyword.arg))
                        text = _text(keyword.value)
                        if limit and text is not None and len(text) > limit:
                            problems.append(f"{path}:{node.lineno} {keyword.arg} is {len(text)}/{limit}")
                if isinstance(node, ast.ClassDef):  # class Foo(discord.ui.Modal, title="...")
                    for keyword in node.keywords:
                        text = _text(keyword.value)
                        if keyword.arg == "title" and text is not None and len(text) > 45:
                            problems.append(f"{path}:{node.lineno} modal title is {len(text)}/45")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()


class BlueThemeTests(unittest.TestCase):
    def test_no_embed_uses_a_non_blue_discord_colour(self):
        import re

        banned = re.compile(r"Colou?r\.(red|green|gold|orange|purple|teal|magenta|yellow|blurple|dark_\w+)\(")
        hits = [
            f"{path}:{number}"
            for path in sorted(pathlib.Path("spinback").rglob("*.py"))
            for number, line in enumerate(path.read_text().splitlines(), 1)
            if banned.search(line)
        ]
        self.assertEqual(hits, [])

    def test_palette_matches_the_rce_bot(self):
        from spinback.brand import theme

        self.assertEqual(theme.BLUE.value, 0x2F7CF6)
        self.assertEqual(theme.SKY.value, 0x5AA9FF)
        self.assertEqual(theme.CYAN.value, 0x38BDF8)
        self.assertEqual(theme.STEEL.value, 0x1D4ED8)
        self.assertEqual(theme.NAVY.value, 0x1E3A8A)
