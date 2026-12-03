"""
Pydantic data models representing the structured game state for the Dota 2 AI Assistant.
"""

from typing import Any
from datetime import datetime
from pydantic import BaseModel, Field

class AbilityData(BaseModel):
    """Represents a single ability."""
    name: str
    internal_name: str
    hero: str
    description: str | None = None
    ability_type: str
    damage_type: str | None = None
    pierces_spell_immunity: bool | None = None
    dispellable: str | None = None
    cooldown: list[float] | None = None
    mana_cost: list[int] | None = None
    cast_range: list[int] | None = None
    special_values: dict[str, Any] | None = None
    aghanims_scepter: str | None = None
    aghanims_shard: str | None = None
    lore: str | None = None
    notes: list[str] | None = None

class TalentData(BaseModel):
    """Represents a talent choice."""
    level: int
    left: str
    right: str

class HeroData(BaseModel):
    """Represents a hero."""
    name: str
    internal_name: str
    primary_attribute: str
    attack_type: str
    roles: list[str]
    base_health: float | None = None
    base_mana: float | None = None
    base_armor: float | None = None
    base_attack_min: int | None = None
    base_attack_max: int | None = None
    move_speed: int | None = None
    abilities: list[AbilityData] = Field(default_factory=list)
    talents: list[TalentData] = Field(default_factory=list)
    innate_ability: str | None = None
    facets: None = None
    patch_version: str
    last_updated: datetime

class ItemData(BaseModel):
    """Represents an item."""
    name: str
    internal_name: str
    cost: int | None = None
    description: str | None = None
    abilities: list[str] | None = None
    components: list[str] | None = None
    is_recipe: bool = False
    category: str | None = None
    special_values: dict[str, Any] | None = None
    lore: str | None = None
    patch_version: str
    last_updated: datetime

class PatchNote(BaseModel):
    """A single patch note entry."""
    patch_version: str
    date: datetime | None = None
    category: str
    target: str | None = None
    changes: list[str] = Field(default_factory=list)

class GameState(BaseModel):
    """Current overall game state metadata."""
    current_patch: str
    last_updated: datetime
    total_heroes: int
    total_items: int
    data_sources: list[str] = Field(default_factory=list)
