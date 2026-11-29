"""Make a synthetic screenshot and HAND-WRITTEN response; no model is invoked."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw
from monica_visual.contracts import Frame, LearningRequest, proposal_schema


def create_fixture(root: Path, page: str = "wechat.chat", keyboard: str = "hidden"):
    root.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (400, 800), (20, 20, 20))
    draw = ImageDraw.Draw(image)
    y = 430 if keyboard == "visible" else 710
    boxes = {"back": (20, 55, 44, 85), "more": (350, 55, 382, 85),
             "input": (15, y, 45, y + 30), "emoji": (310, y, 340, y + 30), "add": (355, y, 385, y + 30)}
    if page == "wechat.home":
        boxes = {"search": (305, 55, 335, 85), "add": (355, 55, 385, 85), "selected": (20, 710, 50, 740)}
    for name, box in boxes.items():
        x1, y1, x2, y2 = box
        draw.ellipse((x1 + 3, y1 + 3, x2 - 3, y2 - 3), outline=(240, 240, 240), width=2)
        if name == "add":
            draw.line((x1 + 7, y1 + 15, x2 - 7, y1 + 15), fill="white", width=2)
            draw.line((x1 + 15, y1 + 7, x1 + 15, y2 - 7), fill="white", width=2)
        elif name == "selected":
            draw.rectangle((x1 + 8, y1 + 8, x2 - 8, y2 - 8), fill=(7, 200, 100))
        else:
            draw.line((x1 + 6, y1 + 9, x2 - 5, y2 - 8), fill="white", width=2)
    draw.rectangle((88, 200, 280, 320), fill=(50, 50, 50))
    draw.text((100, 220), "SYNTHETIC CONTENT", fill="white")
    if keyboard == "visible":
        draw.rectangle((0, 490, 399, 799), fill=(70, 70, 70))
    path = root / "synthetic.png"
    image.save(path)
    frame = Frame.read(path, "synthetic-" + page.replace(".", "-") + "-" + keyboard)
    request = LearningRequest.create(frame, "com.tencent.mm", "synthetic")
    roles = {"input": "input_mode", "selected": "selected_tab"}
    anchors = []
    for name, box in boxes.items():
        scope = "composer" if name in {"input", "emoji"} or (name == "add" and page == "wechat.chat") else "header"
        if name == "selected":
            scope = "bottom_navigation"
        anchors.append({"id": name, "role": roles.get(name, name), "appearance": "synthetic icon",
                        "crop_xyxy_norm": [box[0] / 400, box[1] / 800, box[2] / 400, box[3] / 800],
                        "required": True, "search": {"scope": scope}})
    if page == "wechat.chat":
        relations = [{"op": "left_of", "anchors": ["back", "more"]}, {"op": "above", "anchors": ["back", "input"]},
                     {"op": "same_row", "anchors": ["input", "emoji", "add"]}, {"op": "left_of", "anchors": ["input", "emoji"]},
                     {"op": "left_of", "anchors": ["emoji", "add"]}]
        regions = [{"id": "title", "purpose": "conversation_title", "bounds": {
            "left": {"ref": "back", "edge": "right"}, "right": {"ref": "more", "edge": "left"},
            "top": {"ref": "back", "edge": "top"}, "bottom": {"ref": "back", "edge": "bottom"}}},
            {"id": "messages", "purpose": "visible_messages", "bounds": {
                "left": {"ref": "viewport", "edge": "left"}, "right": {"ref": "viewport", "edge": "right"},
                "top": {"ref": "back", "edge": "bottom"}, "bottom": {"ref": "input", "edge": "top"}}}]
    else:
        relations = [{"op": "left_of", "anchors": ["search", "add"]}, {"op": "above", "anchors": ["search", "selected"]}]
        regions = [{"id": "list", "purpose": "conversation_list", "bounds": {
            "left": {"ref": "viewport", "edge": "left"}, "right": {"ref": "viewport", "edge": "right"},
            "top": {"ref": "search", "edge": "bottom"}, "bottom": {"ref": "selected", "edge": "top"}}}]
    proposal = {"schema_version": 1, "request_id": request.request_id, "frame": frame.identity(), "outcome": "candidate",
                "page_kind": page, "variant": {"theme": "dark", "keyboard": keyboard,
                    "input_mode": "none" if page == "wechat.home" else ("text" if keyboard == "visible" else "voice")},
                "anchors": anchors, "relations": relations, "regions": regions,
                "dynamic_regions": [{"box_xyxy_norm": [.22, .25, .7, .4], "reason": "message_text" if page == "wechat.chat" else "other_dynamic"}]}
    for name, value in (("request.json", request.to_dict()), ("response.synthetic.json", proposal), ("response.schema.json", proposal_schema())):
        (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    (root / "request.prompt.txt").write_text(request.prompt(), encoding="utf8")
    return frame, request, proposal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--page", choices=("wechat.home", "wechat.chat"), default="wechat.chat")
    parser.add_argument("--keyboard", choices=("hidden", "visible"), default="hidden")
    args = parser.parse_args()
    frame, request, proposal = create_fixture(args.out, args.page, args.keyboard)
    print(json.dumps({"directory": str(args.out), "origin": "synthetic", "model_call": False, "frame": frame.identity()}, indent=2))


if __name__ == "__main__":
    main()
