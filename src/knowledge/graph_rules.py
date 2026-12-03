"""Structured mechanic rules and deterministic graph-edge extractors for GraphRAG.

Provides curated high-precision Dota 2 interaction rules alongside deterministic
edge builders from HeroData, AbilityData, and ItemData.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from src.knowledge.models import HeroData, ItemData


@dataclass(frozen=True)
class MechanicEdge:
    source_type: str  # "Ability" | "Item" | "Hero" | "Patch"
    source_key: str   # internal_name or version
    rel_type: str     # "GRANTS" | "APPLIES" | "PIERCES" | "BYPASSES" | "DISPELS" | "SYNERGIZES_WITH" | "COUNTERS" | "REMOVED"
    target_type: str  # "Mechanic" | "Hero" | "Ability" | "Item"
    target_key: str   # mechanic name or internal_name
    detail: str = ""


@dataclass(frozen=True)
class InteractionEdge:
    source_ability: str  # internal_name
    target_ability: str  # internal_name
    outcome: str
    rule: str


# Curated core mechanics & known edge-case interactions (seed layer before wiki/LLM extractor)
CORE_MECHANICS: list[tuple[str, str]] = [
    ("Death Prevention", "Prevents lethal damage so the affected unit cannot drop below 1 HP."),
    ("Debuff Immunity", "Blocks non-piercing debuffs and provides bonus magic resistance."),
    ("Basic Dispel", "Removes standard negative buffs such as slows and silences."),
    ("Strong Dispel", "Removes hard disables including stuns in addition to basic debuffs."),
    ("Break", "Disables passive abilities on the affected unit."),
    ("Taunt", "Forces the affected unit to attack the caster and restricts control."),
    ("Pure Damage", "Damage unreduced by armor or magic resistance."),
    ("Hero Facets", "Legacy hero customization system removed from the game."),
]

CURATED_MECHANIC_EDGES: list[MechanicEdge] = [
    # Axe & Dazzle
    MechanicEdge("Ability", "dazzle_shallow_grave", "GRANTS", "Mechanic", "Death Prevention",
                 "Target ally cannot die while Shallow Grave is active (stays at 1 HP) and receives amplified healing."),
    MechanicEdge("Ability", "axe_berserkers_call", "APPLIES", "Mechanic", "Taunt",
                 "Forces nearby enemies (piercing Debuff Immunity) to attack Axe while granting Axe bonus armor."),
    # Legion Commander
    MechanicEdge("Ability", "legion_commander_duel", "APPLIES", "Mechanic", "Taunt",
                 "Forces Legion Commander and target enemy hero to attack each other; target cannot cast spells and neither can use items."),
    MechanicEdge("Ability", "legion_commander_press_the_attack", "APPLIES", "Mechanic", "Strong Dispel",
                 "Applies a Strong Dispel removing stuns/disables plus bonus attack speed and HP regeneration."),
    # Core items & mechanics
    MechanicEdge("Item", "black_king_bar", "GRANTS", "Mechanic", "Debuff Immunity",
                 "Grants Debuff Immunity and magic resistance while active."),
    MechanicEdge("Item", "silver_edge", "APPLIES", "Mechanic", "Break",
                 "Attacking out of invisibility applies Break, disabling target passive abilities."),
    MechanicEdge("Item", "lotus_orb", "APPLIES", "Mechanic", "Basic Dispel",
                 "Applies a Basic Dispel on cast and reflects targeted spells."),
    MechanicEdge("Item", "manta", "APPLIES", "Mechanic", "Basic Dispel",
                 "Applies a Basic Dispel on activation and creates two illusions."),
    # Item <-> Hero synergies
    MechanicEdge("Item", "blink", "SYNERGIZES_WITH", "Hero", "npc_dota_hero_legion_commander",
                 "Instant gap-close enables reliable initiation onto priority Duel targets."),
    MechanicEdge("Item", "blade_mail", "SYNERGIZES_WITH", "Hero", "npc_dota_hero_legion_commander",
                 "Reflects forced enemy attacks during Duel back to the opponent, helping secure Duel victory."),
    MechanicEdge("Item", "black_king_bar", "SYNERGIZES_WITH", "Hero", "npc_dota_hero_legion_commander",
                 "Protects Legion Commander from enemy disables and burst magic damage while locked in Duel."),
    MechanicEdge("Item", "blink", "SYNERGIZES_WITH", "Hero", "npc_dota_hero_axe",
                 "Essential initiation tool to land Berserker's Call on multiple enemies."),
    MechanicEdge("Item", "blade_mail", "SYNERGIZES_WITH", "Hero", "npc_dota_hero_axe",
                 "Combines with Berserker's Call forced attacks to reflect heavy physical damage."),
    # Removed features
    MechanicEdge("Patch", "CURRENT", "REMOVED", "Mechanic", "Hero Facets",
                 "Hero Facets have been REMOVED from Dota 2. Heroes use innate abilities and talents instead."),
]

CURATED_INTERACTIONS: list[InteractionEdge] = [
    InteractionEdge(
        source_ability="axe_culling_blade",
        target_ability="dazzle_shallow_grave",
        outcome="does_not_kill",
        rule=(
            "Axe's Culling Blade deals Pure damage rather than using the legacy purge-kill mechanic. "
            "Dazzle's Shallow Grave prevents all lethal damage and keeps the target alive at 1 HP, "
            "so Culling Blade does NOT kill through Shallow Grave."
        ),
    ),
]


def extract_deterministic_edges(heroes: Iterable[HeroData], items: Iterable[ItemData], current_patch: str) -> dict:
    """Build deterministic graph nodes & relationships from structured dotaconstants models."""
    ability_mechanics: list[dict] = []
    aghs_upgrades: list[dict] = []
    item_components: list[dict] = []

    item_name_to_internal: dict[str, str] = {}
    for item in items:
        item_name_to_internal[item.internal_name.lower()] = item.internal_name
        item_name_to_internal[item.name.lower()] = item.internal_name
        # dotaconstants components sometimes omit 'item_' prefix
        short = item.internal_name.removeprefix("item_")
        item_name_to_internal[short.lower()] = item.internal_name

    for hero in heroes:
        for ab in hero.abilities:
            if ab.pierces_spell_immunity is True:
                ability_mechanics.append(
                    {
                        "ability": ab.internal_name,
                        "rel": "PIERCES",
                        "mechanic": "Debuff Immunity",
                        "detail": "Pierces Debuff Immunity",
                        "patch_version": hero.patch_version or current_patch,
                    }
                )
            if ab.damage_type:
                ability_mechanics.append(
                    {
                        "ability": ab.internal_name,
                        "rel": "HAS_DAMAGE_TYPE",
                        "mechanic": f"{ab.damage_type} Damage",
                        "detail": ab.damage_type,
                        "patch_version": hero.patch_version or current_patch,
                    }
                )
            if ab.aghanims_scepter:
                aghs_upgrades.append(
                    {
                        "hero": hero.internal_name,
                        "ability": ab.internal_name,
                        "ability_name": ab.name,
                        "item": "ultimate_scepter",
                        "upgrade_type": "scepter",
                        "description": ab.aghanims_scepter,
                        "patch_version": hero.patch_version or current_patch,
                    }
                )
            if ab.aghanims_shard:
                aghs_upgrades.append(
                    {
                        "hero": hero.internal_name,
                        "ability": ab.internal_name,
                        "ability_name": ab.name,
                        "item": "aghanims_shard",
                        "upgrade_type": "shard",
                        "description": ab.aghanims_shard,
                        "patch_version": hero.patch_version or current_patch,
                    }
                )

    for item in items:
        if item.components:
            for comp in item.components:
                comp_key = item_name_to_internal.get(comp.lower()) or item_name_to_internal.get(f"item_{comp.lower()}")
                if comp_key and comp_key != item.internal_name:
                    item_components.append({"parent": item.internal_name, "component": comp_key})

    return {
        "ability_mechanics": ability_mechanics,
        "aghs_upgrades": aghs_upgrades,
        "item_components": item_components,
    }
