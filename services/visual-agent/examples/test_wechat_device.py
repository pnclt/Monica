"""Explicit live WeChat execution probe; sends only with --execute."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from monica_visual.assistant.device import WeChatDevice
from monica_visual.assistant.vision import CpuOcr,PageMatcher


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device",required=True)
    parser.add_argument("--conversation",required=True)
    parser.add_argument("--text")
    parser.add_argument("--chain")
    parser.add_argument("--execute",action="store_true")
    args=parser.parse_args()
    device=WeChatDevice(args.device,Path("artifacts/assistant/device-probes"),CpuOcr(Path("apps/vision-benchmark/build/assets")),
                        PageMatcher(Path("artifacts/pixel6-vision"),Path("apps/vision-benchmark/profiles/wechat-dark-1080x2400.json")))
    if (args.text or args.chain) and not args.execute:
        parser.error("Live send requires --execute")
    if args.text:
        result=device.send_text(args.conversation,args.text)
    elif args.chain:
        result=device.create_chain(args.conversation,args.chain,"姓名 + 人数（联调测试）")
    else:
        frame,group=device.ensure_chat(args.conversation)
        result={"title":device.title(frame),"is_group":group,"page":frame["match"]["page"],"frame":str(frame["path"])}
    print(json.dumps(result,ensure_ascii=True),flush=True)


if __name__=="__main__":
    main()
