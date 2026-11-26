# Synthetic payout lifecycle

## Status definitions

Pending means the fictional payout request was accepted and is waiting in the settlement queue. Processing means a settlement worker is validating the payout against the workspace ledger. Paid means the synthetic settlement record is complete; it does not mean a real transfer occurred. Failed means an automated validation stopped and requires an analyst to review the recorded failure code.

## Reference lookup

Fictional payout PO-7314 is Pending while its settlement batch is being prepared. Payout PO-7315 is Processing because the ledger comparison is still running. These sample references are invented and have no connection to a payment processor.

## Status handling

Analysts should use the current status and event timestamp shown in the synthetic operations console. A Pending payout should not be described as Paid. A Failed payout should be reviewed using its failure code and the workspace escalation procedure.
