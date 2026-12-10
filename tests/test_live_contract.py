"""Protocol and geometry regression tests. All remote HTTP fixtures are test-only."""
import base64
import copy
import importlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import ModuleType
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
from unittest.mock import patch

package = ModuleType("anki_io_contract")
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules[package.__name__] = package
auth, ai, edits, provider, analysis = [
    importlib.import_module(package.__name__ + "." + module)
    for module in ("smart_session", "smart_inference", "smart_edits", "smart_provider", "smart_analysis")
]


def stream(*events):
    return io.BytesIO(b"".join(b"event: response\ndata: " + json.dumps(e).encode() + b"\r\n\r\n" for e in events))


class TestEdits(unittest.TestCase):
    words = (provider.Word(3,"motor",(1,1,1),10,20,12,10), provider.Word(9,"cortex",(1,1,1),24,20,16,10))
    request = provider.AnalysisRequest(b"png",100,100,words,"")

    def apply(self, before, *ops):
        raw = json.dumps(dict(operations=ops, pearls=[], corrections=[]))
        return edits.apply_edits(raw, before, self.request)

    def add(self, id="a", group="motor", op="ADD_MASK"):
        return dict(op=op, id=id, group=group, word_ids=[3,9], box=[])

    def test_text_geometry_diagram_group_and_followup(self):
        first = self.apply([], self.add(), dict(self.add("b",op="ADD_SUPPLEMENTAL_MASK"),word_ids=[],box=[0,0,.1,.1]))
        a,b = first["masks"]
        self.assertEqual(a["box"], [.1,.2,.3,.1])
        self.assertEqual(a["group"], b["group"])
        for action in ("RESIZE_MASK", "MOVE_MASK", "REPLACE_MASK"):
            changed = self.apply(first["masks"], dict(self.add(op=action),word_ids=[],box=[.5,.3,.2,.1]))
            self.assertEqual(changed["masks"][0]["id"], "a")
            self.assertEqual(changed["masks"][1],b)
        ungrouped = self.apply(first["masks"],dict(op="UNGROUP_MASKS",ids=["b"]))["masks"]
        self.assertNotEqual(ungrouped[0]["group"],ungrouped[1]["group"])
        grouped = self.apply(ungrouped,dict(op="GROUP_MASKS",ids=["a","b"]))["masks"]
        self.assertEqual(grouped,first["masks"])
        result = self.apply(grouped,dict(op="REMOVE_MASK",id="a"),dict(op="UPDATE_BACK_EXTRA",mask_id="b",topic="Motor cortex",text="Explanation"))
        self.assertEqual(result["masks"],[b])
        self.assertEqual(result["extra"],[dict(mask_id="b",topic="Motor cortex",text="Explanation")])

    def test_bad_edits_leave_input_unchanged(self):
        before = self.apply([],self.add())["masks"]
        original = copy.deepcopy(before)
        for bad in (self.add(), dict(self.add("z"),word_ids=[99]), dict(self.add("z"),word_ids=[],box=[.9,0,.2,.1]),
                    dict(self.add("z"),word_ids=[],box=[True,0,.2,.1]), self.add("z","missing","ADD_SUPPLEMENTAL_MASK"),
                    dict(op="REMOVE_MASK",id="missing")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.apply(before,bad)
        self.assertEqual(original,before)
        before[0]["locked"] = True
        with self.assertRaises(ValueError):
            self.apply(before,dict(op="REMOVE_MASK",id="a"))


class TestInference(unittest.TestCase):
    def test_completion_and_late_failure(self):
        event = {"type":"response.output_text.delta","delta":"hello"}
        self.assertEqual(ai.read_stream(stream(event, {"type":"response.completed"}), threading.Event()), "hello")
        for ending in (None, {"type":"response.incomplete"}, {"type":"response.failed",
                       "response":{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}}):
            with self.subTest(ending=ending), self.assertRaises(ValueError):
                ai.read_stream(stream(event,*([ending] if ending else [])), threading.Event())

    def test_actual_image_bytes_state_and_no_retry(self):
        sent = {}
        def endpoint(url, data, headers):
            sent.update(json.loads(data))
            self.assertEqual(url, auth.RESOURCE + "/responses")
            return stream({"type":"response.output_text.delta","delta":"{}"},{"type":"response.completed"})
        req = TestEdits.request
        context = dict(masks=[{"id":"a"}],history=[{"instruction":"previous"}],instruction="modify")
        with patch.object(ai,"models",return_value=[("vision","Vision")]), patch.object(ai,"bearer",return_value={}), \
             patch.object(ai,"http",side_effect=endpoint) as call:
            self.assertEqual(ai.infer("chatgpt",None,"a","vision",req,context,auth.Cancellation()),"{}")
            call.assert_called_once()
        self.assertIs(sent["store"],False)
        self.assertIs(sent["stream"],True)
        text,image = sent["input"][0]["content"]
        self.assertEqual(base64.b64decode(image["image_url"].split(",")[1]),req.png)
        self.assertEqual(json.loads(text["text"])["history"],context["history"])
        self.assertEqual(json.loads(text["text"])["words"][0]["line"],[1,1,1])
        self.assertTrue(sent["text"]["format"]["strict"])

    def test_picker_filters_hidden_and_nonvision(self):
        rows = [{"visibility":"list","slug":"v","input_modalities":["image"]},
                {"visibility":"list","slug":"text","input_modalities":["text"]},
                {"visibility":"hide","slug":"hidden","input_modalities":["image"]}]
        with patch.object(ai,"bearer",return_value={}),patch.object(ai,"json_http",return_value={"models":rows}):
            self.assertEqual(ai.models("chatgpt",None,""),[("v","v")])


class TestOllama(unittest.TestCase):
    def test_discovery_and_vision_request_stay_local(self):
        calls = []
        def catalog(url, **kwargs):
            calls.append(url)
            if url.endswith("/tags"):
                return {"models":[{"name":n} for n in ("text","vision","remote","remote:cloud")]}
            name = json.loads(kwargs["data"])["model"]
            return {"capabilities":["vision"] if name != "text" else ["completion"],
                    "remote_host":"elsewhere" if name == "remote" else ""}
        def chat(url, headers, data):
            self.assertEqual(url, ai.OLLAMA + "/chat")
            body = json.loads(data)
            self.assertEqual(base64.b64decode(body["messages"][1]["images"][0]),TestEdits.request.png)
            self.assertIn("operations",body["format"]["properties"])
            return io.BytesIO(b'{"done":true,"message":{"content":"{}"}}')
        with patch.object(ai,"json_http",side_effect=catalog),patch.object(ai,"http",side_effect=chat):
            self.assertEqual(ai.models("ollama",None,None),[("vision","vision")])
            self.assertEqual(ai.infer("ollama", None, None, "vision", TestEdits.request,
                             dict(masks=[],history=[],instruction="study"), auth.Cancellation()), "{}")
        self.assertTrue(all(url.startswith("http://127.0.0.1:11434/") for url in calls))


class TestAuth(unittest.TestCase):
    tokens = dict(access_token="access", refresh_token="refresh", scope=auth.DIRECT,
                  token_type="Bearer", id_token="test", expires_in=3600)

    def setUp(self):
        super().setUp()
        self.vault = {}
        hook = patch.object(auth, "credential_item", side_effect=self.vault_item)
        hook.start()
        self.addCleanup(hook.stop)

    def vault_item(self, host, data=None):
        if data is None:
            return self.vault[host]
        self.vault[host] = data

    @unittest.skipIf(os.name == "nt", "Windows keeps its encrypted DPAPI file")
    def test_legacy_tokens_leave_no_file_or_command_output(self):
        from contextlib import redirect_stderr, redirect_stdout
        with tempfile.TemporaryDirectory() as base:
            store = auth.Store(base)
            store.folder.mkdir()
            synthetic_token = "fixture-secret-do-not-log"
            state = {"host": "fixture-host", "accounts": {"c": {"refresh_token": synthetic_token}}}
            store.path.write_text(json.dumps(state))
            output = io.StringIO()
            with redirect_stdout(output), redirect_stderr(output), store.locked():
                self.assertEqual(store.read(), state)
                self.assertEqual(auth.Store(base).read(), state)
            self.assertFalse(store.path.exists())
            for file in store.folder.iterdir():
                self.assertNotIn(synthetic_token.encode(), file.read_bytes())
            self.assertNotIn(synthetic_token, output.getvalue())

    @unittest.skipIf(os.name == "nt", "Windows keeps its encrypted DPAPI file")
    def test_migration_preserves_old_file_if_vault_verification_fails(self):
        with tempfile.TemporaryDirectory() as base:
            store = auth.Store(base)
            store.folder.mkdir()
            state = {"host": "fixture-host", "accounts": {"c": {"refresh_token": "fixture"}}}
            data = json.dumps(state)
            store.path.write_text(data)
            with patch.object(auth, "credential_item", return_value=b"wrong"), store.locked():
                with self.assertRaisesRegex(ValueError, "verify"):
                    store.read()
            self.assertEqual(store.path.read_text(), data)
            self.assertFalse(store.pointer.exists())

    def test_loopback_registration_and_revocation(self):
        observed = {}
        def browser(url):
            params = parse_qs(urlsplit(url).query)
            observed.update(params)
            self.assertTrue(url.startswith(auth.ISSUER + "/api/accounts/authorize?"))
            callback = params["redirect_uri"][0] + "?" + urlencode(dict(state=params["state"][0],code="test",client_id="issued"))
            def visit():
                with urlopen(callback, timeout=4) as response:
                    response.read()
            threading.Thread(target=visit).start()
            return True
        def exchange(url, data):
            q = parse_qs(data.decode())
            self.assertEqual(q["client_id"],["issued"])
            self.assertEqual(q["redirect_uri"],observed["redirect_uri"])
            digest = auth.hashlib.sha256(q["code_verifier"][0].encode()).digest()
            self.assertEqual(observed["code_challenge"],[auth.b64url(digest)])
            return self.tokens
        with tempfile.TemporaryDirectory() as base:
            store = auth.Store(base)
            with patch.object(auth.webbrowser,"open",side_effect=browser), patch.object(auth,"json_http",side_effect=exchange), \
                 patch.object(auth,"identity",return_value={"sub":"person","email":"example"}):
                client = auth.sign_in(store)
            self.assertEqual(client,"issued")
            self.assertEqual(auth.access(auth.Store(base),client),"access")
            if os.name != "nt":
                self.assertFalse(store.path.exists())
                self.assertEqual(store.pointer.stat().st_mode & 0o777,0o600)
            with patch.object(auth,"metadata",side_effect=ValueError("offline")), self.assertRaises(ValueError):
                auth.sign_out(store,client)
            self.assertFalse(store.labels()[client][1])
            with self.assertRaises(ValueError):
                auth.access(store,client)

    def test_denial_wrong_state_client_and_scope(self):
        good = dict(state=["state"],code=["c"],client_id=["registered"])
        for patch_ in (dict(state=["bad"]),dict(error=["access_denied"]),dict(code=[]),dict(client_id=["other"])):
            with self.assertRaises(ValueError):
                auth.callback(dict(good,**patch_),"state","registered")
        with self.assertRaises(ValueError):
            auth.credentials(dict(self.tokens,scope="openid"))

    def test_signed_identity_and_wrong_nonce_subject_or_signature(self):
        try:
            from cryptography.hazmat.primitives.asymmetric import rsa, padding
            from cryptography.hazmat.primitives import hashes
        except ImportError:
            self.skipTest("RSA test fixture generator unavailable")
        key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
        nums = key.public_key().public_numbers()
        def number(x):
            return auth.b64url(x.to_bytes((x.bit_length()+7)//8,"big"))
        jwk = dict(kid="local", kty="RSA", n=number(nums.n),e=number(nums.e))
        header = auth.b64url(b'{"alg":"RS256","kid":"local"}')
        def signed(**overrides):
            claims = dict(iss=auth.ISSUER,aud="client",nonce="nonce",sub="s",exp=time.time()+60)
            claims.update(overrides)
            first = header + "." + auth.b64url(json.dumps(claims).encode())
            return first + "." + auth.b64url(key.sign(first.encode(),padding.PKCS1v15(),hashes.SHA256()))
        with patch.object(auth,"metadata",return_value={"jwks_uri":auth.ISSUER+"/keys"}), \
             patch.object(auth,"json_http",return_value={"keys":[jwk]}):
            self.assertEqual(auth.identity(signed(),"client","nonce")["sub"],"s")
            for token in (signed(sub=""),signed(nonce="wrong"),signed(iss="else"),signed(exp=0),signed(aud="else"),
                          signed().rsplit(".",1)[0]+".AA"):
                with self.assertRaises(ValueError):
                    auth.identity(token,"client","nonce")

    def test_rotating_refresh_serialized(self):
        with tempfile.TemporaryDirectory() as base:
            store = auth.Store(base)
            with store.locked():
                state = store.read()
                state["accounts"]["x"] = dict(auth.credentials(self.tokens), expires=0)
                store.save(state)
            results = []
            with patch.object(auth,"json_http",return_value=dict(self.tokens,access_token="next",refresh_token="next-refresh")) as refresh:
                workers = [threading.Thread(target=lambda:results.append(auth.access(store,"x"))) for _ in range(2)]
                for w in workers: w.start()
                for w in workers: w.join()
                refresh.assert_called_once()
            self.assertEqual(results,["next","next"])
