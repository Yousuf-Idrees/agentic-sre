# RB-009 Service down / container not running
Symptoms: a service has no traffic (has_traffic false) while its callers show failing outbound calls to it; get_resource_usage shows container_running false or uptime reset.
Remediation: restart_service(<service>) — needs human approval (irreversible: in-flight requests are dropped). Allowed only for application services, never for valkey-cart, flagd or astronomy-db. If the restart does not bring traffic back within 3 minutes, escalate sev1 for checkout/payment/cart, sev2 otherwise.
