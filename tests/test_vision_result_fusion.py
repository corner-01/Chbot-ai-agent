import os
import unittest
from unittest.mock import patch

from services.vision.result_fusion import fuse_multimodal_results
from services.vision.schemas import (
    OCRBlock,
    OCRExtraction,
    OCRMeasurement,
    VisionInferenceResult,
    VisualConnection,
    VisualExtraction,
)


def _ocr(text: str, measurements=None, discarded_blocks: int = 0) -> OCRExtraction:
    return OCRExtraction(
        engine="paddleocr-cpu",
        detection_model="det",
        recognition_model="rec",
        image_path="ocr.png",
        full_text=text,
        blocks=[OCRBlock(text=text, confidence=0.99, bbox=[])],
        measurements=list(measurements or []),
        discarded_blocks=discarded_blocks,
        model_load_ms=1.0,
        inference_ms=2.0,
    )


def _vision(extraction: VisualExtraction, warnings=()) -> VisionInferenceResult:
    return VisionInferenceResult(
        model="qwen3-vl:2b-instruct",
        prompt_version="visual-extraction-v1",
        image_path="vlm.png",
        extraction=extraction,
        normalization_warnings=tuple(warnings),
        wall_seconds=1.0,
        total_seconds=1.0,
        load_seconds=0.0,
        prompt_tokens=100,
        generated_tokens=50,
        tokens_per_second=50.0,
    )


class VisionResultFusionTests(unittest.TestCase):
    @patch.dict(os.environ, {"VISION_ALLOWED_BRANDS": "DemoPower"})
    def test_exact_ocr_measurements_win_and_external_brand_blocks_retrieval(self):
        amp = OCRMeasurement("180ADC", 180.0, "A", "DC", "180 A DC")
        ocr = _ocr(
            "Example Power Ltd. AC Grid 32A Breaker Inverter1 180ADC",
            [amp],
            discarded_blocks=1,
        )
        visual = VisualExtraction(
            image_type="wiring_diagram",
            manufacturer="Example Power Ltd.",
            product_model=None,
            visible_status=[],
            connections=[
                VisualConnection(source="AC Grid", target="32A Breaker", label="32A"),
                VisualConnection(source="Battery", target="Unknown Port", label=None),
            ],
            observations=["A wiring diagram is visible."],
            possible_faults=[],
            out_of_domain=False,
            confidence=0.9,
            uncertainties=[],
        )

        result = fuse_multimodal_results(ocr, _vision(visual))

        self.assertTrue(result.out_of_domain)
        self.assertFalse(result.retrieval_allowed)
        self.assertEqual(result.retrieval_query, "")
        self.assertEqual(result.measurements, (amp,))
        self.assertTrue(result.connections[0].ocr_terms_present)
        self.assertFalse(result.connections[1].ocr_terms_present)
        self.assertIn("OCR discarded 1", " ".join(result.warnings))

    @patch.dict(os.environ, {"VISION_ALLOWED_BRANDS": "DemoPower,SampleGrid"})
    def test_ocr_domain_brand_and_model_enable_retrieval(self):
        ocr = _ocr("SAMPLEGRID ESS ITEM-HY-T-15K Fault E101 230V")
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer="SampleGrid ESS",
            product_model="ITEM-HY-T-15K",
            visible_status=["Fault E101", "Fault E101"],
            connections=[],
            observations=["The display shows E101."],
            possible_faults=["Fault E101 is displayed."],
            out_of_domain=False,
            confidence=0.95,
            uncertainties=[],
        )

        result = fuse_multimodal_results(
            ocr,
            _vision(visual),
            user_question="What does this fault mean?",
        )

        self.assertEqual(result.manufacturer, "SampleGrid")
        self.assertEqual(result.product_model, "ITEM-HY-T-15K")
        self.assertFalse(result.out_of_domain)
        self.assertTrue(result.retrieval_allowed)
        self.assertEqual(result.visible_status, ("Fault E101",))
        self.assertEqual(result.possible_faults, ("Fault E101 is displayed.",))
        self.assertIn("What does this fault mean?", result.retrieval_query)

    def test_long_question_cannot_truncate_the_verified_evidence(self):
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer="DemoPower",
            product_model="ITEM-A1",
            visible_status=["Fault E.20"],
            connections=[],
            observations=[],
            possible_faults=[],
            out_of_domain=False,
            confidence=0.95,
            uncertainties=[],
        )
        result = fuse_multimodal_results(
            _ocr("DemoPower ITEM-A1 fault E.20"),
            _vision(visual),
            user_question="问题" * 1500,
        )
        self.assertLessEqual(len(result.retrieval_query), 2000)
        self.assertIn("| image_type=lcd_screen", result.retrieval_query)
        self.assertIn("ITEM-A1", result.retrieval_query)
        self.assertIn("E.20", result.retrieval_query)

    def test_conflicting_alarm_codes_cannot_leak_through_visible_status(self):
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer="DemoPower",
            product_model=None,
            visible_status=["Alarm E.21", "Alarm E020", "运行中"],
            connections=[],
            observations=[],
            possible_faults=["Alarm E.21", "Alarm E020 and E.21"],
            out_of_domain=False,
            confidence=0.95,
            uncertainties=[],
        )
        fusion = fuse_multimodal_results(_ocr("DemoPower Alarm E.020"), _vision(visual))
        self.assertNotIn("E.21", fusion.retrieval_query)
        self.assertIn("Alarm E020", fusion.retrieval_query)
        self.assertIn("运行中", fusion.retrieval_query)
        self.assertTrue(fusion.conflicts)

    def test_one_model_cannot_be_validated_as_a_prefix_of_another(self):
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer="DemoPower",
            product_model="ITEM-A1",
            visible_status=["ITEM-A1 故障 E.20"],
            connections=[],
            observations=[],
            possible_faults=["ITEM-A1 Fault E.20"],
            out_of_domain=False,
            confidence=0.99,
            uncertainties=[],
        )
        result = fuse_multimodal_results(_ocr("DemoPower ITEM-A10 Fault E020"), _vision(visual))
        self.assertIsNone(result.product_model)
        self.assertNotIn("ITEM-A1", result.evidence_summary)
        self.assertFalse(result.retrieval_allowed)

    def test_unsupported_model_and_fault_are_removed(self):
        ocr = _ocr("DemoPower inverter 230V")
        visual = VisualExtraction(
            image_type="nameplate",
            manufacturer="DemoPower",
            product_model="ITEM-FAKE-99",
            visible_status=[],
            connections=[],
            observations=[],
            possible_faults=["Fault E999 is displayed."],
            out_of_domain=False,
            confidence=0.8,
            uncertainties=[],
        )

        result = fuse_multimodal_results(ocr, _vision(visual))

        self.assertIsNone(result.product_model)
        self.assertEqual(result.possible_faults, ())
        self.assertEqual(len(result.conflicts), 2)
        self.assertEqual(result.to_dict()["manufacturer"], "DemoPower")

    @patch.dict(os.environ, {"VISION_ALLOWED_BRANDS": ""})
    def test_ocr_identifiers_survive_omissions_but_conflicts_block_diagnosis(self):
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer="DemoPower",
            product_model=None,
            visible_status=["Battery 54 V"],
            connections=[],
            observations=[],
            possible_faults=[],
            out_of_domain=False,
            confidence=0.95,
            uncertainties=[],
        )
        ocr = _ocr("DemoPower ITEM-A1 Fault E.020 Battery 54 V")
        result = fuse_multimodal_results(ocr, _vision(visual))
        self.assertTrue(result.retrieval_allowed)
        self.assertIn("ITEM-A1", result.retrieval_query)
        self.assertIn("E.020", result.retrieval_query)
        for q in ("我的是 ITEM-A12", "E.20 是什么告警？"):
            result = fuse_multimodal_results(ocr, _vision(visual), user_question=q)
            self.assertFalse(result.retrieval_allowed)
        for status in ("Battery 55 V", "Battery 54 A"):
            other = visual.model_copy(update={"visible_status": [status]})
            result = fuse_multimodal_results(ocr, _vision(other))
            self.assertFalse(result.retrieval_allowed)
            self.assertNotIn(status, result.retrieval_query)
        outside = visual.model_copy(update={"out_of_domain": True})
        self.assertFalse(fuse_multimodal_results(ocr, _vision(outside)).retrieval_allowed)

    @patch.dict(os.environ, {"VISION_ALLOWED_BRANDS": "DemoPower"})
    def test_missing_or_similar_brand_is_not_allowlisted(self):
        visual = VisualExtraction(
            image_type="lcd_screen",
            manufacturer=None,
            product_model="ITEM-A1",
            visible_status=[],
            connections=[],
            observations=[],
            possible_faults=[],
            out_of_domain=False,
            confidence=0.9,
            uncertainties=[],
        )
        for ocr_text in ("OtherDemoPower ITEM-A1", "ITEM-A1", "DemoPowerX ITEM-A1"):
            result = fuse_multimodal_results(_ocr(ocr_text), _vision(visual))
            self.assertFalse(result.retrieval_allowed)
        self.assertTrue(
            fuse_multimodal_results(_ocr("DemoPower ITEM-A1"), _vision(visual)).retrieval_allowed
        )


if __name__ == "__main__":
    unittest.main()
