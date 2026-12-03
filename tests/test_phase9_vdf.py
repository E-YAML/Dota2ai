import unittest
from datetime import datetime, timezone

from src.ingestion.gametracking_vdf import (
    apply_vdf_overrides,
    extract_ability_overrides_from_vdf,
    extract_item_overrides_from_vdf,
    parse_vdf,
)
from src.knowledge.models import AbilityData, HeroData, ItemData


class TestPhase9GameTrackingVDF(unittest.TestCase):
    def test_parse_vdf_and_extract_overrides(self):
        vdf_abilities = """
        // Valve Dota 2 abilities script
        "DOTAAbilities"
        {
            "axe_culling_blade"
            {
                "AbilityUnitDamageType" "DAMAGE_TYPE_PURE"
                "SpellImmunityType"     "SPELL_IMMUNITY_ENEMIES_YES"
                "AbilityCooldown"       "75 70 65"
                "AbilityManaCost"       "100 125 150"
                "AbilityValues"
                {
                    "damage"            "275 375 475"
                    "speed_bonus"
                    {
                        "value"         "25"
                    }
                }
            }
        }
        """
        vdf_items = """
        "DOTAAbilities"
        {
            "item_maelstrom"
            {
                "ItemCost"              "2950"
                "AbilityValues"
                {
                    "chain_damage"      "120"
                }
            }
        }
        """
        parsed_ab = parse_vdf(vdf_abilities)
        ab_ov = extract_ability_overrides_from_vdf(parsed_ab)
        self.assertIn("axe_culling_blade", ab_ov)
        self.assertEqual(ab_ov["axe_culling_blade"]["damage_type"], "Pure")
        self.assertTrue(ab_ov["axe_culling_blade"]["pierces_spell_immunity"])
        self.assertEqual(ab_ov["axe_culling_blade"]["cooldown"], [75.0, 70.0, 65.0])
        self.assertEqual(ab_ov["axe_culling_blade"]["special_values"]["damage"], "275/375/475")

        parsed_it = parse_vdf(vdf_items)
        it_ov = extract_item_overrides_from_vdf(parsed_it)
        self.assertEqual(it_ov["maelstrom"]["cost"], 2950)
        self.assertEqual(it_ov["maelstrom"]["special_values"]["chain_damage"], "120")

        now = datetime.now(timezone.utc)
        axe = HeroData(
            name="Axe",
            internal_name="npc_dota_hero_axe",
            primary_attribute="str",
            attack_type="Melee",
            roles=["Initiator"],
            abilities=[
                AbilityData(
                    name="Culling Blade",
                    internal_name="axe_culling_blade",
                    hero="npc_dota_hero_axe",
                    ability_type="Unit Target",
                    cooldown=[80.0, 75.0, 70.0],
                )
            ],
            patch_version="7.42a",
            last_updated=now,
        )
        mael = ItemData(
            name="Maelstrom",
            internal_name="maelstrom",
            cost=2700,
            patch_version="7.42a",
            last_updated=now,
        )

        ab_cnt, it_cnt = apply_vdf_overrides([axe], [mael], ab_ov, it_ov)
        self.assertEqual(ab_cnt, 1)
        self.assertEqual(it_cnt, 1)
        self.assertEqual(axe.abilities[0].cooldown, [75.0, 70.0, 65.0])
        self.assertEqual(mael.cost, 2950)


if __name__ == "__main__":
    unittest.main()
