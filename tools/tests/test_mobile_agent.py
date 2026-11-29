"""Synthetic verifier cases: these do not stand in for real detached phone evidence."""
import copy
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("mobile_agent", Path(__file__).resolve().parents[1] / "mobile_agent.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class EvidenceTests(unittest.TestCase):
    def sample(self):
        transport = {"usb_state_known": True, "usb_connected": False, "wireless_debugging_enabled": 0, "last_usb_connected_elapsed_ms": 5}
        effects = [("tap_effect_verified", {"actual_click_count": 1, "expected_click_count": 1}),
                   ("input_verified", {"input_verified": True, "text": "中文🙂"}),
                   ("input_effect_verified", {"actual": "中文🙂", "expected": "中文🙂"}),
                   ("swipe_effect_verified", {"before_scroll_y": 0, "after_scroll_y": 300, "delta_pixels": 300})]
        return {"runtime": "android_native", "status": "passed", "mode": "detached", "apk_sha256": "reviewed-apk", "started_elapsed_ms": 10,
                "transport_at_start": copy.deepcopy(transport), "transport_at_finish": copy.deepcopy(transport),
                "events": [{"stage": name, "detail": detail, "transport": copy.deepcopy(transport)} for name, detail in effects]}

    def verify(self, value, apk="reviewed-apk", missing_image=False):
        labels = ["baseline", "after_click", "after_chinese_input", "before_swipe", "after_swipe"]
        if missing_image: labels.remove("after_chinese_input")
        return module.evaluate_report(value, [{"label": label} for label in labels], apk)

    def test_only_detached_matching_apk_satisfies_final_gate(self):
        value = self.sample()
        self.assertTrue(self.verify(value)["detached_acceptance_passed"])
        value["mode"] = "connected"
        self.assertTrue(self.verify(value)["four_abilities_passed"])
        self.assertFalse(self.verify(value)["detached_acceptance_passed"])
        value["mode"] = "detached"
        self.assertFalse(self.verify(value, apk="different-build")["detached_acceptance_passed"])

    def test_connection_unknown_wireless_or_reconnection_disqualifies_detachment(self):
        for change in ({"usb_connected": True}, {"usb_state_known": False}, {"wireless_debugging_enabled": 1}, {"last_usb_connected_elapsed_ms": 11}):
            value = self.sample();value["events"][1]["transport"].update(change)
            self.assertFalse(self.verify(value)["physical_usb_detached_verified"])
        value = self.sample();del value["transport_at_finish"]
        self.assertFalse(self.verify(value)["physical_usb_detached_verified"])

    def test_passed_label_cannot_hide_failed_effects_or_missing_images(self):
        for index, change in ((0, {"actual_click_count": 0}), (2, {"actual": "wrong"}), (3, {"delta_pixels": 0})):
            value = self.sample();value["events"][index]["detail"].update(change)
            self.assertFalse(self.verify(value)["four_abilities_passed"])
        self.assertFalse(self.verify(self.sample(), missing_image=True)["four_abilities_passed"])

    def test_model_claim_and_callback_do_not_verify_business_effects(self):
        value = {'mode': 'agent', 'status': 'model_completed_unverified', 'events': [
            {'stage': 'observation', 'detail': {}},
            {'stage': 'model_response', 'detail': {}},
            {'stage': 'action_receipt', 'detail': {'execution_status': 'executed'}},
            {'stage': 'model_action_discarded', 'detail': {}},
            {'stage': 'model_finish_claim', 'detail': {'outcome': 'completed'}}]}
        result = module.summarize_agent_trace(value)
        self.assertEqual(result['executed_actions'], 1)
        self.assertEqual(result['discarded_stale_actions'], 1)
        self.assertFalse(result['business_effect_verified'])
        self.assertFalse(result['model_reasoning_quality_tested'])
        self.assertIsNone(module.summarize_agent_trace({'mode': 'detached'}))

    def test_learning_and_repair_calls_are_not_hidden_in_planner_metrics(self):
        value = {'mode': 'agent', 'events': [
            {'stage': 'page_learning_request', 'detail': {}},
            {'stage': 'page_learning_model_request_started', 'detail': {'image_count': 1}},
            {'stage': 'page_learning_model_request_started', 'detail': {'image_count': 1}},
            {'stage': 'model_request_started', 'detail': {}},
            {'stage': 'model_request_payload', 'detail': {'image_count': 0}}]}
        result = module.summarize_agent_trace(value)
        self.assertEqual(result['model_requests_started'], 1)
        self.assertEqual(result['learning_model_requests_started'], 2)
        self.assertEqual(result['total_model_requests_started'], 3)
        self.assertEqual(result['total_image_model_requests'], 2)
        value['events'] = [e for e in value['events'] if e['stage'] != 'page_learning_model_request_started']
        result = module.summarize_agent_trace(value)
        self.assertFalse(result['learning_request_counts_complete'])
        self.assertIsNone(result['total_model_requests_started'])


if __name__ == "__main__": unittest.main()
