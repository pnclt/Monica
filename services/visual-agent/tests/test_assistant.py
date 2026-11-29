from __future__ import annotations

import hashlib
import json
import shutil
import threading
import unittest
import uuid
from datetime import datetime,timedelta
from pathlib import Path

from monica_visual.assistant.notifications import notifications
from monica_visual.assistant.state import SHANGHAI,State,next_due


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.parent=(Path(__file__).resolve().parents[1]/"build"/"assistant-tests").resolve()
        self.root=self.parent/uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            target=self.root.resolve()
            if target.parent!=self.parent or len(target.name)!=32:
                raise RuntimeError("Invalid generated test cleanup path")
            shutil.rmtree(target)
        self.addCleanup(cleanup)

    def raw(self,text="小明: @Monica 明天报名",title="我的助理"):
        return {"package":"com.tencent.mm","event":"notification_posted","content_included":True,
                "title":title,"text":text,"notification_key":"key-1","notification_when_ms":100,
                "posted_at_ms":100,"received_at_ms":200}

    def test_group_own_mentions_and_private_messages(self):
        raw=self.raw()
        event=notifications(raw,["我的助理"],["Monica"])[0]
        self.assertEqual(event["sender"],"小明")
        self.assertTrue(event["mentioned"])
        self.assertEqual(event["id"],notifications({**raw,"received_at_ms":300},["我的助理"],["Monica"])[0]["id"])
        self.assertFalse(notifications(self.raw("小明: @别人 好的"),["我的助理"],["Monica"])[0]["mentioned"])
        private=notifications(self.raw("现在几点？","测试联系人"),[],["Monica"])[0]
        self.assertFalse(private["is_group"])
        self.assertEqual(private["text"],"现在几点？")
        self.assertTrue(notifications(self.raw("[有人@我]小明: 报名","新群"),[],["Monica"])[0]["mentioned"])

    def test_summary_hidden_content_and_other_packages_are_ignored(self):
        for changes in ({"is_group_summary":True},{"content_included":False},{"package":"com.android.shell"},{"title":"微信"}):
            with self.subTest(changes=changes):
                self.assertEqual(notifications({**self.raw(),**changes},["我的助理"],["Monica"]),[])

    def test_weekly_monday_thursday_saturday_sunday_and_timezone(self):
        days=[0,3,5,6]
        saturday=datetime(2026,11,28,8,59,tzinfo=SHANGHAI)
        due=next_due(days,"09:00",saturday)
        self.assertEqual(due,saturday.replace(hour=9,minute=0))
        self.assertEqual(next_due(days,"09:00",due).weekday(),6)
        self.assertEqual(next_due(days,"09:00",due+timedelta(days=1)).weekday(),0)
        self.assertEqual(next_due(days,"09:00",due+timedelta(days=2)).weekday(),3)

    def test_durable_jobs_idempotency_and_no_duplicate_occurrence(self):
        state=State(self.root)
        now=datetime(2026,11,28,8,59,tzinfo=SHANGHAI)
        job=state.schedule("group",[0,3,5,6],"09:00","报名","姓名","source",now)
        self.assertEqual(job["id"],state.schedule("group",[5],"09:00","报名","姓名","source",now)["id"])
        due=state.due(now.replace(hour=9,minute=0))
        self.assertIsNotNone(due)
        self.assertIsNone(state.due(now.replace(hour=9,minute=0)))
        restored=State(self.root,recover=True)
        with restored.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"uncertain")
        self.assertFalse(restored.cancel("other-group",job["id"]))
        self.assertTrue(restored.cancel("group",job["id"]))

    def test_missed_jobs_do_not_burst_send_old_occurrences(self):
        state=State(self.root)
        before=datetime(2026,11,28,8,59,tzinfo=SHANGHAI)
        state.schedule("group",[5],"09:00","报名","姓名","source",before)
        self.assertIsNone(state.due(before.replace(hour=12)))
        with state.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"missed")

    def test_one_time_job_survives_restart_and_never_repeats(self):
        before=datetime(2026,11,28,20,34,34,tzinfo=SHANGHAI)
        due=before+timedelta(minutes=5)
        state=State(self.root)
        job=state.schedule_once("group",due,"羽毛球报名","姓名 + 人数","once-source",before)
        self.assertEqual(job["kind"],"once")
        self.assertEqual(state.schedule_once("group",due,"羽毛球报名","姓名 + 人数","once-source",before)["id"],job["id"])
        self.assertIsNone(state.due(due-timedelta(seconds=1)))
        restored=State(self.root,recover=True)
        claimed=restored.due(due)
        self.assertEqual(claimed["id"],job["id"])
        self.assertEqual(restored.jobs("group"),[])
        self.assertIsNone(restored.due(due+timedelta(days=7)))
        restored=State(self.root,recover=True)
        self.assertIsNone(restored.due(due+timedelta(days=7)))
        with restored.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"uncertain")

    def test_one_time_rejects_missing_timezone_past_and_marks_late_missed(self):
        now=datetime(2026,11,28,20,34,tzinfo=SHANGHAI)
        state=State(self.root)
        for at in (now.replace(tzinfo=None),now,now-timedelta(minutes=1)):
            with self.assertRaises(ValueError):state.schedule_once("group",at,"报名","姓名","invalid",now)
        state.schedule_once("group",now+timedelta(minutes=5),"报名","姓名","late",now)
        self.assertIsNone(state.due(now+timedelta(hours=2)))
        self.assertEqual(state.jobs("group"),[])
        with state.connect() as db:self.assertEqual(db.execute("SELECT status FROM occurrences").fetchone()[0],"missed")

    def test_one_time_model_action_retains_exact_target_and_absolute_time(self):
        from monica_visual.assistant.runtime import Assistant
        app=Assistant({"state_dir":str(self.root)},object(),object())
        at=(datetime.now(SHANGHAI)+timedelta(minutes=5)).replace(microsecond=0).isoformat()
        action={"action":"schedule_chain_once","at":at,"title":"羽毛球报名","example":"姓名 + 人数"}
        result=app.execute(action,"group",True,"new-command")
        self.assertEqual(result["execute_at"],at)
        self.assertEqual(result["kind"],"once")
        self.assertEqual(len(app.state.jobs("group")),1)
        with self.assertRaises(ValueError):app.execute(action,"private",False,"private-command")

    def test_existing_weekly_database_migrates_without_changing_schedule(self):
        import sqlite3
        path=self.root/"assistant.sqlite"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,conversation TEXT,days TEXT,clock TEXT,title TEXT,example TEXT,enabled INTEGER,next_ms INTEGER,source TEXT UNIQUE)")
            db.execute("INSERT INTO jobs VALUES ('old','group','[0,3,5,6]','09:00','报名','姓名',1,1795827600000,'original')")
        db.close()
        state=State(self.root)
        self.assertEqual(state.jobs("group")[0]["kind"],"weekly")
        self.assertEqual(state.jobs("group")[0]["next_ms"],1795827600000)
        # Reopening must also be safe once the new column exists.
        self.assertEqual(State(self.root).jobs("group")[0]["source"],"original")

    def test_event_updates_are_deduplicated_and_interrupted_send_not_replayed(self):
        state=State(self.root)
        event=notifications(self.raw(),["我的助理"],["Monica"])[0]
        self.assertTrue(state.ingest(event))
        self.assertFalse(state.ingest(event))
        self.assertEqual(state.claim(),event)
        state=State(self.root,recover=True)
        self.assertIsNone(state.claim())
        with state.connect() as db:
            self.assertEqual(db.execute("SELECT status FROM incoming").fetchone()[0],"uncertain")

    def test_model_calendar_tool_result_then_reply_to_origin(self):
        from monica_visual.assistant.runtime import Assistant
        calls=[]
        class Device:
            lock=threading.RLock()
            def ensure_chat(inner,*args): return {},False
            def control(inner,method,argument):
                calls.append((method,argument));return {"calendar":[]}
            def send_text(inner,target,text): calls.append(("sent",target,text));return {"sent":True}
            def shell(inner,*args): pass
        class Planner:
            def next(inner,history,context):
                if any("tool_result" in row["content"] for row in history):
                    self.assertIn("phone_calendar_events",history[-1]["content"])
                    return {"action":"reply","text":"手机日历在指定日期没有可见事件。"}
                return {"action":"calendar","begin":"2026-11-28","end":"2026-11-29"}
        app=Assistant({"state_dir":str(self.root)},Device(),Planner())
        event=notifications(self.raw("查今天日历","测试联系人"),[],["Monica"])[0]
        app.state.ingest(event);app.state.claim()
        self.assertTrue(app.handle(event)["sent"])
        self.assertEqual(calls[-1][1],"测试联系人")
        self.assertEqual(calls[0][0],"calendar")

    def test_nonmentioned_group_never_reaches_model_or_send(self):
        from monica_visual.assistant.runtime import Assistant
        class Device:
            lock=threading.RLock()
            def ensure_chat(inner,*args):return {},True
            def shell(inner,*args):pass
        class Planner:
            def next(inner,*args):raise AssertionError("Non-mentioned group message reached model")
        app=Assistant({"state_dir":str(self.root)},Device(),Planner())
        event=notifications(self.raw("小明: 普通群聊"),["我的助理"],["Monica"])[0]
        app.state.ingest(event);app.state.claim()
        self.assertIn("ignored",app.handle(event))
        self.assertEqual(app.state.history("我的助理"),[])

    def test_scheduled_tick_creates_native_chain_once_and_cancel_is_scoped(self):
        from monica_visual.assistant.runtime import Assistant
        calls=[]
        class Device:
            def create_chain(inner,*args):calls.append(args);return {"native_chain":True,"sent":True}
            def shell(inner,*args):pass
        app=Assistant({"state_dir":str(self.root)},Device(),object())
        now=datetime(2026,11,28,8,59,tzinfo=SHANGHAI)
        app.state.schedule("group",[5],"09:00","报名","姓名","source",now)
        self.assertTrue(app.tick(now.replace(hour=9,minute=0))["native_chain"])
        self.assertIsNone(app.tick(now.replace(hour=9,minute=0)))
        self.assertEqual(calls,[("group","报名","姓名")])

    def test_cv_follows_toolbar_shift_resolution_and_rejects_missing_anchor(self):
        import cv2
        import numpy as np
        from monica_visual.assistant.vision import PageMatcher
        image=np.zeros((1200,540,3),np.uint8)
        positions={"back":(30,90),"more":(500,90),"voice":(30,1125),"emoji":(450,1125),"add":(505,1125)}
        anchors=[]
        for n,(role,(x,y)) in enumerate(positions.items()):
            patch=np.zeros((20,20,3),np.uint8)
            cv2.putText(patch,str(n+1),(1,17),cv2.FONT_HERSHEY_SIMPLEX,.6,(255,255,255),2,cv2.LINE_AA)
            image[y:y+20,x:x+20]=patch
            anchors.append({"id":role,"crop":[x-2,y-2,x+22,y+22]})
        cv2.imwrite(str(self.root/"source.png"),image)
        config=self.root/"profiles.json"
        config.write_text(json.dumps({"profiles":[{"page":"wechat.chat","source":"source.png","anchors":anchors}]}),encoding="utf8")
        matcher=PageMatcher(self.root,config)
        moved=image.copy()
        moved[1100:]=0
        for role in ("voice","emoji","add"):
            x,y=positions[role];moved[700:720,x:x+20]=image[y:y+20,x:x+20]
        self.assertEqual(matcher.classify(moved)["page"],"wechat.chat")
        resized=cv2.resize(moved,(810,1800))
        scaled=matcher.classify(resized)
        self.assertEqual(scaled["page"],"wechat.chat",json.dumps(scaled))
        moved[700:720,450:470]=0
        self.assertEqual(matcher.classify(moved)["page"],"unknown")

    def test_foreground_delta_requires_overlap_but_handles_first_new_message(self):
        from monica_visual.assistant.foreground import new_tail
        self.assertEqual(new_tail(None,["old"]),[])
        self.assertEqual(new_tail([],["new"]),["new"])
        self.assertEqual(new_tail(["a","b"],["b","c"]),["c"])
        self.assertEqual(new_tail(["a","b"],["older","history"]),[])
        self.assertEqual(new_tail(["repeat"],["repeat","repeat"]),["repeat"])

    def test_foreground_extracts_incoming_dark_bubbles_and_ignores_own_green(self):
        import numpy as np
        import cv2
        from monica_visual.assistant.foreground import incoming_bubbles,foreground_events
        image=np.full((1200,540,3),17,np.uint8)
        cv2.rectangle(image,(80,300),(350,370),(43,43,43),-1)
        cv2.rectangle(image,(150,500),(470,570),(100,170,50),-1)
        frame={"image":image,"match":{"anchors":{"add":{"bounds":[490,1100,520,1130]}}},
               "ocr":{"lines":[{"text":"小明","confidence":.99,"bounds":[85,265,150,290]},
                                 {"text":"@Monica 现在几点","confidence":.99,"bounds":[100,320,320,350]},
                                 {"text":"这是我发的","confidence":.99,"bounds":[180,520,420,550]}]}}
        rows=incoming_bubbles(frame,True)
        self.assertEqual(rows,[{"sender":"小明","text":"@Monica 现在几点"}])
        fingerprints,events=foreground_events(frame,True,"group",[],["Monica"],1000)
        self.assertEqual(len(events),1)
        self.assertTrue(events[0]["mentioned"])
        self.assertEqual(foreground_events(frame,True,"group",fingerprints,["Monica"],2000)[1],[])

    def test_notification_and_foreground_same_message_deduplicate_across_sources(self):
        state=State(self.root)
        event=notifications(self.raw(),["我的助理"],["Monica"])[0]
        self.assertTrue(state.ingest(event))
        self.assertFalse(state.ingest({**event,"id":"new-source-id","source":"foreground","received_at_ms":event["received_at_ms"]+2000}))
        self.assertTrue(state.ingest({**event,"id":"legitimate-second-notification","received_at_ms":event["received_at_ms"]+2000}))

    def test_send_verification_uses_outgoing_bubble_and_tolerates_one_ocr_insertion(self):
        import cv2
        import numpy as np
        from monica_visual.assistant.device import sent_message_visible
        image=np.full((1200,540,3),17,np.uint8)
        cv2.rectangle(image,(100,300),(470,380),(100,170,50),-1)
        frame={"image":image,"height":1200,"width":540,"ocr":{"lines":[
            {"text":"联调测试：今天（11月28日）白的手机日历中未查到可见日程。","bounds":[120,315,450,365]}]}}
        self.assertTrue(sent_message_visible(frame,"联调测试：今天（11月28日）的手机日历中未查到可见日程。"))
        self.assertFalse(sent_message_visible(frame,"这是完全不同的一条文字回复，不应验证成功。"))
        image[300:381,100:471]=(43,43,43)
        self.assertFalse(sent_message_visible(frame,"联调测试：今天（11月28日）的手机日历中未查到可见日程。"))

    def test_chain_description_verification_ignores_ocr_bracket_shapes(self):
        from monica_visual.assistant.device import content_key
        self.assertEqual(content_key("【Monica 联调】定时接龙测试（无需报名）"),content_key("(Monica联调】定时接龙测试（无需报名）"))

    def test_header_title_uses_anchor_row_not_clipped_chat_body(self):
        from monica_visual.assistant.device import WeChatDevice
        device=object.__new__(WeChatDevice)
        frame={"width":1080,"height":2400,"match":{"candidates":[{"page":"wechat.chat","anchors":{
            "back":{"score":1,"bounds":[43,168,76,218]},"more":{"score":1,"bounds":[974,178,1035,210]}}}]},
            "ocr":{"lines":[{"text":"我的助理(3)","bounds":[411,171,657,227]},
                              {"text":"上条气泡露出的片段","bounds":[200,250,800,280]}]}}
        self.assertEqual(device.title(frame),("我的助理",True))

    def test_failed_reply_recovery_preserves_new_arrival_before_home(self):
        import numpy as np
        import cv2
        from monica_visual.assistant.runtime import Assistant
        image=np.full((1200,540,3),17,np.uint8)
        cv2.rectangle(image,(80,300),(350,370),(43,43,43),-1)
        frame={"image":image,"match":{"page":"wechat.chat","anchors":{"add":{"bounds":[490,1100,520,1130]}}},
               "ocr":{"lines":[{"text":"小明","confidence":.99,"bounds":[85,265,150,290]},
                                 {"text":"@Monica 新消息","confidence":.99,"bounds":[100,320,320,350]}]}}
        class Device:
            last_frame=frame
            def recover_after_error(inner):return {"draft_cleared":True,"returned_home":True}
            def title(inner,value):return "group",True
        app=Assistant({"state_dir":str(self.root),"aliases":["Monica"]},Device(),object())
        app.state.meta("foreground:group",[])
        app.recover_task({"id":"previous-failed-turn","conversation":"group"})
        incoming=app.state.claim()
        self.assertEqual(incoming["conversation"],"group")
        self.assertEqual(incoming["text"],"@Monica 新消息")


if __name__=="__main__":
    unittest.main()
