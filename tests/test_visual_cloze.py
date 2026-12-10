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


    def test_multiple_choice_visibility_combinations(self):
        for mask in range(8):
            with self.subTest(mask=mask):
                instruction = analysis.multiple_choice_instruction(mask)
                covered = instruction.split("Cover when present: ")[1].splitlines()[0]
                for index, name in enumerate(analysis.MCQ_REGIONS):
                    self.assertEqual(name in covered, bool(mask & (1 << index)))
                self.assertIn("keep the entire vignette", instruction)

    def test_mcq_explanations_keep_only_question_linked_entries(self):
        result = {
            "masks": [{"id": "choices", "group": "mcq-1"}, {"id": "term", "group": "term"}],
            "extra": [{"mask_id": "choices", "text": "AI-inferred: B"}, {"mask_id": "term", "text": "Other"}],
        }
        self.assertEqual(analysis.multiple_choice_extras(result), [result["extra"][0]])

    def test_retry_rounds_start_after_all_untried_pages(self):
        stop = unittest.mock.Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = False
        attempts = []

        def analyze_page(page):
            attempts.append(page)
            if page == 2 and attempts.count(page) < 3:
                raise TimeoutError("temporary")
            if page == 4:
                raise ValueError("invalid response")
            return page

        results = list(analysis.analyze_page_queue(
            [1, 2, 3, 4, 5], analyze_page, stop, unittest.mock.Mock(), retries=2))
        self.assertEqual(attempts, [1, 2, 3, 4, 5, 2, 4, 2, 4])
        self.assertEqual(results[-2], (2, 2, 2, None))
        self.assertIsInstance(results[-1][-1], ValueError)

    def test_account_failure_stops_without_retry(self):
        attempt = unittest.mock.Mock(side_effect=analysis.ProviderError("quota exhausted"))
        stop = unittest.mock.Mock()
        stop.is_set.return_value = False
        results = list(analysis.analyze_page_queue([1, 2], attempt, stop, unittest.mock.Mock()))
        self.assertEqual(len(results), 1)
        self.assertIsInstance(results[0][-1], analysis.ProviderError)
        attempt.assert_called_once_with(1)
        stop.wait.assert_not_called()

    def test_retry_setting_can_disable_or_extend_retries(self):
        for configured in (0, 10):
            with self.subTest(retries=configured):
                stop = unittest.mock.Mock()
                stop.is_set.return_value = False
                stop.wait.return_value = False
                attempt = unittest.mock.Mock(side_effect=TimeoutError("fixture"))
                retries = analysis.configured_page_retries({"smart_page_retries": configured})
                results = list(analysis.analyze_page_queue(
                    [1], attempt, stop, unittest.mock.Mock(), retries=retries))
                self.assertEqual(len(results), configured + 1)
                self.assertEqual(attempt.call_count, configured + 1)
