import json
import unittest
from unittest.mock import patch

from test_live_contract import analysis, provider


class VisualClozeTest(unittest.TestCase):
    def test_replaces_ocr_regions_with_answer_only_word_mask(self):
        request = provider.AnalysisRequest(b"image", 1000, 1000, (
            provider.Word(1, "Energy carrier:", (1, 1, 1), 40, 100, 130, 20),
            provider.Word(2, "ATP", (1, 1, 1), 180, 100, 35, 20),
        ), "")
        reply = dict(operations=[dict(op="ADD_MASK", id="answer", group="energy",
                                      word_ids=[2], box=[])], corrections=[], pearls=[])
        with patch.object(analysis, "infer", return_value=json.dumps(reply)) as infer:
            result = analysis.analyze_visual_cloze("Page 1", request, {}, None, None, "Step 1", "")
        payload = infer.call_args.args[5]
        self.assertEqual(payload["masks"], [])
        self.assertIn("Preserve question stems", payload["instruction"])
        self.assertEqual(len(result["masks"]), 1)
        self.assertGreater(result["masks"][0]["box"][0], .17)

    def test_empty_ai_response_leaves_no_ocr_boxes(self):
        request = provider.AnalysisRequest(b"image", 1000, 1000, (), "")
        reply = dict(operations=[], corrections=[], pearls=[])
        with patch.object(analysis, "infer", return_value=json.dumps(reply)):
            result = analysis.analyze_visual_cloze("Page 1", request, {}, None, None, "Step 1", "")
        self.assertEqual(result["masks"], [])
