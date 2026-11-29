"""Metric semantics, not substitutes for native phone trials."""
import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('comparison',Path(__file__).resolve().parents[1]/'compare_mobile_vision.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


class ComparisonTests(unittest.TestCase):
    def test_local_perception_does_not_count_as_a_model_request(self):
        run={'id':'test','status':'model_completed_unverified','duration_ms':1000,'events':[
            {'stage':'perception','detail':{'state':{'elapsed_ms':100,'cv_ms':10,'ocr_runs':1,'ocr_cache_hits':2}}},
            {'stage':'model_request_started','detail':{}},
            {'stage':'model_request_payload','detail':{'image_count':0}},
            {'stage':'model_response','detail':{'elapsed_ms':500}},
            {'stage':'action_dispatched','detail':{}},
            {'stage':'model_finish_claim','detail':{'outcome':'completed'}}]}
        row=module.summarize(run)
        self.assertEqual((row['model_calls'],row['image_calls'],row['text_only_calls']),(1,0,1))
        self.assertEqual((row['ocr_runs'],row['ocr_cache_hits']),(1,2))
        self.assertEqual(row['other_ms'],400)
        self.assertFalse(row['automatic_business_success_asserted'])

    def test_failed_trial_remains_visible(self):
        rows=[module.summarize({'id':'failed','status':'failed','perception_mode':'local_tools','duration_ms':100,'events':[]})]
        self.assertEqual(module.aggregate(rows)['local_tools']['statuses'],['failed'])


if __name__=='__main__':unittest.main()
