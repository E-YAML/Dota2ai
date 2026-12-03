import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from src.ingestion.graph_extractor import PatchGraphExtractor, parse_extracted_json
from src.ingestion.liquipedia import parse_liquipedia_html
from src.ingestion.valve_patches import parse_valve_patch_payload
from src.knowledge.models import PatchNote


class TestPhase3MultiSourceIngestion(unittest.TestCase):
    def test_parse_valve_patch_payload(self):
        payload = {
            "patch_number": "7.42",
            "patch_timestamp": 1796299200,
            "general_notes": [
                {"note": "<b>Tormentor</b> spawn time adjusted to 15:00."},
            ],
            "items": [
                {
                    "ability_name": "Blade Mail",
                    "ability_notes": [{"note": "Damage return reduced from 85% to 80%."}],
                }
            ],
            "heroes": [
                {
                    "hero_name": "Legion Commander",
                    "hero_notes": [{"note": "Base armor increased by 1."}],
                    "talent_notes": [{"note": "Level 15 Talent changed."}],
                    "abilities": [
                        {
                            "ability_name": "Duel",
                            "ability_notes": [{"note": "Duration rescaled from 4/4.75/5.5 to 4.25/5/5.75."}],
                        }
                    ],
                }
            ],
        }
        notes = parse_valve_patch_payload(payload)
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes[0].patch_version, "7.42")
        self.assertEqual(notes[0].category, "general")
        self.assertIn("Tormentor spawn time adjusted to 15:00.", notes[0].changes[0])
        self.assertEqual(notes[1].target, "Blade Mail")
        self.assertEqual(notes[2].target, "Legion Commander")
        self.assertTrue(any(c.startswith("[Duel]") for c in notes[2].changes))

    def test_parse_liquipedia_html(self):
        html = """
        <html><body>
          <div class="mw-parser-output">
            <script>console.log("ignore")</script>
            <h2>Dispel<span class="mw-editsection">[edit]</span></h2>
            <p>Dispels remove status effects from units. Strong dispels remove stuns and hard disables.</p>
            <ul>
              <li>Basic Dispel removes slows and silences.</li>
              <li>Strong Dispel removes stuns.</li>
            </ul>
          </div>
        </body></html>
        """
        chunks = parse_liquipedia_html(html, "Dispel")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["category"], "mechanics")
        self.assertIn("Strong dispels remove stuns", chunks[0]["content"])
        self.assertNotIn("[edit]", chunks[0]["content"])
        self.assertNotIn("console.log", chunks[0]["content"])

    def test_graph_extractor_parses_and_caches(self):
        raw_json = """```json
        {
          "patch_version": "7.42",
          "interactions": [
            {"source_ability": "Culling Blade", "target_ability": "Shallow Grave", "outcome": "does_not_kill", "rule": "Shallow Grave prevents lethal damage."}
          ],
          "mechanic_edges": [
            {"source_type": "Ability", "source_name": "Press The Attack", "rel_type": "APPLIES", "target_type": "Mechanic", "target_name": "Strong Dispel", "detail": "Removes stuns."}
          ],
          "removed_features": [
            {"feature_name": "Hero Facets", "summary": "Removed from the game."}
          ]
        }
        ```"""
        parsed = parse_extracted_json(raw_json, "7.42")
        self.assertEqual(len(parsed.interactions), 1)
        self.assertEqual(parsed.removed_features[0].feature_name, "Hero Facets")

        mock_llm = MagicMock()
        mock_llm.is_available = True
        mock_llm.ask.return_value = raw_json

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            extractor = PatchGraphExtractor(llm=mock_llm)
            notes = [PatchNote(patch_version="7.42", category="hero", target="Axe", changes=["Culling Blade damage pure"])]

            res1 = extractor.extract_from_patch_notes(notes, "7.42", cache_dir=Path(tmp))
            res2 = extractor.extract_from_patch_notes(notes, "7.42", cache_dir=Path(tmp))

            self.assertEqual(len(res1.interactions), 1)
            self.assertEqual(len(res2.interactions), 1)
            # Second call should read from cache without calling LLM again
            self.assertEqual(mock_llm.ask.call_count, 1)


if __name__ == "__main__":
    unittest.main()
