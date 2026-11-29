from __future__ import annotations

import copy
import io
import json
import shutil
import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from monica_visual.contracts import Frame, LearningRequest, ProposalError, crop_anchors, load_json, validate_proposal
from monica_visual.learner import FileProposalModel, ModelReply, learn
from monica_visual.store import CandidateStore

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from create_synthetic_example import create_fixture


class LearningTests(unittest.TestCase):
    def setUp(self):
        parent = (Path(__file__).resolve().parents[1] / "build" / "tests").resolve()
        self.root = parent / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            target = self.root.resolve()
            if target.parent != parent or len(target.name) != 32:
                raise RuntimeError("Refusing cleanup outside generated test directory")
            shutil.rmtree(target)
        self.addCleanup(cleanup)
        self.frame, self.request, self.proposal = create_fixture(self.root / "input")
        self.store_root = self.root / "store"

    def adapter(self, proposal=None):
        path = self.root / "response.json"
        path.write_text(json.dumps(self.proposal if proposal is None else proposal), encoding="utf8")
        return FileProposalModel(path, origin="synthetic", provider="test-fixture", model="none")

    def validate(self, proposal=None):
        return validate_proposal(self.proposal if proposal is None else proposal, self.request, self.frame)

    def test_import_crops_pixels_and_stays_candidate(self):
        result = learn(self.request, self.adapter(), self.store_root)
        store = CandidateStore(self.store_root)
        item = store.get(result["candidate_id"])
        self.assertEqual(result["template_count"], 5)
        self.assertEqual(item["status"], "candidate")
        self.assertEqual(item["validation"]["independent_pages"], "pending")
        self.assertEqual(item["provenance"]["origin"], "synthetic")
        crop = Image.open(self.store_root / item["templates"]["back"]["path"])
        self.addCleanup(crop.close)
        self.assertEqual(crop.size, (24, 30))
        expected = Image.open(io.BytesIO(self.frame.png)).convert("RGB").crop((20, 55, 44, 85))
        self.assertEqual(crop.tobytes(), expected.tobytes())

    def test_replay_is_idempotent_and_new_request_gets_next_version(self):
        first = learn(self.request, self.adapter(), self.store_root)
        self.assertEqual(learn(self.request, self.adapter(), self.store_root), first)
        next_request = LearningRequest.create(self.frame, "com.tencent.mm", "synthetic")
        proposal = copy.deepcopy(self.proposal)
        proposal["request_id"] = next_request.request_id
        second = learn(next_request, self.adapter(proposal), self.store_root)
        self.assertEqual(second["version"], 2)
        self.assertEqual(len(CandidateStore(self.store_root).list()), 2)

    def test_unknown_result_does_not_create_store(self):
        unknown = {"schema_version": 1, "request_id": self.request.request_id, "frame": self.frame.identity(),
                   "outcome": "unknown", "reason": "unsupported layout"}
        self.assertEqual(learn(self.request, self.adapter(unknown), self.store_root)["outcome"], "unknown")
        self.assertFalse(self.store_root.exists())

    def test_wrong_frame_and_wrong_request_are_rejected(self):
        for field in ("frame", "request_id"):
            proposal = copy.deepcopy(self.proposal)
            if field == "frame":
                proposal[field]["sha256"] = "0" * 64
            else:
                proposal[field] = "other-request"
            with self.subTest(field=field), self.assertRaises(ProposalError):
                self.validate(proposal)

    def test_source_changed_before_provider_is_not_sent(self):
        Image.new("RGB", (400, 800), "white").save(self.frame.path)
        class MustNotRun:
            def propose(inner_self, request, image_png):
                raise AssertionError("Provider must not receive a stale frame")
        with self.assertRaises(ProposalError):
            learn(self.request, MustNotRun(), self.store_root)
        self.assertFalse(self.store_root.exists())

    def test_invalid_boxes_and_nonfinite_numbers(self):
        for box in ([.9, .1, .2, .3], [-.1, 0, .1, .1], [0, 0, .001, .001], [0, 0, 1, 1], [0, 0, float("nan"), .2]):
            proposal = copy.deepcopy(self.proposal)
            proposal["anchors"][0]["crop_xyxy_norm"] = box
            with self.subTest(box=box), self.assertRaises(ProposalError):
                self.validate(proposal)

    def test_missing_chat_role_and_dynamic_overlap(self):
        proposal = copy.deepcopy(self.proposal)
        proposal["anchors"][0]["required"] = False
        with self.assertRaises(ProposalError):
            self.validate(proposal)
        proposal = copy.deepcopy(self.proposal)
        proposal["dynamic_regions"][0]["box_xyxy_norm"] = proposal["anchors"][0]["crop_xyxy_norm"]
        with self.assertRaises(ProposalError):
            self.validate(proposal)

    def test_unknown_and_cyclic_references(self):
        for mode in ("unknown", "cycle", "region"):
            proposal = copy.deepcopy(self.proposal)
            if mode == "unknown":
                proposal["relations"][0]["anchors"][0] = "missing"
            elif mode == "cycle":
                proposal["anchors"][0]["search"]["relative_to"] = "more"
                proposal["anchors"][1]["search"]["relative_to"] = "back"
            else:
                proposal["regions"][0]["bounds"]["left"]["ref"] = "missing"
            with self.subTest(mode=mode), self.assertRaises(ProposalError):
                self.validate(proposal)

    def test_unsupported_code_or_status_and_reversed_relation(self):
        for mode in ("code", "status", "relation"):
            proposal = copy.deepcopy(self.proposal)
            if mode == "code":
                proposal["relations"][0]["op"] = "eval"
            elif mode == "status":
                proposal["status"] = "verified"
            else:
                proposal["relations"][0]["anchors"].reverse()
            with self.subTest(mode=mode), self.assertRaises(ProposalError):
                self.validate(proposal)

    def test_flat_patch_is_rejected_before_candidate_creation(self):
        Image.new("RGB", (400, 800), "black").save(self.frame.path)
        frame = Frame.read(self.frame.path, self.frame.frame_id)
        request = LearningRequest.create(frame, "com.tencent.mm", "synthetic")
        proposal = copy.deepcopy(self.proposal)
        proposal.update(frame=frame.identity(), request_id=request.request_id)
        with self.assertRaises(ProposalError):
            learn(request, self.adapter(proposal), self.store_root)
        self.assertFalse(self.store_root.exists())

    def test_asset_write_failure_does_not_commit_partial_candidate(self):
        store = CandidateStore(self.store_root)
        with patch.object(store, "_put_blob", side_effect=OSError("simulated disk error")):
            with self.assertRaises(OSError):
                store.save(self.proposal, self.request, self.frame, crop_anchors(self.proposal, self.frame), {"origin": "synthetic"})
        self.assertEqual(store.list(), [])

    def test_provider_receives_exact_bytes_and_prompt_contract(self):
        proposal = self.proposal
        testcase = self
        class Provider:
            def propose(inner_self, request, image_png):
                testcase.assertEqual(image_png, testcase.frame.png)
                testcase.assertIn(request.request_id, request.prompt())
                testcase.assertIn("same_row", request.prompt())
                return ModelReply(proposal, "synthetic", "provider-double", "none")
        self.assertEqual(learn(self.request, Provider(), self.store_root)["outcome"], "candidate")

    def test_home_and_keyboard_variants_have_distinct_profile_keys(self):
        ids = []
        for name, page, keyboard in (("a", "wechat.chat", "hidden"), ("b", "wechat.chat", "visible"), ("c", "wechat.home", "hidden")):
            frame, request, proposal = create_fixture(self.root / name, page, keyboard)
            adapter = FileProposalModel(self.root / name / "response.synthetic.json", "synthetic")
            ids.append(learn(request, adapter, self.store_root)["candidate_id"])
        store = CandidateStore(self.store_root)
        self.assertEqual(len({store.get(candidate)["profile_key"] for candidate in ids}), 3)

    def test_concurrent_versions_are_unique(self):
        def save_one(index):
            request = LearningRequest.create(self.frame, "com.tencent.mm", "synthetic")
            proposal = copy.deepcopy(self.proposal)
            proposal["request_id"] = request.request_id
            store = CandidateStore(self.store_root)
            return store.save(proposal, request, self.frame, crop_anchors(proposal, self.frame), {"origin": "synthetic"})["version"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            versions = list(pool.map(save_one, range(3)))
        self.assertEqual(sorted(versions), [1, 2, 3])

    def test_strict_json_and_request_roundtrip(self):
        self.assertEqual(LearningRequest.from_dict(self.request.to_dict()), self.request)
        for value in ('{"value":NaN}', '{"value":1,"value":2}'):
            path = self.root / "invalid.json"
            path.write_text(value, encoding="utf8")
            with self.subTest(value=value), self.assertRaises(ProposalError):
                load_json(path)


if __name__ == "__main__":
    unittest.main()
