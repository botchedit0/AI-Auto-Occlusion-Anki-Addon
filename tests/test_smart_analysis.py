import importlib
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

# Load pure modules without running Anki's add-on initialization hook.
package = ModuleType("smart_occlusion_tests")
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
provider = importlib.import_module(f"{package.__name__}.smart_provider")
analysis = importlib.import_module(f"{package.__name__}.smart_analysis")
ocr = importlib.import_module(f"{package.__name__}.ocr_engine")


import mock_provider


class SmartAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.words = tuple(
            provider.Word(i, text, (1, 1, i // 4), 12 * (i % 4), 15 * (i // 4), 10, 12)
            for i, text in enumerate("Insulin raises blood glucose This also raises levels".split())
        )
        self.request = provider.AnalysisRequest(b"", 60, 40, self.words, "")
        self.raw = mock_provider.MockProvider().analyze(self.request)

    def test_mock_groups_duplicates_and_offers_fixture_correction(self):
        result = mock_provider.validate_response(self.raw, self.words)
        self.assertEqual([mask["top"] for mask in result["concepts"][0]["masks"]], [0, 15])
        self.assertEqual(result["corrections"][0]["correction"], "Insulin lowers blood glucose.")

    def test_word_geometry_is_clipped_and_tsv_quotes_remain_literal(self):
        tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
               '5\t1\t1\t1\t1\t1\t-2\t2\t5\t8\t65\t"y\n'
               "5\t1\t1\t1\t1\t2\t9\t2\t4\t8\t92\t22\n")
        words = analysis.words_from_tsv(ocr._parse_tsv_to_dict(tsv), 10, 8)
        self.assertEqual([(w.text, w.left, w.width, w.height) for w in words],
                         [('"y', 0, 3, 6), ("22", 9, 1, 6)])

    def test_rejects_invalid_or_reused_ids(self):
        for ids in ([False], [100], [1, 1], [6], []):
            with self.subTest(ids=ids):
                payload = json.loads(self.raw)
                payload["concepts"][1]["word_ids"] = ids
                with self.assertRaises(ValueError):
                    mock_provider.validate_response(json.dumps(payload), self.words)

    def test_rejects_extra_fields_and_overlong_text(self):
        malformed = json.loads(self.raw)
        malformed["concepts"][0]["pearl"] = "y" * 181
        with self.assertRaises(ValueError):
            mock_provider.validate_response(json.dumps(malformed), self.words)
        malformed["concepts"][0]["pearl"] = ""
        malformed["concepts"][0]["coordinates"] = [1, 2, 3, 4]
        with self.assertRaises(ValueError):
            mock_provider.validate_response(json.dumps(malformed), self.words)

    def test_unavailable_provider_fails_without_ocr_or_fallback(self):
        with patch.object(analysis, "_recognize") as recognize:
            with self.assertRaisesRegex(ValueError, "provider is unavailable"):
                analysis.analyze_image({"imageData": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"},
                                       {"smart_provider": "openai"})
            recognize.assert_not_called()


if __name__ == "__main__":
    unittest.main()
