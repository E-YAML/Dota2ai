"""Context assembler — formats retrieved data into LLM-ready context."""
from src.query.retriever import RetrievalResult


class ContextAssembler:
    def assemble(self, result: RetrievalResult, question: str, live_context: str = "") -> str:
        parts = []

        if result.current_patch:
            parts.append(f"## Current Patch: {result.current_patch}")

        if live_context:
            parts.append(f"## Live In-Game State (Dota 2 GSI):\n{live_context}")

        if result.heroes:
            parts.append("## Relevant Hero Data:")
            for h in result.heroes:
                lines = [
                    f"**{h.name}**",
                    f"- Primary Attribute: {h.primary_attribute}",
                    f"- Attack Type: {h.attack_type}",
                    f"- Roles: {', '.join(h.roles)}",
                ]
                if h.move_speed:
                    lines.append(f"- Move Speed: {h.move_speed}")
                if h.base_armor is not None:
                    lines.append(f"- Base Armor: {h.base_armor}")
                if h.innate_ability:
                    lines.append(f"- Innate Ability: {h.innate_ability}")
                if h.talents:
                    lines.append("- Talents (Skill Tree):")
                    for t in h.talents:
                        lines.append(f"  Level {t.level}: {t.left} | {t.right}")
                    lines.append(
                        "  Level 30: There is no separate Level 30 talent pair — instead, reaching Level 30 "
                        "automatically unlocks ALL 4 remaining unchosen talents from Levels 10, 15, 20, and 25 above "
                        "(when asked about Level 30 talents, list the Level 10–25 talents above that unlock)."
                    )
                # Explicitly flag removed features
                if h.facets is None:
                    lines.append("- Note: Hero Facets have been REMOVED from the game.")
                parts.append("\n".join(lines))

        if result.abilities:
            parts.append("## Relevant Ability Data:")
            for a in result.abilities:
                lines = [f"**{a.name}** ({a.hero})"]
                if a.description:
                    lines.append(f"- Description: {a.description}")
                if a.ability_type:
                    lines.append(f"- Type: {a.ability_type}")
                if a.damage_type:
                    lines.append(f"- Damage Type: {a.damage_type}")
                if a.pierces_spell_immunity is not None:
                    lines.append(f"- Pierces Spell Immunity: {'Yes' if a.pierces_spell_immunity else 'No'}")
                if a.dispellable:
                    lines.append(f"- Dispellable: {a.dispellable}")
                if a.cooldown:
                    lines.append(f"- Cooldown: {'/'.join(str(c) for c in a.cooldown)}")
                if a.mana_cost:
                    lines.append(f"- Mana Cost: {'/'.join(str(m) for m in a.mana_cost)}")
                if a.cast_range:
                    lines.append(f"- Cast Range: {'/'.join(str(r) for r in a.cast_range)}")
                if a.aghanims_scepter:
                    lines.append(f"- Aghanim's Scepter: {a.aghanims_scepter}")
                if a.aghanims_shard:
                    lines.append(f"- Aghanim's Shard: {a.aghanims_shard}")
                if a.special_values:
                    for k, v in a.special_values.items():
                        lines.append(f"- {k}: {v}")
                parts.append("\n".join(lines))

        if result.items:
            parts.append("## Relevant Item Data:")
            for i in result.items:
                lines = [f"**{i.name}**"]
                if i.cost:
                    lines.append(f"- Cost: {i.cost} gold")
                if i.description:
                    lines.append(f"- Description: {i.description}")
                if i.components:
                    lines.append(f"- Components: {', '.join(i.components)}")
                if i.category:
                    lines.append(f"- Category: {i.category}")
                if i.special_values:
                    for k, v in i.special_values.items():
                        lines.append(f"- {k}: {v}")
                parts.append("\n".join(lines))

        if result.graph_facts:
            parts.append("## Knowledge Graph Facts (Interactions, Upgrades & Rules):")
            for g in result.graph_facts:
                parts.append(f"- {g}")

        if getattr(result, "calculated_facts", None):
            parts.append("## Deterministic Calculations (Verified Math):")
            for c in result.calculated_facts:
                parts.append(f"- {c}")

        if getattr(result, "match_evidence", None):
            ev = result.match_evidence
            lines = [
                f"## Post-Match Evidence (OpenDota Match {ev.get('match_id')}):",
                f"- Winner: **{ev.get('winner')}** | Duration: **{ev.get('duration')}** | Score: {ev.get('radiant_score')} - {ev.get('dire_score')} | Replay Parsed: {ev.get('parsed')}",
            ]
            if ev.get("turning_points"):
                lines.append("- Gold Turning Points: " + "; ".join(ev["turning_points"]))
            if ev.get("objectives"):
                lines.append("- Key Objectives: " + ", ".join(ev["objectives"]))
            for p in (ev.get("players") or []):
                timings = f" | Key Timings: {', '.join(p['key_timings'])}" if p.get("key_timings") else ""
                items_str = ", ".join(p.get("items") or [])
                lines.append(
                    f"- [{p['team']}] **{p['hero']}** — KDA {p['kda']}, {p['gpm']} GPM, NW {p['net_worth']}g, "
                    f"HeroDmg {p['hero_damage']}, TowerDmg {p['tower_damage']} | Items: {items_str}{timings}"
                )
            parts.append("\n".join(lines))

        if getattr(result, "hero_meta", None):
            parts.append("## Live Meta, Popular Builds & Matchups (OpenDota):")
            for m in result.hero_meta:
                lines = [f"**{m.get('name', 'Hero')}**"]
                if m.get("pub_win_rate") is not None:
                    lines.append(f"- Pub Win Rate: {m['pub_win_rate']}% ({m.get('pub_pick', 0)} picks)")
                if m.get("immortal_win_rate") is not None:
                    lines.append(f"- High-MMR (Immortal) Win Rate: {m['immortal_win_rate']}%")
                if m.get("pro_win_rate") is not None:
                    lines.append(f"- Pro Win Rate: {m['pro_win_rate']}% ({m.get('pro_pick', 0)} picks, {m.get('pro_ban', 0)} bans)")
                pop = m.get("popular_items") or {}
                for phase_key, label in (
                    ("early_game_items", "Early Items"),
                    ("mid_game_items", "Mid Items"),
                    ("late_game_items", "Late Items"),
                ):
                    if pop.get(phase_key):
                        lines.append(f"- Popular {label}: {', '.join(pop[phase_key][:5])}")
                if m.get("best_against"):
                    best = ", ".join(f"{x['hero']} ({x['win_rate']}%)" for x in m["best_against"][:4])
                    lines.append(f"- Strong Against: {best}")
                if m.get("worst_against"):
                    worst = ", ".join(f"{x['hero']} ({x['win_rate']}%)" for x in m["worst_against"][:4])
                    lines.append(f"- Countered By: {worst}")
                parts.append("\n".join(lines))

        if result.mechanic_docs:
            parts.append("## Game Mechanics (from knowledge base):")
            for m in result.mechanic_docs:
                parts.append(f"- {m}")

        if result.patch_docs:
            parts.append("## Recent Patch Changes:")
            for p in result.patch_docs:
                parts.append(f"- {p}")

        if "facet" in question.lower():
            parts.append("## Game Features Status:\n- Note: Hero Facets have been REMOVED from the game. Heroes no longer use selectable facets and instead rely on innate abilities and talents.")

        parts.append(f"## Confidence Level: {result.confidence}")
        parts.append(f"## User Question:\n{question}")

        return "\n\n".join(parts)
