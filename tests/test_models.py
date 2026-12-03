import unittest
from datetime import datetime, timezone
from src.knowledge.models import HeroData, AbilityData, ItemData, PatchNote, GameState


class TestModels(unittest.TestCase):
    def test_ability_data(self):
        ability = AbilityData(
            name="Culling Blade",
            internal_name="axe_culling_blade",
            hero="npc_dota_hero_axe",
            description="Deals pure damage",
            ability_type="Unit Target",
            damage_type="Pure",
            pierces_spell_immunity=True,
            cooldown=[75.0, 65.0, 55.0],
            mana_cost=[100, 125, 150]
        )
        self.assertEqual(ability.name, "Culling Blade")
        self.assertTrue(ability.pierces_spell_immunity)
        self.assertEqual(len(ability.cooldown), 3)

    def test_hero_data(self):
        now = datetime.now(timezone.utc)
        hero = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator", "Durable", "Disabler", "Carry"],
            move_speed=315,
            base_armor=0.0,
            patch_version="7.41",
            last_updated=now
        )
        self.assertEqual(hero.name, "Axe")
        self.assertEqual(hero.primary_attribute, "str")
        self.assertIsNone(hero.facets)

    def test_item_data(self):
        now = datetime.now(timezone.utc)
        item = ItemData(
            name="Blink Dagger",
            internal_name="item_blink",
            cost=2250,
            description="Teleport to a target point",
            patch_version="7.41",
            last_updated=now
        )
        self.assertEqual(item.name, "Blink Dagger")
        self.assertEqual(item.cost, 2250)

    def test_patch_note(self):
        patch = PatchNote(
            patch_version="7.41",
            category="hero",
            target="Axe",
            changes=["Culling Blade kill threshold increased."]
        )
        self.assertEqual(patch.patch_version, "7.41")
        self.assertEqual(patch.target, "Axe")
        self.assertEqual(len(patch.changes), 1)


if __name__ == "__main__":
    unittest.main()
