# RB-001 Payment charge failures
Symptoms: checkout `PlaceOrder` errors rise; payment service `charge` spans have status ERROR; frontend shows "failed to charge card". Error rate on `payment` > 1%.
Likely causes: (1) the `paymentFailure` fault flag is set to a non-off percentage (the error rate roughly equals the variant, e.g. 50%); (2) a bad payment release; (3) card validation errors from bad input (these are 4xx-like and do not need action).
Checks: get_service_health(payment) and get_service_health(checkout); get_recent_changes; search_traces(payment) and read the error message.
Remediation: if `paymentFailure` is active, disable it with disable_feature_flag(paymentFailure). Restarting payment does NOT help when the flag is the cause. Verify the error rate drops within 2-3 minutes.
Escalate (sev2) if errors continue with no active flag.
