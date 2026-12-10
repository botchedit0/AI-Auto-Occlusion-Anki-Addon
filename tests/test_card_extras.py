import importlib
import json
from types import SimpleNamespace
import unittest

from test_live_contract import TestEdits as _Fixture, edits, package

extras = importlib.import_module(package.__name__ + ".card_extras")
request = _Fixture.request
del _Fixture


class CardExtrasTest(unittest.TestCase):
    def test_card_specific_backs_and_relocation(self):
        manual = "<div>My original shared note</div>"
        rows = [dict(card=2,index=1,topic="Motor",text="Correction: A < B"),
                dict(card=5,index=0,topic="Sensory",text="Step 1 pearl: Second answer")]
        field = extras.update_extras(manual, rows, [])
        def answer(number):
            return extras.card_html(field, SimpleNamespace(ord=number-1), "previewAnswer")
        self.assertIn("A &lt; B", answer(2))
        self.assertNotIn("Second answer", answer(2))
        self.assertIn("Second answer", answer(5))
        self.assertNotIn("A &lt; B", answer(5))
        self.assertEqual(answer(1), manual)
        self.assertEqual(extras.card_html(field, SimpleNamespace(ord=1), "reviewQuestion"), manual)
        field = extras.update_extras(field, [], [{"from":[2,1],"to":[7,0]},{"from":[5,0],"to":None}])
        self.assertEqual(answer(2), manual)
        self.assertEqual(answer(5), manual)
        self.assertIn("A &lt; B", answer(7))
        self.assertIn(".card7 .smart-io-card-7",field)

    def test_saved_group_color_controls_active_native_mask(self):
        inactive = '<span class="cloze-inactive" data-shape="rect" data-fill="hsl(42,85%,66%)"></span>'
        active = '<span class="cloze" data-shape="rect" data-fill="hsl(180,85%,66%)"></span>'
        card = SimpleNamespace(ord=1)
        self.assertEqual(extras.card_html(inactive, card, "reviewQuestion"), inactive)
        self.assertIn("--active-shape-color:hsl(180,85%,66%)",
                      extras.card_html(inactive + active, card, "reviewQuestion"))

    def test_custom_review_fill_keeps_a_valid_css_color(self):
        card = SimpleNamespace(ord=0)
        active = '<span class="cloze" data-shape="rect" data-fill="rgb(27,123,250)"></span>'
        self.assertIn("--active-shape-color:rgb(27,123,250)",
                      extras.card_html(active, card, "reviewQuestion"))

    def test_targets_checked_after_edits(self):
        before = [dict(id="answer", group="motor",locked=False,box=[0,0,.1,.1])]
        label = dict(topic="Motor function",mask_id="answer")
        proposal = dict(operations=[], corrections=[dict(**label,original="A",correction="B")],
                        pearls=[dict(**label,text="C")])
        self.assertEqual(edits.apply_edits(json.dumps(proposal),before,request)["pearls"][0]["mask_id"], "answer")
        proposal["operations"] = [dict(op="REMOVE_MASK",id="answer")]
        with self.assertRaisesRegex(ValueError,"missing answer mask"):
            edits.apply_edits(json.dumps(proposal),before,request)
