"""Minimal MCP (Model Context Protocol) JSON-RPC 2.0 handler for Dota 2 AI Assistant.

Allows Claude Desktop, Cursor, Antigravity, or other MCP clients to query
live patch knowledge, hero/item stats, match evidence, and calculators over HTTP POST /mcp.
"""

from __future__ import annotations

import json
from typing import Any

from src.ingestion.opendota import OpenDotaClient
from src.query.calculators import evaluate_query_calculations
from src.query.engine import QueryEngine

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "ask_dota_assistant",
        "description": "Ask any Dota 2 question (mechanics, interactions, patches, items, world/creeps) grounded in the live patch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "The Dota 2 question to answer."}
            },
            "required": ["question"],
        },
    },
    {
        "name": "get_hero_info",
        "description": "Fetch current patch stats, innate, Level 10-25 talents, Aghanim's upgrades, and OpenDota win rate for a hero.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hero_name": {"type": "string", "description": "Hero name (e.g., Axe, Legion Commander, Witch Doctor)."}
            },
            "required": ["hero_name"],
        },
    },
    {
        "name": "analyze_match",
        "description": "Fetch OpenDota post-match evidence (winner, gold turning points, objectives, KDA, item timings) for a Match ID.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "match_id": {"type": "string", "description": "Numeric Dota 2 Match ID."}
            },
            "required": ["match_id"],
        },
    },
    {
        "name": "calculate_dota_math",
        "description": "Compute exact Dota 2 Physical/Magical EHP, Buyback cost, or XP between levels.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Numeric query (e.g., 'buyback cost at 13000 net worth')."}
            },
            "required": ["question"],
        },
    },
]


def handle_mcp_request(payload: dict[str, Any], engine: QueryEngine) -> dict[str, Any]:
    """Process a JSON-RPC 2.0 MCP request."""
    req_id = payload.get("id")
    method = payload.get("method", "")
    params = payload.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "dota2ai-mcp", "version": "2.0.0"},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if tool_name == "ask_dota_assistant":
                answer, _, res = engine.query_with_details(str(args["question"]))
                text = answer
                if res and res.current_patch:
                    text += f"\n\n[Patch {res.current_patch} | confidence={res.confidence}]"
            elif tool_name == "get_hero_info":
                hero = engine.db.get_hero(str(args["hero_name"]))
                if not hero:
                    text = f"Hero '{args['hero_name']}' not found."
                else:
                    meta = engine.db.get_hero_meta(hero.name) if hasattr(engine.db, "get_hero_meta") else None
                    data = {
                        "name": hero.name,
                        "patch": hero.patch_version,
                        "primary_attribute": hero.primary_attribute,
                        "innate_ability": hero.innate_ability,
                        "talents": [t.model_dump() for t in hero.talents],
                        "abilities": [
                            {
                                "name": a.name,
                                "damage_type": a.damage_type,
                                "pierces_spell_immunity": a.pierces_spell_immunity,
                                "aghanims_scepter": a.aghanims_scepter,
                                "aghanims_shard": a.aghanims_shard,
                            }
                            for a in hero.abilities
                        ],
                        "meta": meta,
                    }
                    text = json.dumps(data, indent=2)
            elif tool_name == "analyze_match":
                ev = OpenDotaClient(timeout=8.0).fetch_match_evidence(str(args["match_id"]))
                text = json.dumps(ev, indent=2) if ev else f"Match {args['match_id']} not found."
            elif tool_name == "calculate_dota_math":
                calcs = evaluate_query_calculations(str(args["question"]))
                text = "\n".join(calcs) if calcs else "No matching numeric Dota 2 calculation detected."
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": text}]},
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(e)}]},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
    }
