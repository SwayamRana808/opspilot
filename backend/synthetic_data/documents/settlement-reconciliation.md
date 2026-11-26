# Synthetic settlement reconciliation procedure

## Daily comparison

For fictional batch SB-NP-2026-041, compare the transaction count and gross amount in the batch report with the synthetic ledger export. Recalculate expected net as gross amount minus recorded processing fees. Record each comparison result before marking the batch reconciled.

## Mismatch handling

When a row is missing, compare the fictional transaction reference, currency, and settlement date across both exports. Keep the batch in Review while investigating. Do not mark a mismatch reconciled merely to clear a queue. Record the unmatched reference and escalate according to the workspace policy.

## Reconciliation timing

The synthetic daily batch closes at 17:00 UTC. Events received after the cutoff belong to the next synthetic settlement window. Analysts should note the cutoff when comparing a late transaction with a batch total.
