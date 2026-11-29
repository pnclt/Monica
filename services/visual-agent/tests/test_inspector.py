from __future__ import annotations

import base64
import io
import json
import shutil
import threading
import unittest
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler,Request,build_opener

from PIL import Image
from monica_visual.assistant.state import State
from monica_visual.call_traces import CallTraces
from monica_visual.chat_model import ChatReply,ModelConfig,validate_request
from monica_visual.codex_backend import BackendError
from monica_visual.dialogue_store import DialogueStore
from monica_visual.session_client import SessionClient
from monica_visual.session_service import SessionService,make_server


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.parent=(Path(__file__).resolve().parents[1]/"build"/"inspector-tests").resolve()
        self.root=self.parent/uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            target=self.root.resolve()
            if target.parent!=self.parent or len(target.name)!=32:
                raise RuntimeError("Invalid generated test cleanup path")
            shutil.rmtree(target)
        self.addCleanup(cleanup)
        self.transport=build_opener(ProxyHandler({}))

    def png(self):
        data=io.BytesIO()
        Image.new("RGB",(40,30),"red").save(data,format="PNG")
        return data.getvalue()

    def server(self,blocking=False,fail=False):
        entered,release=threading.Event(),threading.Event()
        store=DialogueStore(self.root/"service")
        class Backend:
            config=ModelConfig()
            def prepare(inner,payload):return validate_request(payload,inner.config.model,store)
            def complete(inner,payload,**kwargs):
                entered.set()
                if blocking and not release.wait(5):raise RuntimeError("Test backend was not released")
                if fail:raise BackendError("Synthetic model failure",uncertain=False)
                return ChatReply("已处理",{"prompt_tokens":10,"completion_tokens":2,"total_tokens":12})
        service=SessionService(self.root/"service",Backend(),assistant_root=self.root/"assistant")
        server=make_server(service,port=0)
        service.start()
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        def close():
            release.set()
            server.shutdown();server.server_close();service.close();worker.join(2)
        self.addCleanup(close)
        self.base="http://127.0.0.1:"+str(server.server_address[1])
        self.service=service
        self.client=SessionClient(self.base,service.token)
        return service,entered,release

    def viewer(self):
        with self.transport.open(self.base+"/") as response:
            self.cookie=response.headers["Set-Cookie"].split(";",1)[0]
            return response.read(),response.headers

    def get(self,path,headers=None):
        request=Request(self.base+path,headers={"Cookie":self.cookie,**(headers or {})})
        with self.transport.open(request) as response:
            return json.load(response)

    def payload(self):
        return {"model":"monica-test","messages":[{"role":"user","content":"测试过程可见"}],"stream":False}

    def test_homepage_assets_and_read_only_cookie_do_not_grant_api_auth(self):
        service,_,_=self.server()
        page,headers=self.viewer()
        self.assertIn("模型调用",page.decode("utf8"))
        self.assertNotIn(service.token.encode(),page)
        self.assertIn("HttpOnly",headers["Set-Cookie"])
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
        self.assertEqual(self.get("/ui/api/calls")["calls"],[])
        with self.transport.open(self.base+"/ui/static/dashboard.js") as response:
            self.assertIn(b"textContent",response.read())
        request=Request(self.base+"/v1/sessions",data=b"{}",headers={"Cookie":self.cookie,"Content-Type":"application/json"})
        with self.assertRaises(HTTPError) as error:self.transport.open(request)
        self.assertEqual(error.exception.code,401)

    def test_cross_origin_reads_and_host_rebinding_are_rejected(self):
        self.server();self.viewer()
        for path,headers in (("/ui/api/calls",{"Origin":"https://evil.example"}),
                             ("/ui/api/calls",{"Sec-Fetch-Site":"cross-site"}),
                             ("/",{"Sec-Fetch-Site":"cross-site"}),
                             ("/ui/api/calls",{"Host":"evil.example"})):
            with self.subTest(path=path,headers=headers),self.assertRaises(HTTPError) as error:
                self.get(path,headers)
            self.assertEqual(error.exception.code,403)
        # A user following a link into the top-level local page may bootstrap a read-only view.
        request=Request(self.base+"/",headers={"Sec-Fetch-Site":"cross-site","Sec-Fetch-Mode":"navigate","Sec-Fetch-Dest":"document"})
        with self.transport.open(request) as response:self.assertEqual(response.status,200)

    def test_live_call_waiting_running_response_and_correlation_are_visible(self):
        service,entered,release=self.server(blocking=True)
        self.viewer()
        answers=[]
        def invoke():
            answers.append(self.client.request("POST","/v1/chat/completions",self.payload(),headers={
                "X-Monica-Task-ID":"task-001","X-Monica-Conversation":quote("我的助理",safe=""),"X-Monica-Source":"notification"}))
        thread=threading.Thread(target=invoke)
        thread.start()
        self.addCleanup(lambda:(release.set(),thread.join(6)))
        self.assertTrue(entered.wait(3))
        call=self.get("/ui/api/calls")["calls"][0]
        self.assertEqual(call["status"],"running")
        self.assertEqual(call["context"]["conversation"],"我的助理")
        detail=self.get("/ui/api/calls/"+call["id"])
        self.assertEqual(detail["request"]["messages"][-1]["content"],"测试过程可见")
        self.assertEqual([e["stage"] for e in detail["events"]],["received","validated","waiting_for_model","calling_backend"])
        release.set();thread.join(5)
        detail=self.get("/ui/api/calls/"+call["id"])
        self.assertEqual(detail["status"],"completed")
        self.assertEqual(detail["response"]["choices"][0]["message"]["content"],"已处理")
        self.assertEqual(answers[0]["id"],"chatcmpl-"+call["id"])
        self.assertGreater(detail["elapsed_ms"],0)

    def test_png_trace_keeps_original_pixels_without_base64_in_detail(self):
        self.server();self.viewer()
        raw=self.png()
        encoded=base64.b64encode(raw).decode()
        payload=self.payload()
        payload["messages"][0]["content"]=[{"type":"text","text":"图片"},{"type":"image_url","image_url":{"url":"data:image/png;base64,"+encoded}}]
        result=self.client.request("POST","/v1/chat/completions",payload)
        identity=result["id"].removeprefix("chatcmpl-")
        detail=self.get("/ui/api/calls/"+identity)
        self.assertNotIn(encoded,json.dumps(detail))
        image=detail["request"]["messages"][0]["content"][1]["image_url"]
        self.assertEqual((image["width"],image["height"]),(40,30))
        request=Request(self.base+image["url"],headers={"Cookie":self.cookie})
        with self.transport.open(request) as response:self.assertEqual(response.read(),raw)
        with self.assertRaises(HTTPError):self.transport.open(self.base+image["url"])

    def test_invalid_requests_and_backend_failures_are_recorded_without_keys(self):
        service,_,_=self.server(fail=True);self.viewer()
        with self.assertRaises(RuntimeError):
            self.client.request("POST","/v1/chat/completions",{**self.payload(),"api_key":"do-not-record-this-secret"})
        first=self.get("/ui/api/calls")["calls"][0]
        detail=self.get("/ui/api/calls/"+first["id"])
        self.assertEqual(detail["http_status"],400)
        self.assertEqual(detail["request"]["api_key"],"[redacted]")
        with self.assertRaises(RuntimeError):self.client.request("POST","/v1/chat/completions",self.payload())
        second=self.get("/ui/api/calls")["calls"][0]
        detail=self.get("/ui/api/calls/"+second["id"])
        self.assertEqual(detail["http_status"],502)
        self.assertIn("Synthetic model failure",detail["error"])
        self.assertNotIn(service.token,json.dumps(detail))

    def test_task_steps_model_links_and_only_allowed_frame_files(self):
        service,_,_=self.server();self.viewer()
        assistant=State(self.root/"assistant")
        event={"id":"task-123","conversation":"我的助理","sender":"测试用户","text":"现在几点","source":"notification","received_at_ms":1000}
        assistant.ingest(event)
        frame=self.root/"assistant"/"frames"/"proof.png"
        frame.parent.mkdir();frame.write_bytes(self.png())
        assistant.trace(event["id"],"observed",{"frame":str(frame),"page":"wechat.chat"})
        self.client.request("POST","/v1/chat/completions",self.payload(),headers={"X-Monica-Task-ID":event["id"]})
        detail=self.get("/ui/api/tasks/task-123")
        self.assertEqual(len(detail["model_calls"]),1)
        self.assertEqual(detail["task"]["event"]["text"],"现在几点")
        self.assertIn("frame_asset",detail["events"][0]["detail"])
        outside=self.root/"outside.png";outside.write_bytes(self.png())
        self.assertNotIn("frame_asset",service.inspector.enrich({"frame":str(outside)}))
        self.assertEqual(self.get("/ui/api/assistant")["incoming"][0]["id"],event["id"])

    def test_interrupted_call_is_marked_without_model_replay(self):
        traces=CallTraces(self.root/"traces")
        call=traces.begin(kind="chat_completion",model="test",backend="codex",request=self.payload())
        call.event("calling_backend",status="running")
        restored=CallTraces(self.root/"traces")
        self.assertEqual(restored.get(call.id)["status"],"interrupted")
        self.assertEqual(len(restored.listing()["calls"]),1)

    def test_completed_status_and_reply_are_committed_together(self):
        traces=CallTraces(self.root/"traces")
        call=traces.begin(kind="chat_completion",model="test",backend="codex",request=self.payload())
        with traces.connect() as db:
            db.executescript("""CREATE TRIGGER require_reply BEFORE UPDATE OF status ON calls
                WHEN NEW.status='completed' AND NEW.response IS NULL
                BEGIN SELECT RAISE(ABORT,'completed call must already contain its response'); END;""")
        call.finish({"choices":[{"message":{"role":"assistant","content":"ok"}}]})
        detail=traces.get(call.id)
        self.assertEqual(detail["status"],"completed")
        self.assertIsNotNone(detail["response"])
        self.assertEqual(detail["events"][-1]["stage"],"completed")


if __name__=="__main__":
    unittest.main()
