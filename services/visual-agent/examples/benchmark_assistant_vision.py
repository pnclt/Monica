"""Local screenshot replay; never controls the phone or uploads screenshots."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import statistics
import time
from pathlib import Path

from monica_visual.assistant.vision import PageMatcher,read_image


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before",type=Path,help="Optional archived pre-optimization Python module")
    parser.add_argument("--out",type=Path,default=Path("artifacts/assistant/vision-comparison.json"))
    parser.add_argument("--runs",type=int,default=30)
    args=parser.parse_args()
    data=Path("artifacts/pixel6-vision")
    profiles=Path("apps/vision-benchmark/profiles/wechat-dark-1080x2400.json")
    cases=[("home",data/"home_test.png","wechat.home"),
           ("chat",data/"chat_test_v2.png","wechat.chat"),
           ("launcher",data/"home_test2.png","unknown"),
           ("other_app",data/"contacts_negative.png","unknown"),
           ("fresh_home",data/"verification/home_fresh2.png","wechat.home"),
           ("other_chat",data/"verification/chat_other_fresh.png","wechat.chat"),
           ("contacts",data/"verification/contacts_fresh.png","unknown"),
           ("expanded_panel",Path("artifacts/assistant/live/plus.png"),"wechat.chat"),
           ("chain_editor",Path("artifacts/assistant/live/chain-empty.png"),"unknown")]
    matchers={"optimized":PageMatcher(data,profiles)}
    if args.before:
        spec=importlib.util.spec_from_file_location("previous_vision",args.before)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        matchers["before"]=module.PageMatcher(data,profiles)
    report={"platform":"Windows host CPU, OpenCV 2 threads; not Android timing","runs":args.runs,"cases":[]}
    for name,path,expected in cases:
        image=read_image(path)
        result={"name":name,"input_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"expected":expected}
        for label,matcher in matchers.items():
            for _ in range(3):matcher.classify(image)
            samples,values=[],[]
            for _ in range(args.runs):
                started=time.perf_counter()
                samples.append(matcher.classify(image))
                values.append((time.perf_counter()-started)*1000)
            values.sort()
            assert all(sample["page"]==expected for sample in samples),(name,label,samples[-1])
            result[label]={"page":samples[-1]["page"],"p50_ms":statistics.median(values),"p95_ms":values[min(len(values)-1,int(len(values)*.95))],"raw_ms":values}
        report["cases"].append(result)
    report["passed"]=True
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({"passed":True,"report":str(args.out),"cases":[{"name":case["name"],**{label:round(case[label]["p50_ms"],2) for label in matchers}} for case in report["cases"]]}),flush=True)


if __name__=="__main__":
    main()
