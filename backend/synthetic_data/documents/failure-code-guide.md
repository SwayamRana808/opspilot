# Synthetic failure code guide

## Code N12

N12 means the fictional ledger check found that the available synthetic balance is below the requested amount. Review the account snapshot and related entries. Do not retry until the discrepancy is understood.

## Code R31

R31 means the synthetic request resembles a previously recorded reference. Compare the idempotency key and event history before any permitted retry. Reusing the same idempotency key prevents the example workflow from recording a duplicate request.

## Code T07

T07 means the synthetic status check timed out before it received a response. Verify the recorded request state first. If the state remains unknown, follow the escalation procedure instead of repeating the operation blindly.
