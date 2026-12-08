# FAQ

## Q. What should I expect from this integration?

A. The integration exposes three sensors:

- **Accumulated Consumption**: direct meter reading. It is enabled by default, but it depends on the i-DE service-point API and can be slow or temporarily unavailable.
- **Historical Consumption**: statistics-backed sensor for delayed consumption history. It is enabled by default and is stable.
- **Historical Generation**: statistics-backed sensor for delayed solar generation history. It is disabled by default because not every installation has solar generation, but it is stable if you enable it.

Only the listed behavior is supported.

## Q. Why is Accumulated Consumption unavailable or stale?

A. It reads the service point directly. The i-DE API is unreliable and can fail or time out. Temporary gaps are normal, so give it some time before reporting a problem.

## Q. Why is Accumulated Consumption updated only every few hours?

A. The direct-reading path is throttled by the coordinator. After a successful read, it is not refreshed again for about 6 hours. If a read fails, it is retried 5 minutes later, up to 3 attempts in a row. If all of them fail, the integration waits 6 hours before trying again. This keeps the direct-reading API from being polled too aggressively. Historical data follows the same rule, with a 12 hour wait.

Instant power demand is not exposed as a sensor yet. The internal data source is already wired for it, and it may be exposed through a service in a future release.

## Q. Why does Accumulated Consumption sometimes change only in whole kWh steps?

A. Direct readings are integer values. If the meter changes by less than 1 kWh since the previous successful reading, the change may not appear until the next larger increment.

## Q. Historical Consumption or Historical Generation does not show a live state. Is that a bug?

A. No. These are statistics-backed helper entities, not live meter sensors. They take delayed i-DE historical data and turn it into Home Assistant recorder statistics so the data can be used in History and Energy views.

Historical data is delayed, usually by about 24 to 48 hours.

## Q. I have multiple contracts. What is recommended?

A. Multiple contracts are supported, but each extra direct-reading sensor increases the chance of rate-limit problems. If you run into issues, keep only the contracts you actually need enabled and prefer the statistics-based sensors when possible.

## Q. Why is a feature missing?

A. If it is not documented here or in the README, it should be considered unsupported.
