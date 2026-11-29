"""Frame-bound learning requests, strict proposal schema, and semantic checks."""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import uuid
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from PIL import Image, ImageStat

PROMPT_VERSION = "page-learning-v1"
MAX_PNG_BYTES = 32 * 1024 * 1024
MAX_PIXELS = 32_000_000
MAX_PROPOSAL_BYTES = 256 * 1024
ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")


class ProposalError(ValueError):
    pass


def canonical(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError) as error:
        raise ProposalError("Expected finite JSON data") from error


def load_json(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) > MAX_PROPOSAL_BYTES * 4:
        raise ProposalError("JSON file is too large")
    def invalid_constant(value: str):
        raise ProposalError("Non-finite JSON number: " + value)
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ProposalError("Duplicate JSON key")
            result[key] = value
        return result
    try:
        result = json.loads(data.decode("utf8"), parse_constant=invalid_constant, object_pairs_hook=unique_object)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ProposalError("Invalid UTF-8 JSON") from error
    if not isinstance(result, dict):
        raise ProposalError("Expected a JSON object")
    return result


def proposal_schema() -> dict:
    return json.loads(files("monica_visual").joinpath("schemas/page-proposal-v1.json").read_text(encoding="utf8"))


SCHEMA = proposal_schema()
Draft202012Validator.check_schema(SCHEMA)
VALIDATOR = Draft202012Validator(SCHEMA)


@dataclass(frozen=True)
class Frame:
    path: Path
    frame_id: str
    sha256: str
    width: int
    height: int
    png: bytes

    @classmethod
    def read(cls, path: Path, frame_id: str) -> Frame:
        if not ID.fullmatch(frame_id):
            raise ProposalError("Invalid frame_id")
        path = path.resolve()
        data = path.read_bytes()
        if len(data) > MAX_PNG_BYTES:
            raise ProposalError("PNG exceeds frame size limit")
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format != "PNG" or image.width * image.height > MAX_PIXELS or max(image.size) > 16384:
                    raise ProposalError("Expected a bounded PNG screenshot")
                width, height = image.size
                image.verify()
        except (OSError, Image.DecompressionBombError) as error:
            raise ProposalError("Invalid screenshot") from error
        return cls(path, frame_id, hashlib.sha256(data).hexdigest(), width, height, data)

    def identity(self) -> dict:
        return {"frame_id": self.frame_id, "sha256": self.sha256, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class LearningRequest:
    request_id: str
    frame: dict
    image_path: str
    environment: dict
    prompt_version: str = PROMPT_VERSION

    @classmethod
    def create(cls, frame: Frame, package: str, app_version: str = "unknown") -> LearningRequest:
        if not isinstance(package, str) or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", package, flags=re.ASCII):
            raise ProposalError("Invalid Android package")
        if not isinstance(app_version, str) or not 1 <= len(app_version) <= 96:
            raise ProposalError("Invalid app_version")
        environment = {"package": package, "app_version": app_version,
                       "orientation": "portrait" if frame.height >= frame.width else "landscape"}
        return cls(uuid.uuid4().hex, frame.identity(), str(frame.path), environment)

    def to_dict(self) -> dict:
        return {"request_id": self.request_id, "frame": self.frame, "image_path": self.image_path,
                "environment": self.environment, "prompt_version": self.prompt_version}

    @classmethod
    def from_dict(cls, value: dict) -> LearningRequest:
        expected = {"request_id", "frame", "image_path", "environment", "prompt_version"}
        if set(value) != expected or value["prompt_version"] != PROMPT_VERSION:
            raise ProposalError("Unsupported learning request")
        if not isinstance(value["request_id"], str) or not ID.fullmatch(value["request_id"]):
            raise ProposalError("Invalid request_id")
        request = cls(**value)
        # Validate identity fields with the same schema used for responses.
        unknown = {"schema_version": 1, "request_id": request.request_id, "frame": request.frame,
                   "outcome": "unknown", "reason": "request identity validation"}
        if not VALIDATOR.is_valid(unknown):
            raise ProposalError("Invalid request frame identity")
        if not isinstance(request.image_path, str) or not isinstance(request.environment, dict):
            raise ProposalError("Invalid request metadata")
        package, version = request.environment.get("package"), request.environment.get("app_version")
        frame = Frame.read(Path(request.image_path), request.frame["frame_id"])
        rebuilt = cls.create(frame, package, version)
        if request.frame != frame.identity() or request.environment != rebuilt.environment:
            raise ProposalError("Learning request no longer matches its source frame")
        return request

    def prompt(self) -> str:
        base = files("monica_visual").joinpath("prompts/page-learning-v1.txt").read_text(encoding="utf8")
        context = {"request_id": self.request_id, "frame": self.frame, "environment": self.environment}
        return base + "\nREQUEST_CONTEXT\n" + canonical(context) + "\nRESPONSE_SCHEMA\n" + canonical(SCHEMA)


def pixel_box(box: list, width: int, height: int) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise ProposalError("Box edges must be ordered and inside the source image")
    return (math.floor(x1 * width), math.floor(y1 * height), math.ceil(x2 * width), math.ceil(y2 * height))


def validate_proposal(payload: dict, request: LearningRequest, frame: Frame) -> dict:
    encoded = canonical(payload)
    if len(encoded.encode("utf8")) > MAX_PROPOSAL_BYTES:
        raise ProposalError("Proposal is too large")
    payload = json.loads(encoded)
    errors = list(VALIDATOR.iter_errors(payload))
    if errors:
        raise ProposalError("Proposal does not match page-proposal-v1 JSON Schema")
    if request.frame != frame.identity() or payload["frame"] != frame.identity() or payload["request_id"] != request.request_id:
        raise ProposalError("Proposal belongs to a different request or frame")
    if payload["outcome"] == "unknown":
        return payload
    if request.environment.get("package") != "com.tencent.mm":
        raise ProposalError("This protocol revision only supports WeChat page candidates")
    anchors = payload["anchors"]
    ids = [anchor["id"] for anchor in anchors]
    if len(set(ids)) != len(ids) or "viewport" in ids:
        raise ProposalError("Anchor IDs must be unique and cannot be viewport")
    roles = {anchor["role"] for anchor in anchors if anchor["required"]}
    required_roles = ({"back", "more", "input_mode", "emoji", "add"} if payload["page_kind"] == "wechat.chat"
                      else {"search", "add", "selected_tab"})
    if not required_roles.issubset(roles):
        raise ProposalError("Missing required page anchor roles")
    dynamic = [pixel_box(item["box_xyxy_norm"], frame.width, frame.height) for item in payload["dynamic_regions"]]
    dependencies, boxes = {}, {}
    for anchor in anchors:
        box = pixel_box(anchor["crop_xyxy_norm"], frame.width, frame.height)
        area = (box[2] - box[0]) * (box[3] - box[1])
        boxes[anchor["id"]] = box
        if min(box[2] - box[0], box[3] - box[1]) < 8 or area > frame.width * frame.height * .08:
            raise ProposalError("Anchor crop is too small or too large for an icon")
        for other in dynamic:
            overlap = max(0, min(box[2], other[2]) - max(box[0], other[0])) * max(0, min(box[3], other[3]) - max(box[1], other[1]))
            if overlap > area * .1:
                raise ProposalError("Anchor overlaps a declared dynamic region")
        dependency = anchor["search"].get("relative_to")
        if dependency and (dependency not in ids or dependency == anchor["id"]):
            raise ProposalError("Invalid relative anchor reference")
        dependencies[anchor["id"]] = dependency
    for start in ids:
        visited = set()
        node = start
        while node is not None:
            if node in visited:
                raise ProposalError("Cyclic relative anchor references")
            visited.add(node)
            node = dependencies[node]
    for relation in payload["relations"]:
        if any(ref not in ids for ref in relation["anchors"]):
            raise ProposalError("Relation references an unknown anchor")
        if relation["op"] != "same_row" and len(relation["anchors"]) != 2:
            raise ProposalError("Directional relation must have exactly two anchors")
        related = [boxes[ref] for ref in relation["anchors"]]
        if relation["op"] in {"left_of", "above"}:
            axis = 0 if relation["op"] == "left_of" else 1
            if related[0][axis] + related[0][axis + 2] >= related[1][axis] + related[1][axis + 2]:
                raise ProposalError("Relation contradicts source anchor positions")
        else:
            centers = [(box[1] + box[3]) / 2 for box in related]
            tolerance = max(box[3] - box[1] for box in related) * .75
            if max(centers) - min(centers) > tolerance:
                raise ProposalError("same_row contradicts source anchor positions")
    region_ids = [region["id"] for region in payload["regions"]]
    if len(set(region_ids)) != len(region_ids):
        raise ProposalError("Region IDs must be unique")
    for region in payload["regions"]:
        if any(bound["ref"] != "viewport" and bound["ref"] not in ids for bound in region["bounds"].values()):
            raise ProposalError("Region references an unknown anchor")
        source_boxes = {**boxes, "viewport": (0, 0, frame.width, frame.height)}
        edge_index = {"left": 0, "top": 1, "right": 2, "bottom": 3}
        edges = {key: source_boxes[value["ref"]][edge_index[value["edge"]]] for key, value in region["bounds"].items()}
        if edges["left"] >= edges["right"] or edges["top"] >= edges["bottom"]:
            raise ProposalError("Region has empty or reversed source bounds")
    return payload


def crop_anchors(payload: dict, frame: Frame) -> dict[str, bytes]:
    patches = {}
    with Image.open(io.BytesIO(frame.png)) as source:
        source = source.convert("RGB")
        for anchor in payload["anchors"]:
            patch = source.crop(pixel_box(anchor["crop_xyxy_norm"], frame.width, frame.height))
            if ImageStat.Stat(patch.convert("L")).stddev[0] < 4:
                raise ProposalError("Anchor crop has insufficient visual variation")
            out = io.BytesIO()
            patch.save(out, format="PNG")
            patches[anchor["id"]] = out.getvalue()
    return patches
