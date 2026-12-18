import json
import unittest

from spinback.core.utils import ANTI_LINK_LIST_MAX, anti_link_list_updates


def config(domains=(), roles=()):
    return {
        "anti_links_whitelist_domains": json.dumps(list(domains)),
        "anti_links_bypass_roles": json.dumps(list(roles)),
    }


class AntiLinkListTests(unittest.TestCase):
    def test_allow_site_is_normalised_and_saved(self):
        updates, notes = anti_link_list_updates(config(), allow_domain="https://www.YouTube.com/watch?v=1")
        self.assertEqual(json.loads(updates["anti_links_whitelist_domains"]), ["youtube.com"])
        self.assertIn("youtube.com", notes[0])

    def test_block_site_removes_it(self):
        updates, notes = anti_link_list_updates(
            config(["youtube.com", "twitch.tv"]), unallow_domain="youtube.com"
        )
        self.assertEqual(json.loads(updates["anti_links_whitelist_domains"]), ["twitch.tv"])
        self.assertIn("blocked again", notes[0])

    def test_block_unknown_site_says_so(self):
        updates, notes = anti_link_list_updates(config(["twitch.tv"]), unallow_domain="kick.com")
        self.assertEqual(json.loads(updates["anti_links_whitelist_domains"]), ["twitch.tv"])
        self.assertIn("wasn't on", notes[0])

    def test_bad_site_raises(self):
        with self.assertRaises(ValueError):
            anti_link_list_updates(config(), allow_domain="not a site")

    def test_bypass_role_toggles(self):
        updates, _ = anti_link_list_updates(config(), bypass_role_id=42)
        self.assertEqual(json.loads(updates["anti_links_bypass_roles"]), [42])
        updates, notes = anti_link_list_updates(config(roles=[42]), bypass_role_id=42)
        self.assertEqual(json.loads(updates["anti_links_bypass_roles"]), [])
        self.assertIn("checked again", notes[0])

    def test_list_limit(self):
        full = [f"site{n}.com" for n in range(ANTI_LINK_LIST_MAX)]
        with self.assertRaises(ValueError):
            anti_link_list_updates(config(full), allow_domain="new.com")

    def test_nothing_asked_changes_nothing(self):
        self.assertEqual(anti_link_list_updates(None), ({}, []))


if __name__ == "__main__":
    unittest.main()
