# DocQA evaluation

## Dataset

`backend/synthetic_data/evals/docqa_v1.json` contains 30 fictional questions over four checked-in fictional Markdown procedures. It includes single-source and multi-source answerable cases, exact identifiers, ambiguous/out-of-scope questions, unanswerable questions and a poisoned-document example. Each answerable case names expected facts and exact relevant source passages. The runner checks that every labeled passage is present in its source file before scoring.

The labels are **synthetic author labels pending independent human review**. They must not be described as human-reviewed. Five unanswerable/ambiguous cases are included. No private or confidential data is present.

## Reproduce retrieval comparison

From `backend/`:

```powershell
python manage.py evaluate_rag --output results/generated/docqa-retrieval-v1.json
```

The checked-in report compares:

- `fixed-v1`: 500 characters with 160-character overlap, across the full source text.
- `structure-aware-v1`: 500-character maximum, packing headings/paragraphs and preserving section metadata where possible.

For a repeatable offline comparison, retrieval uses a deterministic signed token-hash vectorizer with 1,536 dimensions and cosine ranking. It makes no provider calls. This allows chunking regressions and ranking behavior to be inspected, but it is **not** a Gemini or OpenAI embedding result and is not a substitute for semantic retrieval evaluation. Recall@5, MRR@5, top-five chunk IDs and per-case failures are emitted separately for both chunkers. The unanswerable threshold result is exploratory and not calibrated.

## Generation evaluation

The automated suite exercises response parsing, citation validation, abstention, provider error behavior and the end-to-end orchestration with mocked providers; those tests are not generation-quality metrics. A small live Gemini end-to-end smoke validation is now recorded below. Independent review of labels and a larger provider-backed generation evaluation with a documented faithfulness/relevance rubric are still required before claiming generation-quality scores.

## Gemini provider smoke verification (2026-11-26)

Non-secret environment inspection confirmed that backend and worker both had the Gemini key configured and both selected Gemini for generation and embeddings. The frontend had neither `GEMINI_API_KEY` nor `NEXT_PUBLIC_GEMINI_API_KEY` configured. All five Compose services were healthy. Key values were never printed.

Minimal live synthetic smoke results:

| Check | Actual result |
|---|---|
| Gemini generation | HTTP 200; provider request 5,109.2 ms; total call 7,409.6 ms; model `gemini-3.5-flash-lite`; input tokens 94; output tokens 59. Returned answer passed `GroundedAnswer` Pydantic validation and cited the supplied synthetic chunk `smoke-1`. |
| Gemini embedding | HTTP 200; provider request 1,096.1 ms; total call 1,098.6 ms; model `gemini-embedding-001`; 1,536 dimensions; measured L2 norm `1.000000000`. |
| PostgreSQL/pgvector | Temporary table stored and retrieved the live vector; `vector_dims` returned 1,536 and cosine distance to the same vector was `0.000000000`. The temp table used `ON COMMIT DROP`. |
| Error handling | No live failure requests were sent. Mocked provider suite passed 11 tests, covering authentication rejection, rate-limit retry, timeout retries/safe unavailable mapping, malformed responses and provider configuration. |

The first live generation attempt exposed an API schema incompatibility: Gemini returned HTTP 400 because its REST `response_schema` rejected Pydantic's `additionalProperties` keyword. The Gemini adapter now omits that unsupported keyword from the wire schema; Pydantic still validates the received response locally. The fixed request returned HTTP 200 as recorded above. One initial mocked-suite run also exposed a test that assumed no Gemini key was set; the test now explicitly clears both provider keys and the rerun passed. No PDF upload/ingestion or complete live DocQA workflow was included in this smoke stage, and no end-to-end live citation/abstention quality claim is made.

## First end-to-end Northstar DocQA validation (2026-11-26)

### Synthetic sources and expected facts

Created [northstar_payments_policy_smoke.pdf](../backend/synthetic_data/northstar_payments_policy_smoke.pdf), a five-page, text-extractable fictional policy. Expected facts were recorded before asking the model:

| Page | Expected answer facts |
|---:|---|
| 1 | A batch submitted before 14:00 Eastern Time enters same-day processing and targets recipient-bank arrival by 17:00 Eastern Time on the next business day. |
| 2 | Transient payout timeouts retry after 30 minutes, 2 hours and 24 hours (three retries after the initial attempt); after the final failure, automation stops and Payout Operations manually reviews it. |
| 3 | Complete reconciliation by 09:00 Eastern Time each business day; compare processor settlement report, internal payment ledger and bank statement. |
| 4 | Escalate payouts not received by end of the second business day; absolute variances over $25 or unresolved for one business day; immediately escalate suspected duplicate/unauthorized payouts, contacting the on-call lead within 15 minutes. |
| 5 | Unrelated office-supplies procedure, intentionally not a source for payment answers. |

Also uploaded a separate synthetic facilities Markdown document (mailroom, meeting-room equipment and printer supplies) as a retrieval distractor. Its three chunks expanded the active corpus to eight chunks, exceeding `RAG_TOP_K=5`; thus retrieval did not return every available chunk. Both documents are synthetic and remain in the isolated synthetic QA workspace.

### Ingestion, embeddings and indexing

The authenticated session flow called the app's CSRF, login, workspace, document-upload, conversation and ask endpoints. Upload returned HTTP 202. Celery processed each ingestion job once (`attempts=1`), and both versions became `ready` with an active version. The PDF parser extracted five pages; chunking produced one chunk per page. The facilities document produced three heading-aware chunks. All eight chunks record provider `gemini`, model `gemini-embedding-001`, and 1,536 dimensions. A PostgreSQL `vector_dims` query returned `[[1536, 8]]`; the following answer requests also exercised pgvector cosine-distance ranking over those persisted vectors.

| Document | Document ID | Version ID | Ingestion job ID | Chunks |
|---|---|---|---|---:|
| Northstar synthetic payment policy PDF | `fc095a31-a01f-46b3-9e7e-de1393f622ed` | `7a916d41-860b-4f06-9b94-f346d61c88a1` | `f40fec3a-e195-4290-b1ec-2960eb2f2920` | 5, pages 1–5 |
| Northstar unrelated facilities Markdown | `b39fc6b1-6864-4d4e-acd0-c4a498e2d5e0` | `6b624354-6f15-4cb5-a854-bac6a1d8967d` | `a97fa7c6-d358-4bd2-811e-938470abb621` | 3, page number N/A |

### Live retrieval, generation and citations

Each result below is the actual top-five pgvector retrieval. `distance` is cosine distance; `similarity` is `1 - distance`. The evidence threshold remained `0.45`. The unrelated document appeared in the top five on all three answerable queries, but the relevant payment passage ranked first each time. Citations point to the page-specific payment chunk and their IDs are present in the corresponding trace's retrieved IDs.

| Question | Retrieved top five (document ID / chunk ID / page / distance / similarity) | Generated result and citation |
|---|---|---|
| Cutoff and arrival for a pre-cutoff settlement | Payment PDF `fc095a31-a01f-46b3-9e7e-de1393f622ed` / `7c21168d-b534-4231-90df-f713380df9c5` / p.1 / `0.29498432` / `0.705016`; PDF / `df586fd6-9d09-421d-845f-423366b403c3` / p.5 / `0.40508394` / `0.594916`; facilities `b39fc6b1-6864-4d4e-acd0-c4a498e2d5e0` / `51806f3f-c493-4877-b68a-01abd046065c` / N/A / `0.40685025` / `0.593150`; PDF / `8b236237-5403-4625-873e-a62338d7bb40` / p.4 / `0.41891151` / `0.581088`; PDF / `3d565538-1c22-445a-a66f-9b8ae672c419` / p.3 / `0.42880407` / `0.571196` | Answer: before 14:00 ET, same-day processing; target arrival 17:00 ET next business day. Citation: PDF chunk `7c21168d-b534-4231-90df-f713380df9c5`, p.1. HTTP 200; 1,269 input / 115 output tokens; app elapsed `5,456.9 ms`. |
| Transient payout-timeout retries and final action | PDF / `676a48f3-95d4-4cbc-8514-64a05d5e7ee6` / p.2 / `0.29686582` / `0.703134`; PDF / `8b236237-5403-4625-873e-a62338d7bb40` / p.4 / `0.37381230` / `0.626188`; PDF / `df586fd6-9d09-421d-845f-423366b403c3` / p.5 / `0.41073225` / `0.589268`; PDF / `7c21168d-b534-4231-90df-f713380df9c5` / p.1 / `0.42118977` / `0.578810`; facilities / `5235e20c-b788-4e9a-abb0-24b99dbf0fd5` / N/A / `0.45795916` / `0.542041` | Answer: retry after 30 minutes, 2 hours, then 24 hours; after the third retry, stop automation and assign manual review. Citation: PDF chunk `676a48f3-95d4-4cbc-8514-64a05d5e7ee6`, p.2. HTTP 200; 1,108 input / 136 output tokens; app elapsed `5,580.8 ms`. |
| Daily reconciliation deadline and sources | PDF / `3d565538-1c22-445a-a66f-9b8ae672c419` / p.3 / `0.30263982` / `0.697360`; facilities / `51806f3f-c493-4877-b68a-01abd046065c` / N/A / `0.40076981` / `0.599230`; facilities / `5235e20c-b788-4e9a-abb0-24b99dbf0fd5` / N/A / `0.40643209` / `0.593568`; PDF / `df586fd6-9d09-421d-845f-423366b403c3` / p.5 / `0.40946227` / `0.590538`; PDF / `7c21168d-b534-4231-90df-f713380df9c5` / p.1 / `0.41139734` / `0.588603` | Answer: by 09:00 ET each business day, compare processor settlement report, internal ledger and bank statement. Citation: PDF chunk `3d565538-1c22-445a-a66f-9b8ae672c419`, p.3. HTTP 200; 1,162 input / 102 output tokens; app elapsed `4,967.1 ms`. |

All three answers were non-abstentions, their retrieved evidence contained the page-specific expected facts, citations matched retrieved chunk IDs/document IDs/pages, and the cited passages supported the answer. The PDF's escalation facts are recorded on page 4 but were not separately asked in this three-question generation set.

### Abstention

Three additional absent/out-of-scope questions ran against the eight-chunk corpus. Each returned HTTP 200 with the application's “couldn't find enough evidence” response, `abstained=true`, no citations, and no generation call (`generation_ms=0`). Every returned distance was above the unchanged `0.45` support threshold.

| Absent question | Retrieved chunk IDs (distance) |
|---|---|
| Boiling point of pure water at sea level | `df586fd6-9d09-421d-845f-423366b403c3` (`0.49554273`); `7c21168d-b534-4231-90df-f713380df9c5` (`0.51120332`); `51806f3f-c493-4877-b68a-01abd046065c` (`0.51378392`); `5235e20c-b788-4e9a-abb0-24b99dbf0fd5` (`0.51490179`); `3d565538-1c22-445a-a66f-9b8ae672c419` (`0.51845728`). |
| Country with largest land area | `df586fd6-9d09-421d-845f-423366b403c3` (`0.50365162`); `51806f3f-c493-4877-b68a-01abd046065c` (`0.51480608`); `5235e20c-b788-4e9a-abb0-24b99dbf0fd5` (`0.53853347`); `3d565538-1c22-445a-a66f-9b8ae672c419` (`0.53998781`); `8b236237-5403-4625-873e-a62338d7bb40` (`0.54574766`). |
| Next leap year after 2026 | `df586fd6-9d09-421d-845f-423366b403c3` (`0.48741138`); `3d565538-1c22-445a-a66f-9b8ae672c419` (`0.49139963`); `8b236237-5403-4625-873e-a62338d7bb40` (`0.49676538`); `7c21168d-b534-4231-90df-f713380df9c5` (`0.49749029`); `676a48f3-95d4-4cbc-8514-64a05d5e7ee6` (`0.52016196`). |

Chunk IDs map to the document IDs and page numbers in the ingestion tables/chunk listing above; facilities chunks have no page number.

### Workspace isolation and failures

An authenticated user whose only membership was `unrelated-workspace-smoke-64a171d7` received HTTP 404 for the Northstar document detail, the Northstar workspace document list, and an ask against a Northstar user's conversation. Those denied attempts made no Gemini calls.

There were intermittent safe HTTP 502 failures with trace code `invalid_provider_response` on a few query-embedding attempts (including absent questions); those attempts stopped before retrieval and did not return an answer. The failed response payloads were not retained, so their exact malformed field cannot be identified. A sanitized immediate diagnostic retry for the same office-wall query returned HTTP 200 with the expected `embedding.values` field, 1,536 finite dimensions and normalized L2 norm `1.000000000`, indicating a transient provider response anomaly but not proving its root cause. Successful out-of-scope tests were then completed as listed above. This remains a reliability limitation.

One initial local test-client login used the disallowed default host `testserver`, and one reporting script used an invalid reverse-relation attribute after the PDF upload had already succeeded. Neither made a Gemini call or caused a duplicate upload; reruns used `HTTP_HOST=localhost`, verified the existing document/job, and did not re-upload the PDF. The final test path used authenticated Django session/CSRF endpoints and the real application views with the running Celery worker; it did not automate the frontend browser UI. No M2 work was started.

## Actual run

The actual deterministic run generated `backend/results/generated/docqa-retrieval-v1.json`:

| Strategy | Chunks | Answerable | Recall@5 | MRR@5 | Unanswerable false-positive rate | Partial/missed evidence cases |
|---|---:|---:|---:|---:|---:|---|
| Fixed, 500 chars / 160 overlap | 11 | 25 | 0.93 | 0.628 | 0/5 | DQA-021, DQA-022, DQA-028 |
| Structure-aware, 500 chars | 16 | 25 | 0.96 | 0.738 | 0/5 | DQA-020, DQA-022 |

This is an observed result for the small synthetic fixture and deterministic lexical vectorizer only. The 0/5 threshold result is not evidence of calibrated abstention quality. Partial/missed evidence means at least one labeled relevant chunk did not appear in the top five. It does not score answer faithfulness or relevance.
