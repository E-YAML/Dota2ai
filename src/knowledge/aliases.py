"""Canonical Dota 2 alias dictionary and query entity resolver.

Maps community shorthand, abbreviations, and nicknames (e.g., 'lc', 'grave',
'aghs', 'bkb') to canonical entity names and types so exact DB and GraphRAG
lookups succeed even on casual player queries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class AliasEntry:
    alias: str
    entity_type: str  # "hero" | "ability" | "item" | "mechanic"
    canonical_name: str
    internal_name: str | None = None


# Tuple format: (lowercase alias, entity_type, canonical_name, optional internal_name)
_RAW_ALIASES: list[tuple[str, str, str, str | None]] = [
    # --- Heroes ---
    ("lc", "hero", "Legion Commander", "npc_dota_hero_legion_commander"),
    ("legion", "hero", "Legion Commander", "npc_dota_hero_legion_commander"),
    ("es", "hero", "Earthshaker", "npc_dota_hero_earthshaker"),
    ("shaker", "hero", "Earthshaker", "npc_dota_hero_earthshaker"),
    ("am", "hero", "Anti-Mage", "npc_dota_hero_antimage"),
    ("antimage", "hero", "Anti-Mage", "npc_dota_hero_antimage"),
    ("pa", "hero", "Phantom Assassin", "npc_dota_hero_phantom_assassin"),
    ("pl", "hero", "Phantom Lancer", "npc_dota_hero_phantom_lancer"),
    ("ta", "hero", "Templar Assassin", "npc_dota_hero_templar_assassin"),
    ("wr", "hero", "Windranger", "npc_dota_hero_windrunner"),
    ("wranger", "hero", "Windranger", "npc_dota_hero_windrunner"),
    ("windrunner", "hero", "Windranger", "npc_dota_hero_windrunner"),
    ("drow", "hero", "Drow Ranger", "npc_dota_hero_drow_ranger"),
    ("cm", "hero", "Crystal Maiden", "npc_dota_hero_crystal_maiden"),
    ("ss", "hero", "Shadow Shaman", "npc_dota_hero_shadow_shaman"),
    ("shaman", "hero", "Shadow Shaman", "npc_dota_hero_shadow_shaman"),
    ("wk", "hero", "Wraith King", "npc_dota_hero_skeleton_king"),
    ("ck", "hero", "Chaos Knight", "npc_dota_hero_chaos_knight"),
    ("sk", "hero", "Sand King", "npc_dota_hero_sand_king"),
    ("dk", "hero", "Dragon Knight", "npc_dota_hero_dragon_knight"),
    ("mk", "hero", "Monkey King", "npc_dota_hero_monkey_king"),
    ("qop", "hero", "Queen of Pain", "npc_dota_hero_queenofpain"),
    ("kotl", "hero", "Keeper of the Light", "npc_dota_hero_keeper_of_the_light"),
    ("np", "hero", "Nature's Prophet", "npc_dota_hero_furion"),
    ("furion", "hero", "Nature's Prophet", "npc_dota_hero_furion"),
    ("tb", "hero", "Terrorblade", "npc_dota_hero_terrorblade"),
    ("sf", "hero", "Shadow Fiend", "npc_dota_hero_nevermore"),
    ("od", "hero", "Outworld Destroyer", "npc_dota_hero_obsidian_destroyer"),
    ("aa", "hero", "Ancient Apparition", "npc_dota_hero_ancient_apparition"),
    ("dp", "hero", "Death Prophet", "npc_dota_hero_death_prophet"),
    ("ds", "hero", "Dark Seer", "npc_dota_hero_dark_seer"),
    ("dw", "hero", "Dark Willow", "npc_dota_hero_dark_willow"),
    ("et", "hero", "Elder Titan", "npc_dota_hero_elder_titan"),
    ("ld", "hero", "Lone Druid", "npc_dota_hero_lone_druid"),
    ("naix", "hero", "Lifestealer", "npc_dota_hero_life_stealer"),
    ("ls", "hero", "Lifestealer", "npc_dota_hero_life_stealer"),
    ("ns", "hero", "Night Stalker", "npc_dota_hero_night_stalker"),
    ("nyx", "hero", "Nyx Assassin", "npc_dota_hero_nyx_assassin"),
    ("bara", "hero", "Spirit Breaker", "npc_dota_hero_spirit_breaker"),
    ("sd", "hero", "Shadow Demon", "npc_dota_hero_shadow_demon"),
    ("vs", "hero", "Vengeful Spirit", "npc_dota_hero_vengefulspirit"),
    ("venge", "hero", "Vengeful Spirit", "npc_dota_hero_vengefulspirit"),
    ("ww", "hero", "Winter Wyvern", "npc_dota_hero_winter_wyvern"),
    ("wyvern", "hero", "Winter Wyvern", "npc_dota_hero_winter_wyvern"),
    ("bb", "hero", "Bristleback", "npc_dota_hero_bristleback"),
    ("bh", "hero", "Bounty Hunter", "npc_dota_hero_bounty_hunter"),
    ("aw", "hero", "Arc Warden", "npc_dota_hero_arc_warden"),
    ("bs", "hero", "Bloodseeker", "npc_dota_hero_bloodseeker"),
    ("cw", "hero", "Clockwerk", "npc_dota_hero_rattletrap"),
    ("clock", "hero", "Clockwerk", "npc_dota_hero_rattletrap"),
    ("bm", "hero", "Beastmaster", "npc_dota_hero_beastmaster"),
    ("fv", "hero", "Faceless Void", "npc_dota_hero_faceless_void"),
    ("void", "hero", "Faceless Void", "npc_dota_hero_faceless_void"),
    ("voker", "hero", "Invoker", "npc_dota_hero_invoker"),
    ("jugg", "hero", "Juggernaut", "npc_dota_hero_juggernaut"),
    ("morph", "hero", "Morphling", "npc_dota_hero_morphling"),
    ("spec", "hero", "Spectre", "npc_dota_hero_spectre"),
    ("dazz", "hero", "Dazzle", "npc_dota_hero_dazzle"),
    ("treant", "hero", "Treant Protector", "npc_dota_hero_treant"),
    ("timber", "hero", "Timbersaw", "npc_dota_hero_shredder"),
    ("omni", "hero", "Omniknight", "npc_dota_hero_omniknight"),
    ("aba", "hero", "Abaddon", "npc_dota_hero_abaddon"),
    ("alch", "hero", "Alchemist", "npc_dota_hero_alchemist"),
    ("pango", "hero", "Pangolier", "npc_dota_hero_pangolier"),
    ("snap", "hero", "Snapfire", "npc_dota_hero_snapfire"),
    ("hood", "hero", "Hoodwink", "npc_dota_hero_hoodwink"),
    ("pb", "hero", "Primal Beast", "npc_dota_hero_primal_beast"),
    ("db", "hero", "Dawnbreaker", "npc_dota_hero_dawnbreaker"),
    ("mag", "hero", "Magnus", "npc_dota_hero_magnataur"),
    ("puck", "hero", "Puck", "npc_dota_hero_puck"),
    ("rubick", "hero", "Rubick", "npc_dota_hero_rubick"),
    ("tide", "hero", "Tidehunter", "npc_dota_hero_tidehunter"),
    ("wd", "hero", "Witch Doctor", "npc_dota_hero_witch_doctor"),
    ("zeus", "hero", "Zeus", "npc_dota_hero_zuus"),

    # --- Items ---
    ("aghs", "item", "Aghanim's Scepter", "item_ultimate_scepter"),
    ("agahnim", "item", "Aghanim's Scepter", "item_ultimate_scepter"),
    ("aghanim", "item", "Aghanim's Scepter", "item_ultimate_scepter"),
    ("aghanims", "item", "Aghanim's Scepter", "item_ultimate_scepter"),
    ("scepter", "item", "Aghanim's Scepter", "item_ultimate_scepter"),
    ("shard", "item", "Aghanim's Shard", "item_aghanims_shard"),
    ("bkb", "item", "Black King Bar", "item_black_king_bar"),
    ("blink", "item", "Blink Dagger", "item_blink"),
    ("ac", "item", "Assault Cuirass", "item_assault"),
    ("mkb", "item", "Monkey King Bar", "item_monkey_king_bar"),
    ("bf", "item", "Battle Fury", "item_bfury"),
    ("bfury", "item", "Battle Fury", "item_bfury"),
    ("sny", "item", "Sange and Yasha", "item_sange_and_yasha"),
    ("kns", "item", "Kaya and Sange", "item_kaya_and_sange"),
    ("ynk", "item", "Yasha and Kaya", "item_yasha_and_kaya"),
    ("skadi", "item", "Eye of Skadi", "item_skadi"),
    ("heart", "item", "Heart of Tarrasque", "item_heart"),
    ("linken", "item", "Linken's Sphere", "item_sphere"),
    ("linkens", "item", "Linken's Sphere", "item_sphere"),
    ("lotus", "item", "Lotus Orb", "item_lotus_orb"),
    ("euls", "item", "Eul's Scepter of Divinity", "item_cyclone"),
    ("eul", "item", "Eul's Scepter of Divinity", "item_cyclone"),
    ("hex", "item", "Scythe of Vyse", "item_sheepstick"),
    ("sheep", "item", "Scythe of Vyse", "item_sheepstick"),
    ("sheepstick", "item", "Scythe of Vyse", "item_sheepstick"),
    ("shiva", "item", "Shiva's Guard", "item_shivas_guard"),
    ("shivas", "item", "Shiva's Guard", "item_shivas_guard"),
    ("rad", "item", "Radiance", "item_radiance"),
    ("manta", "item", "Manta Style", "item_manta"),
    ("crit", "item", "Daedalus", "item_greater_crit"),
    ("deso", "item", "Desolator", "item_desolator"),
    ("orchid", "item", "Orchid Malevolence", "item_orchid"),
    ("pike", "item", "Hurricane Pike", "item_hurricane_pike"),
    ("halberd", "item", "Heaven's Halberd", "item_heavens_halberd"),
    ("pipe", "item", "Pipe of Insight", "item_pipe"),
    ("crimson", "item", "Crimson Guard", "item_crimson_guard"),
    ("glimmer", "item", "Glimmer Cape", "item_glimmer_cape"),
    ("force", "item", "Force Staff", "item_force_staff"),
    ("refresher", "item", "Refresher Orb", "item_refresher"),
    ("blademail", "item", "Blade Mail", "item_blade_mail"),
    ("abyssal", "item", "Abyssal Blade", "item_abyssal_blade"),
    ("basher", "item", "Skull Basher", "item_basher"),
    ("diffusal", "item", "Diffusal Blade", "item_diffusal_blade"),
    ("silver edge", "item", "Silver Edge", "item_silver_edge"),
    ("sb", "item", "Shadow Blade", "item_invis_sword"),
    ("bots", "item", "Boots of Travel", "item_travel_boots"),
    ("treads", "item", "Power Treads", "item_power_treads"),
    ("pt", "item", "Power Treads", "item_power_treads"),
    ("phase", "item", "Phase Boots", "item_phase_boots"),
    ("greaves", "item", "Guardian Greaves", "item_guardian_greaves"),
    ("midas", "item", "Hand of Midas", "item_hand_of_midas"),
    ("urn", "item", "Urn of Shadows", "item_urn_of_shadows"),
    ("vessel", "item", "Spirit Vessel", "item_spirit_vessel"),
    ("atos", "item", "Rod of Atos", "item_rod_of_atos"),
    ("octarine", "item", "Octarine Core", "item_octarine_core"),
    ("aether", "item", "Aether Lens", "item_aether_lens"),
    ("eblade", "item", "Ethereal Blade", "item_ethereal_blade"),
    ("aeon", "item", "Aeon Disk", "item_aeon_disk"),
    ("mjollnir", "item", "Mjollnir", "mjollnir"),
    ("maelstrom", "item", "Maelstrom", "maelstrom"),
    ("mael", "item", "Maelstrom", "maelstrom"),
    ("rapier", "item", "Divine Rapier", "item_rapier"),

    # --- Abilities ---
    ("grave", "ability", "Shallow Grave", "dazzle_shallow_grave"),
    ("shallow grave", "ability", "Shallow Grave", "dazzle_shallow_grave"),
    ("cull", "ability", "Culling Blade", "axe_culling_blade"),
    ("culling", "ability", "Culling Blade", "axe_culling_blade"),
    ("call", "ability", "Berserker's Call", "axe_berserkers_call"),
    ("helix", "ability", "Counter Helix", "axe_counter_helix"),
    ("pta", "ability", "Press The Attack", "legion_commander_press_the_attack"),
    ("black hole", "ability", "Black Hole", "enigma_black_hole"),
    ("chrono", "ability", "Chronosphere", "faceless_void_chronosphere"),
    ("rp", "ability", "Reverse Polarity", "magnataur_reverse_polarity"),
    ("bkb pierce", "mechanic", "Debuff Immunity", None),
    ("facets", "mechanic", "Hero Facets", None),
    ("facet", "mechanic", "Hero Facets", None),
]

DEFAULT_ALIASES: list[AliasEntry] = [
    AliasEntry(alias=a, entity_type=t, canonical_name=c, internal_name=i)
    for a, t, c, i in _RAW_ALIASES
]

_ALIAS_MAP: dict[str, AliasEntry] = {entry.alias: entry for entry in DEFAULT_ALIASES}


def resolve_aliases_in_text(
    text: str,
    custom_aliases: dict[str, AliasEntry] | None = None,
) -> list[AliasEntry]:
    """Find all known community aliases mentioned as whole words/phrases in `text`."""
    lookup = dict(_ALIAS_MAP)
    if custom_aliases:
        lookup.update(custom_aliases)

    text_lower = text.lower()
    matched: list[AliasEntry] = []
    seen_canonical: set[tuple[str, str]] = set()

    # Match longer multi-word aliases first to avoid partial shadowing
    for alias in sorted(lookup.keys(), key=len, reverse=True):
        pattern = r"(?<!\w)" + re.escape(alias) + r"(?!\w)"
        if re.search(pattern, text_lower):
            entry = lookup[alias]
            key = (entry.entity_type, entry.canonical_name.lower())
            if key not in seen_canonical:
                seen_canonical.add(key)
                matched.append(entry)

    return matched
