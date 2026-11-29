"""Explicit injected-event probe of the live daemon/model/device chain; not a real incoming notification."""
from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import datetime,timedelta
from pathlib import Path

from monica_visual.assistant.state import SHANGHAI,State


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario",choices=("time","calendar","schedule","once","chain"),required=True)
    parser.add_argument("--conversation",default="我的助理")
    parser.add_argument("--execute",action="store_true")
    parser.add_argument("--config",type=Path,default=Path("artifacts/assistant/config.json"))
    args=parser.parse_args()
    if not args.execute:
        parser.error("This probe sends real messages and requires --execute")
    config=json.loads(args.config.read_text(encoding="utf8"))
    state=State(Path(config["state_dir"]))
    identity="live-probe-"+uuid.uuid4().hex
    clock=(datetime.now(SHANGHAI)+timedelta(minutes=2)).strftime("%H:%M")
    text={"time":"@Monica 联调测试：现在几点？回复当前北京时间，注明这是联调测试。",
          "calendar":"联调测试：请读取今天的手机日历，告诉我有什么安排，注明这是联调测试。",
          "chain":"@Monica 联调测试：请现在发起主题为【Monica 联调】原生接龙验证（无需报名）的原生报名接龙，格式为姓名+人数。",
          "once":"@Monica 联调测试：请在90秒后仅发起一次主题为【Monica 联调】单次延时接龙测试（无需报名）的原生接龙，格式为姓名+人数，不要设置每周重复。这是测试任务。",
          "schedule":"@Monica 联调测试：请设置每周一、周四、周六、周日 "+clock+" 发起主题为【Monica 联调】定时接龙测试（无需报名）的原生接龙，格式为姓名+人数。这是测试任务。"}[args.scenario]
    event={"id":identity,"conversation":args.conversation,"sender":"联调测试","text":text,
           "is_group":args.conversation in config["groups"],"mentioned":args.conversation in config["groups"],
           "received_at_ms":int(time.time()*1000),"source":"manual_probe"}
    state.ingest(event)
    out=Path("artifacts/assistant/live-probes")/identity
    out.mkdir(parents=True)
    print(json.dumps({"queued":identity,"scenario":args.scenario,"clock":clock,"report":str(out)},ensure_ascii=True),flush=True)
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        with state.connect() as db:
            row=db.execute("SELECT status,error FROM incoming WHERE id=?",(identity,)).fetchone()
        if row["status"] in {"completed","uncertain","ignored"}:
            result={"input":event,"status":row["status"],"error":row["error"],"history":state.history(args.conversation)}
            if args.scenario in {"schedule","once"}:
                jobs=[job for job in state.jobs(args.conversation) if job["source"].startswith(identity+":")]
                result["jobs"]=jobs
            (out/"report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
            print(json.dumps({"status":row["status"],"error":row["error"],"report":str(out/"report.json")},ensure_ascii=True),flush=True)
            if row["status"]!="completed":
                raise RuntimeError("Live daemon probe did not complete; inspect before retrying")
            return
        time.sleep(.5)
    raise TimeoutError("Probe remains pending; inspect its existing ID before submitting again")


if __name__=="__main__":
    main()
