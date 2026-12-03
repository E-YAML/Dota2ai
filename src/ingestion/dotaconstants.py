import json
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone

from src.knowledge.models import HeroData, AbilityData, ItemData, PatchNote, TalentData
from src.config import settings
from src.utils.logging import get_logger

logger = get_logger(__name__)

def clone_or_pull_dotaconstants(target_dir: Path) -> Path:
    """Clones or pulls the dotaconstants repository."""
    target_dir.mkdir(parents=True, exist_ok=True)
    git_dir = target_dir / ".git"
    
    try:
        if git_dir.exists():
            logger.info(f"Pulling latest dotaconstants in {target_dir}")
            subprocess.run(
                ["git", "pull"], 
                cwd=target_dir, 
                check=True, 
                capture_output=True, 
                text=True
            )
        else:
            logger.info(f"Cloning dotaconstants to {target_dir}")
            subprocess.run(
                ["git", "clone", "https://github.com/odota/dotaconstants.git", str(target_dir)], 
                check=True, 
                capture_output=True, 
                text=True
            )
    except subprocess.CalledProcessError as e:
        logger.error(f"Git command failed: {e.stderr}")
        raise
        
    return target_dir

def get_latest_patch(dotaconstants_dir: Path) -> str:
    """Returns the latest patch version string."""
    patch_file = dotaconstants_dir / "build" / "patch.json"
    if not patch_file.exists():
        patch_file = dotaconstants_dir / "json" / "patch.json"
        
    try:
        with open(patch_file, 'r', encoding='utf-8') as f:
            patches = json.load(f)
            
        if isinstance(patches, list) and len(patches) > 0:
            latest = patches[-1]
            if isinstance(latest, dict) and 'name' in latest:
                return latest['name']
        elif isinstance(patches, dict):
            # Sometimes patch.json is a dict mapping id to name
            if patches:
                return patches[list(patches.keys())[-1]]
                
        return "unknown"
    except Exception as e:
        logger.warning(f"Failed to read patch.json: {e}")
        return "unknown"

def _load_json(base_dir: Path, name: str) -> Dict:
    json_dir = base_dir / "build"
    if not json_dir.exists():
        json_dir = base_dir / "json"
        if not json_dir.exists():
            json_dir = base_dir

    path = json_dir / f"{name}.json"
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"Could not load {name}.json: {e}")
        return {}

def _safe_float(val: Any) -> Optional[float]:
    try:
        if val is None or val == "" or val == "undefined":
            return None
        return float(val)
    except (ValueError, TypeError):
        return None

def _safe_int(val: Any) -> Optional[int]:
    try:
        if val is None or val == "" or val == "undefined":
            return None
        return int(float(val))
    except (ValueError, TypeError):
        return None

def parse_heroes(dotaconstants_dir: Path) -> List[HeroData]:
    """Parses hero data from JSON files, including abilities and Aghanim's upgrades."""
    heroes_json = _load_json(dotaconstants_dir, "heroes")
    hero_abilities_json = _load_json(dotaconstants_dir, "hero_abilities")
    abilities_json = _load_json(dotaconstants_dir, "abilities")
    aghs_raw = _load_json(dotaconstants_dir, "aghs_desc")

    # Map hero internal name -> Aghanim's Scepter / Shard details
    aghs_by_hero: Dict[str, Dict[str, Any]] = {}
    if isinstance(aghs_raw, list):
        for entry in aghs_raw:
            h_name = entry.get("hero_name")
            if h_name:
                aghs_by_hero[h_name] = entry

    latest_patch = get_latest_patch(dotaconstants_dir)
    heroes = []
    now = datetime.now(timezone.utc)

    for hero_id_str, h_data in heroes_json.items():
        try:
            hero_name = h_data.get("name", "")

            # Map abilities
            h_abilities_info = hero_abilities_json.get(hero_name, {})
            abilities_list = h_abilities_info.get("abilities", [])
            aghs_info = aghs_by_hero.get(hero_name, {})
            scepter_skill = (aghs_info.get("scepter_skill_name") or "").strip().lower()
            shard_skill = (aghs_info.get("shard_skill_name") or "").strip().lower()

            ability_models = []
            innate_name: Optional[str] = None
            for ab_name in abilities_list:
                if not ab_name or ab_name == "generic_hidden":
                    continue
                ab_data = abilities_json.get(ab_name, {})
                if not isinstance(ab_data, dict):
                    continue
                ab_display_name = ab_data.get("dname") or ab_name
                ab_display_lower = ab_display_name.strip().lower()

                # Parse ability types and damage type
                behavior = ab_data.get("behavior")
                if isinstance(behavior, list):
                    b_type = ", ".join(str(b) for b in behavior)
                elif isinstance(behavior, str):
                    b_type = behavior
                else:
                    b_type = "unknown"

                if ab_data.get("is_innate") or ab_data.get("innate") or (
                    isinstance(behavior, list) and "Hidden" in behavior and "Passive" in behavior
                ):
                    if innate_name is None:
                        innate_name = ab_display_name

                dmg_type = ab_data.get("dmg_type")
                if isinstance(dmg_type, list) and len(dmg_type) > 0:
                    dmg_type_str = str(dmg_type[0])
                elif isinstance(dmg_type, str):
                    dmg_type_str = dmg_type
                else:
                    dmg_type_str = None

                bkb_raw = ab_data.get("bkbpierce")
                if isinstance(bkb_raw, str):
                    pierces_immunity = True if bkb_raw.strip().lower() == "yes" else (False if bkb_raw.strip().lower() == "no" else None)
                elif isinstance(bkb_raw, bool):
                    pierces_immunity = bkb_raw
                else:
                    pierces_immunity = None

                dispellable_raw = ab_data.get("dispellable")
                dispellable_str = str(dispellable_raw) if dispellable_raw else None

                scepter_desc = None
                if aghs_info.get("has_scepter") and scepter_skill and ab_display_lower == scepter_skill:
                    scepter_desc = aghs_info.get("scepter_desc")

                shard_desc = None
                if aghs_info.get("has_shard") and shard_skill and ab_display_lower == shard_skill:
                    shard_desc = aghs_info.get("shard_desc")

                # Parse attrib into clean special_values (damage, duration, radius, etc.)
                special_values: dict[str, Any] = {}
                for attr in (ab_data.get("attrib") or []):
                    if not isinstance(attr, dict):
                        continue
                    key = attr.get("header") or attr.get("key")
                    val = attr.get("value")
                    if not key or val is None:
                        continue
                    if attr.get("generated") and attr.get("key") not in ("abilitycastrange", "abilitycastpoint"):
                        continue
                    clean_key = str(key).rstrip(":").strip()
                    val_str = "/".join(str(v) for v in val) if isinstance(val, list) else str(val)
                    if val_str and val_str != "0":
                        special_values[clean_key] = val_str

                mc = ab_data.get("mc")
                if isinstance(mc, list):
                    mana_cost = [_safe_int(x) or 0 for x in mc]
                elif isinstance(mc, str):
                    mana_cost = [_safe_int(x) or 0 for x in mc.split() if _safe_int(x) is not None]
                elif isinstance(mc, (int, float)):
                    mana_cost = [_safe_int(mc) or 0]
                else:
                    mana_cost = None

                cd = ab_data.get("cd")
                if isinstance(cd, list):
                    cooldown = [val for x in cd if (val := _safe_float(x)) is not None]
                elif isinstance(cd, str):
                    cooldown = [val for x in cd.split() if (val := _safe_float(x)) is not None]
                elif isinstance(cd, (int, float)):
                    cooldown = [_safe_float(cd)]
                else:
                    cooldown = None

                ability_models.append(AbilityData(
                    name=ab_display_name,
                    internal_name=ab_name,
                    hero=hero_name,
                    description=ab_data.get("desc", ""),
                    ability_type=b_type,
                    damage_type=dmg_type_str,
                    pierces_spell_immunity=pierces_immunity,
                    dispellable=dispellable_str,
                    cooldown=cooldown if cooldown else None,
                    mana_cost=mana_cost if mana_cost else None,
                    special_values=special_values or None,
                    aghanims_scepter=scepter_desc,
                    aghanims_shard=shard_desc,
                    lore=ab_data.get("lore", "")
                ))

            # Handle Scepter/Shard upgrades that grant a brand-new ability not in abilities_list
            existing_lower = {a.name.strip().lower() for a in ability_models}
            if aghs_info.get("has_scepter") and aghs_info.get("scepter_desc") and scepter_skill and scepter_skill not in existing_lower:
                ability_models.append(AbilityData(
                    name=aghs_info["scepter_skill_name"],
                    internal_name=f"{hero_name}_scepter_{scepter_skill.replace(' ', '_')}",
                    hero=hero_name,
                    description=aghs_info["scepter_desc"],
                    ability_type="Aghanim's Scepter Ability",
                    aghanims_scepter=aghs_info["scepter_desc"],
                ))
            if aghs_info.get("has_shard") and aghs_info.get("shard_desc") and shard_skill and shard_skill not in existing_lower:
                ability_models.append(AbilityData(
                    name=aghs_info["shard_skill_name"],
                    internal_name=f"{hero_name}_shard_{shard_skill.replace(' ', '_')}",
                    hero=hero_name,
                    description=aghs_info["shard_desc"],
                    ability_type="Aghanim's Shard Ability",
                    aghanims_shard=aghs_info["shard_desc"],
                ))
            
            # Parse Talent Tree (tier 1..4 -> hero levels 10, 15, 20, 25)
            tier_to_level = {1: 10, 2: 15, 3: 20, 4: 25}
            talents_by_level: dict[int, list[str]] = {}
            for t_entry in (h_abilities_info.get("talents") or []):
                if not isinstance(t_entry, dict):
                    continue
                t_name = t_entry.get("name", "")
                t_tier = _safe_int(t_entry.get("level"))
                lvl = tier_to_level.get(t_tier)
                if not lvl or not t_name:
                    continue
                t_dname = (abilities_json.get(t_name, {}) or {}).get("dname") or t_name.replace("special_bonus_", "").replace("_", " ")
                talents_by_level.setdefault(lvl, []).append(str(t_dname))

            talent_models = [
                TalentData(
                    level=lvl,
                    left=choices[0],
                    right=choices[1] if len(choices) > 1 else "",
                )
                for lvl, choices in sorted(talents_by_level.items())
                if choices
            ]

            roles = h_data.get("roles", [])
            hero = HeroData(
                name=h_data.get("localized_name") or hero_name,
                internal_name=hero_name,
                primary_attribute=h_data.get("primary_attr", "all"),
                attack_type=h_data.get("attack_type", "Melee"),
                roles=roles,
                base_health=_safe_float(h_data.get("base_health")),
                base_mana=_safe_float(h_data.get("base_mana")),
                base_armor=_safe_float(h_data.get("base_armor")),
                base_attack_min=_safe_int(h_data.get("base_attack_min")),
                base_attack_max=_safe_int(h_data.get("base_attack_max")),
                move_speed=_safe_int(h_data.get("move_speed")),
                abilities=ability_models,
                talents=talent_models,
                innate_ability=innate_name,
                facets=None,
                patch_version=latest_patch,
                last_updated=now
            )
            heroes.append(hero)
        except Exception as e:
            logger.warning(f"Failed to parse hero {hero_id_str}: {e}")
            
    return heroes

def parse_items(dotaconstants_dir: Path) -> List[ItemData]:
    """Parses item data from items.json including abilities, stats, and notes."""
    items_json = _load_json(dotaconstants_dir, "items")
    latest_patch = get_latest_patch(dotaconstants_dir)
    items = []
    now = datetime.now(timezone.utc)

    for item_name, i_data in items_json.items():
        if not isinstance(i_data, dict):
            continue

        try:
            # Build readable ability list & description from abilities + notes + hints
            raw_abilities = i_data.get("abilities") or []
            ab_strings: list[str] = []
            if isinstance(raw_abilities, list):
                for ab in raw_abilities:
                    if isinstance(ab, dict):
                        title = ab.get("title") or ab.get("type") or "Effect"
                        ab_type = ab.get("type") or ""
                        desc = (ab.get("description") or "").strip()
                        if desc:
                            prefix = f"{title} ({ab_type})" if ab_type else title
                            ab_strings.append(f"{prefix}: {desc}")
                    elif isinstance(ab, str) and ab.strip():
                        ab_strings.append(ab.strip())

            desc_parts = list(ab_strings)
            notes = (i_data.get("notes") or "").strip()
            if notes:
                desc_parts.append(f"Notes: {notes}")
            hints = i_data.get("hint") or []
            if isinstance(hints, list):
                for h in hints:
                    if isinstance(h, str) and h.strip():
                        desc_parts.append(h.strip())

            # Extract stats & active metadata into special_values
            special_values: dict[str, Any] = {}
            for attr in (i_data.get("attrib") or []):
                if isinstance(attr, dict) and attr.get("key"):
                    val = attr.get("value")
                    disp = attr.get("display")
                    if disp and "{value}" in str(disp) and val is not None:
                        special_values[attr["key"]] = str(disp).replace("{value}", str(val))
                    elif val is not None:
                        special_values[attr["key"]] = val
            if i_data.get("cd"):
                special_values["cooldown"] = i_data["cd"]
            if i_data.get("mc"):
                special_values["mana_cost"] = i_data["mc"]
            if i_data.get("dispellable"):
                special_values["dispellable"] = i_data["dispellable"]

            item = ItemData(
                name=i_data.get("dname") or item_name,
                internal_name=item_name,
                cost=_safe_int(i_data.get("cost")) or 0,
                description=" | ".join(desc_parts) if desc_parts else (i_data.get("desc") or ""),
                abilities=ab_strings or None,
                is_recipe=bool(i_data.get("recipe", False)),
                components=i_data.get("components"),
                category=i_data.get("qual"),
                special_values=special_values or None,
                lore=i_data.get("lore", ""),
                patch_version=latest_patch,
                last_updated=now,
            )
            items.append(item)
        except Exception as e:
            logger.warning(f"Failed to parse item {item_name}: {e}")

    return items

def parse_patch_notes(dotaconstants_dir: Path) -> List[PatchNote]:
    """Parses patch notes from patchnotes.json."""
    patchnotes_json = _load_json(dotaconstants_dir, "patchnotes")
    patch_notes = []
    
    for version, data in patchnotes_json.items():
        if not isinstance(data, dict):
            continue
            
        try:
            # General changes
            general = data.get("general", [])
            if general:
                patch_notes.append(PatchNote(
                    patch_version=version,
                    category="general",
                    target="general",
                    changes=general
                ))
                
            # Hero changes
            heroes = data.get("heroes", {})
            if isinstance(heroes, dict):
                for hero_name, changes in heroes.items():
                    patch_notes.append(PatchNote(
                        patch_version=version,
                        category="hero",
                        target=hero_name,
                        changes=changes if isinstance(changes, list) else []
                    ))
                    
            # Item changes
            items = data.get("items", {})
            if isinstance(items, dict):
                for item_name, changes in items.items():
                    patch_notes.append(PatchNote(
                        patch_version=version,
                        category="item",
                        target=item_name,
                        changes=changes if isinstance(changes, list) else []
                    ))
        except Exception as e:
            logger.warning(f"Failed to parse patch note {version}: {e}")
            
    return patch_notes

def run_full_ingestion(target_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Orchestrates the full ingestion process."""
    if target_dir is None:
        target_dir = getattr(settings, 'dotaconstants_dir', Path("/tmp/dotaconstants"))
        
    try:
        repo_dir = clone_or_pull_dotaconstants(target_dir)
        
        heroes = parse_heroes(repo_dir)
        items = parse_items(repo_dir)
        patches = parse_patch_notes(repo_dir)
        current_patch = get_latest_patch(repo_dir)
        
        return {
            "heroes": len(heroes),
            "items": len(items),
            "patches": len(patches),
            "current_patch": current_patch
        }
    except Exception as e:
        logger.error(f"Full ingestion failed: {e}")
        return {
            "heroes": 0,
            "items": 0,
            "patches": 0,
            "current_patch": "error"
        }
