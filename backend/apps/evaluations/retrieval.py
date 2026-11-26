import hashlib
import json
import math
import re
from pathlib import Path

from apps.documents.chunking import TextSegment, fixed_chunks, normalize, structure_aware_chunks


TOKEN_PATTERN = re.compile(r"[a-z0-9]+", re.IGNORECASE)
DIMENSIONS = 1536
TOP_K = 5
MAX_DISTANCE = 0.45


def hashed_tokens(text: str) -> list[float]:
    vector = [0.0] * DIMENSIONS
    tokens = TOKEN_PATTERN.findall(text.casefold())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % DIMENSIONS
        vector[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def load_dataset(path: Path) -> tuple[dict, dict[str, str]]:
    dataset = json.loads(path.read_text(encoding="utf-8"))
    sources = {source["id"]: (path.parent.parent / source["path"]).read_text(encoding="utf-8") for source in dataset["sources"]}
    if len(dataset["cases"]) < 30:
        raise ValueError("The DocQA dataset must contain at least 30 cases.")
    for case in dataset["cases"]:
        for relevant in case["relevant_passages"]:
            source_text = sources.get(relevant["source_id"])
            if source_text is None or relevant["text"].casefold() not in source_text.casefold():
                raise ValueError(f"Expected passage is not present in source for {case['id']}.")
    return dataset, sources


def _segments(markdown: str) -> list[TextSegment]:
    segments: list[TextSegment] = []
    lines: list[str] = []
    section = ""
    for line in markdown.splitlines():
        if line.startswith("#"):
            if lines:
                segments.append(TextSegment("\n".join(lines), section=section))
                lines = []
            section = line.lstrip("# ").strip()
        lines.append(line)
    if lines:
        segments.append(TextSegment("\n".join(lines), section=section))
    return segments


def evaluate_dataset(dataset_path: Path) -> dict:
    dataset, sources = load_dataset(dataset_path)
    strategy_chunks = {}
    configurations = {
        "fixed-v1": {"chunk_size": 500, "overlap": 160},
        "structure-aware-v1": {"chunk_size": 500, "overlap": 0},
    }
    for strategy, config in configurations.items():
        all_chunks = []
        for source in dataset["sources"]:
            segments = _segments(sources[source["id"]])
            chunked = (
                fixed_chunks([TextSegment(sources[source["id"]])], config["chunk_size"], config["overlap"])
                if strategy == "fixed-v1"
                else structure_aware_chunks(segments, config["chunk_size"])
            )
            all_chunks.extend({"id": f"{source['id']}:{strategy}:{index}", "source_id": source["id"], "text": chunk.text}
                              for index, chunk in enumerate(chunked))
        strategy_chunks[strategy] = all_chunks

    results = {}
    for strategy, chunks in strategy_chunks.items():
        embedded_chunks = [(chunk, hashed_tokens(chunk["text"])) for chunk in chunks]
        answerable_cases = []
        unanswerable_cases = []
        per_case = []
        for case in dataset["cases"]:
            relevant_ids = {
                chunk["id"]
                for passage in case["relevant_passages"]
                for chunk in chunks
                if chunk["source_id"] == passage["source_id"] and passage["text"].casefold() in chunk["text"].casefold()
            }
            if case["answerable"] and not relevant_ids:
                per_case.append({"case_id": case["id"], "category": case["category"], "error": "expected_passage_not_chunked"})
                continue
            query = hashed_tokens(case["question"])
            ranked = sorted(
                ((chunk, cosine(query, vector)) for chunk, vector in embedded_chunks),
                key=lambda pair: (-pair[1], pair[0]["id"]),
            )
            top = ranked[:TOP_K]
            top_ids = [chunk["id"] for chunk, _ in top]
            if case["answerable"]:
                found_ranks = [rank for rank, chunk_id in enumerate(top_ids, start=1) if chunk_id in relevant_ids]
                found = len(set(top_ids) & relevant_ids)
                recall = found / len(relevant_ids)
                reciprocal_rank = 1.0 / found_ranks[0] if found_ranks else 0.0
                answerable_cases.append({"recall": recall, "rr": reciprocal_rank})
                per_case.append({"case_id": case["id"], "category": case["category"], "relevant_chunk_ids": sorted(relevant_ids),
                                 "retrieved_chunk_ids": top_ids, "reciprocal_rank": reciprocal_rank, "recall_at_5": recall,
                                 "failure": "missed_some_evidence" if found < len(relevant_ids) else None})
            else:
                best_similarity = top[0][1] if top else 0.0
                false_positive = (1.0 - best_similarity) <= MAX_DISTANCE
                unanswerable_cases.append(false_positive)
                per_case.append({"case_id": case["id"], "category": case["category"], "relevant_chunk_ids": [],
                                 "retrieved_chunk_ids": top_ids, "best_similarity": round(best_similarity, 6),
                                 "would_pass_evidence_threshold": false_positive,
                                 "failure": "unanswerable_above_threshold" if false_positive else None})
        results[strategy] = {
            "configuration": configurations[strategy],
            "chunk_count": len(chunks),
            "answerable_case_count": len(answerable_cases),
            "unanswerable_case_count": len(unanswerable_cases),
            "recall_at_5": round(sum(row["recall"] for row in answerable_cases) / max(len(answerable_cases), 1), 4),
            "mrr_at_5": round(sum(row["rr"] for row in answerable_cases) / max(len(answerable_cases), 1), 4),
            "unanswerable_false_positive_rate_at_threshold": round(sum(unanswerable_cases) / max(len(unanswerable_cases), 1), 4),
            "per_case": per_case,
        }
    return {
        "dataset_id": dataset["dataset_id"],
        "dataset_label_status": dataset["label_status"],
        "case_count": len(dataset["cases"]),
        "source_count": len(sources),
        "evaluation_method": "offline deterministic signed token-hash embeddings and cosine ranking; no provider calls; not a production embedding model",
        "retrieval_configuration": {"top_k": TOP_K, "cosine_distance_threshold": MAX_DISTANCE},
        "strategies": results,
        "generation_evaluation": {
            "status": "not_run",
            "reason": "This deterministic runner measures retrieval only. Live generation scoring requires provider credentials and human-reviewed rubric labels.",
            "metrics": None,
        },
        "failure_analysis": {
            strategy: [case for case in report["per_case"] if case.get("failure")]
            for strategy, report in results.items()
        },
    }
