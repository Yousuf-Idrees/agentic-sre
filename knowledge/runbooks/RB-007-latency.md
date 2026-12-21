# RB-007 Latency without errors
- `imageSlowLoad`: envoy fault injection delays product images (5s/10s); frontend-proxy / image-provider latency rises, no errors. Fix: disable_feature_flag(imageSlowLoad).
- `intlShippingSlowdown`: non-US shipping quotes delayed 5-10s; shipping p95 high, checkout slower, US orders unaffected. Fix: disable_feature_flag(intlShippingSlowdown).
Compare p95 with the normal baseline (most services are below 300 ms p95 under normal load).
