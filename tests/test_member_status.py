import unittest
from types import SimpleNamespace

from spinback.client import member_status


def member(bot=False):
    return SimpleNamespace(bot=bot)


class MemberStatusTests(unittest.TestCase):
    def test_counts_people_not_bots(self):
        guild = SimpleNamespace(members=[member(), member(), member(bot=True)], member_count=3)
        self.assertEqual(member_status([guild]), "👥 2 ⭐ 0 🌐 1")

    def test_uses_discords_count_before_members_load(self):
        guild = SimpleNamespace(members=[], member_count=3511)
        self.assertEqual(member_status([guild]), "👥 3,511 ⭐ 0 🌐 1")

    def test_adds_up_every_server(self):
        a = SimpleNamespace(members=[member()], member_count=1)
        b = SimpleNamespace(members=[], member_count=10, premium_subscription_count=12)
        self.assertEqual(member_status([a, b]), "👥 11 ⭐ 12 🌐 2")


if __name__ == "__main__":
    unittest.main()
