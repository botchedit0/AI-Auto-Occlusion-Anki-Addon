"""Exercise the shipped panel in Chromium with an isolated native API test double."""
import base64
import io
import json
import subprocess
import shutil
import unittest
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

from test_live_contract import analysis, edits, provider
from test_live_contract import package
import importlib
ocr = importlib.import_module(package.__name__ + ".ocr_engine")


@unittest.skipUnless(sync_playwright and shutil.which("chromium") and shutil.which("tesseract"),
                     "optional system Chromium, Playwright, Pillow and Tesseract required")
class TestEditor(unittest.TestCase):
    def test_ocr_and_conversational_preview_apply_undo(self):
        command = subprocess.run([shutil.which("chromium"), "--version"], capture_output=True)
        if command.returncode:
            self.skipTest("Chromium launcher has no browser executable")
        image = Image.new("RGB",(720,160),"white")
        font = ImageFont.truetype("DejaVuSans.ttf",36)
        ImageDraw.Draw(image).text((20,50),"Precentral gyrus: primary motor cortex",font=font,fill="black")
        buffer = io.BytesIO()
        image.save(buffer,format="PNG")
        png = buffer.getvalue()
        tsv, _ = ocr._recognize(png, image.size, {})
        words = analysis.words_from_tsv(tsv,*image.size)
        ids = [w.id for w in words if w.text.lower() in ("primary","motor","cortex")]
        self.assertEqual(len(ids),3)
        request = provider.AnalysisRequest(png,*image.size,words,"")
        replies = [
            {"op":"ADD_MASK","id":"answer","group":"motor","word_ids":ids,"box":[]},
            {"op":"MOVE_MASK","id":"answer","group":"motor","word_ids":[],"box":[.25,.25,.2,.2]},
        ]
        calls = []
        def respond(data):
            payload = json.loads(data)
            calls.append(payload)
            raw = json.dumps(dict(operations=[replies[len(calls)-1]],pearls=[dict(mask_id="answer",topic="Motor cortex",text="Fixture pearl")],corrections=[]))
            return edits.apply_edits(raw,payload["masks"],request)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"),headless=True)
            page = browser.new_page()
            page.set_default_timeout(4000)
            page.expose_function("analyzeFixture",respond)
            page.set_content('<div id="toolbar"></div><img id="image" src="data:image/png;base64,'
                             +base64.b64encode(png).decode()+'">')
            page.evaluate("""() => {
                window.objects = [{id:"boundingBox",fill:"transparent"}];
                window.canvas = {getObjects:()=>objects, remove:o=>objects.splice(objects.indexOf(o),1),
                    insertAt:(o,i)=>objects.splice(i,0,o), discardActiveObject:()=>{}};
                window.maskEditor = {getShapes:()=>objects.slice(1).map(o=>o.shape),
                    Rectangle:class {constructor(v){Object.assign(this,v)}},
                    addShape:(_,s)=>objects.push({type:"rect",fill:"yellow",width:100,height:100,shape:s}),
                    redraw:()=>{}};
                window.getNoteId=()=>16; window.saveOcclusions=()=>{}; window.saveNow=async()=>{};
                window.getNoteInfo=()=>({fields:["previous"],id:"16",mid:"1"});
                window.extra="previous"; window.setFields=(names,values)=>{window.extra=values[0]};
                window.pycmd = async (cmd,cb) => {
                    if(cmd.startsWith("smartOcclusionPanel") || cmd.startsWith("smartOcclusionSavePrompt:")) return;
                    if(cmd==="smartOcclusionInfo") return cb({model:"test fixture",provider:"test",saved:true,modern:true,reserved:[3]});
                    if(cmd.startsWith("smartOcclusionExtra:")){
                        const payload=JSON.parse(cmd.slice(cmd.indexOf(":")+1));
                        const val=payload.undo?payload.undo[0]:window.extra+payload.lines.map(line=>line.text).join(" ");
                        cb({fields:[["Back Extra",val]],index:0,undo:[window.extra,val]}); return;
                    }
                    const [,id] = cmd.split(":"); const body=cmd.slice(cmd.indexOf(":",cmd.indexOf(":")+1)+1);
                    const res=await analyzeFixture(body); SmartOcclusion.receive({...res,requestId:id});
                };
            }""")
            page.add_script_tag(path=str(Path(__file__).resolve().parents[1]/"smart_editor.js"))
            page.evaluate("SmartOcclusion.addButtons(document.getElementById('toolbar'))")
            page.get_by_role("button",name="Smart Occlusion",exact=True).click()
            # Reproduce Anki's window-level canvas pan handler and a long results list.
            page.evaluate("""() => {
                window.canvasWheels = 0;
                window.addEventListener("wheel", event => {
                    canvasWheels++; event.preventDefault();
                }, {passive:false});
                const spacer = document.createElement("div");
                spacer.id = "scroll-fixture";
                spacer.style.height = "150vh";
                document.querySelector("dialog").append(spacer);
            }""")
            self.assertTrue(page.evaluate("""() => {
                const r = document.querySelector("dialog").getBoundingClientRect();
                return r.width * r.height >= innerWidth * innerHeight / 2;
            }"""))
            page.locator("dialog img").hover()
            page.mouse.wheel(0, 300)
            page.wait_for_function("document.querySelector('dialog').scrollTop > 0")
            self.assertEqual(page.evaluate("canvasWheels"), 0)
            page.evaluate("document.getElementById('scroll-fixture').remove()")
            preset = page.get_by_role("combobox", name="Study goal")
            preset.select_option(label="Medical student · USMLE Step 2 CK")
            instruction = page.get_by_role("textbox").input_value()
            self.assertIn("USMLE Step 2 CK", instruction)
            page.get_by_role("button",name="Analyze Image").click()
            page.get_by_text("1 proposed edits",exact=False).wait_for()
            page.get_by_role("button",name="Modify Existing Masks").click()
            mask = page.get_by_role("checkbox", name="Card 4", exact=True)
            mask.uncheck()
            self.assertFalse(mask.is_checked())
            mask.check()
            page.get_by_role("textbox").fill("Move the answer")
            page.get_by_role("button",name="Analyze Image").click()
            page.wait_for_function("document.querySelectorAll('dialog .smart-explanations input[type=checkbox]').length===2")
            self.assertEqual(calls[1]["masks"][0]["id"],"answer")
            self.assertEqual(calls[1]["history"][0]["instruction"],instruction)
            page.get_by_role("button",name="Undo AI Changes").click()
            self.assertEqual(len(page.locator(".smart-explanations input").all()),1)
            page.locator(".smart-explanations input").check()
            page.get_by_role("button",name="Accept Changes").click()
            page.get_by_text("Applied to the native editor.").wait_for()
            self.assertIn("Fixture pearl",page.evaluate("extra"))
            self.assertEqual(page.evaluate("objects[1].shape.ordinal"),4)
            self.assertRegex(page.evaluate("objects[1].shape.fill"),r"^hsl\(\d+,85%,66%\)$")
            page.on("dialog",lambda dialog:dialog.accept())
            page.get_by_role("button",name="Undo AI Changes").click()
            page.get_by_text("Undid the last AI change.").wait_for()
            self.assertEqual(page.evaluate("[objects.length,extra]"),[1,"previous"])
            browser.close()
