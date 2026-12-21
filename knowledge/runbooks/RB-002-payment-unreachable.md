# RB-002 Payment unreachable from checkout
Symptoms: checkout errors on `PlaceOrder`, failing outbound calls from checkout to `oteldemo.PaymentService/Charge`, connection refused / unavailable / name resolution errors, while the payment service itself shows little or no traffic.
Likely cause: the `paymentUnreachable` flag makes checkout use a bad address for payment. The payment service is healthy — do not restart it.
Checks: get_service_health(checkout) shows failing_outbound_calls to payment; get_service_health(payment) shows low traffic and no errors; get_recent_changes.
Remediation: disable_feature_flag(paymentUnreachable). If no flag is active and the payment container is not running, restart_service(payment) after approval.
