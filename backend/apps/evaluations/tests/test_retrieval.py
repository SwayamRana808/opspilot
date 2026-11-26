from pathlib import Path

from django.test import SimpleTestCase

from apps.documents.chunking import TextSegment, fixed_chunks, structure_aware_chunks
from apps.evaluations.retrieval import evaluate_dataset, load_dataset


DATASET = Path(__file__).resolve().parents[3] / "synthetic_data" / "evals" / "docqa_v1.json"


class ChunkingTests(SimpleTestCase):
    def test_fixed_chunker_applies_overlap_and_keeps_metadata(self):
        chunks = fixed_chunks([TextSegment("A" * 850, page_number=4, section="Example")], size=500, overlap=100)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0].page_number, 4)
        self.assertEqual(chunks[1].section, "Example")
        self.assertEqual(chunks[0].text[-100:], chunks[1].text[:100])

    def test_structure_chunker_keeps_section_boundaries_and_bounds_long_paragraphs(self):
        chunks = structure_aware_chunks([
            TextSegment("## First\n\n" + "a" * 700, section="First"),
            TextSegment("## Second\n\nSecond section.", section="Second"),
        ], size=400)
        self.assertTrue(all(len(chunk.text) <= 400 for chunk in chunks))
        self.assertTrue(any(chunk.section == "First" for chunk in chunks))
        self.assertTrue(any(chunk.section == "Second" for chunk in chunks))


class SyntheticRetrievalEvaluationTests(SimpleTestCase):
    def test_golden_set_has_30_cases_and_expected_passages_match_sources(self):
        dataset, _ = load_dataset(DATASET)
        self.assertEqual(len(dataset["cases"]), 30)
        self.assertIn("pending", dataset["label_status"])
        self.assertTrue(any(case["category"] == "unanswerable" for case in dataset["cases"]))
        self.assertTrue(any(case["category"] == "adversarial-document" for case in dataset["cases"]))

    def test_retrieval_comparison_is_deterministic_and_generation_is_separate(self):
        first = evaluate_dataset(DATASET)
        second = evaluate_dataset(DATASET)
        self.assertEqual(first, second)
        self.assertEqual(set(first["strategies"]), {"fixed-v1", "structure-aware-v1"})
        for report in first["strategies"].values():
            self.assertGreaterEqual(report["answerable_case_count"], 20)
            self.assertEqual(report["unanswerable_case_count"], 5)
            self.assertFalse(any(case.get("error") == "expected_passage_not_chunked" for case in report["per_case"]))
        self.assertEqual(first["generation_evaluation"]["status"], "not_run")
