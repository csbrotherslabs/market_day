# MD7 — Intelligent Logistics, Navigation & Real-Time Delivery Tracking

Status: founder-approved roadmap scope, 2026-12-22. Design candidates require qualification; implementation begins at MD7 after prerequisite milestones. This extends rather than replaces delivery assignment, evidence, failed-delivery and recovery obligations.

## Customer experience
- Driver: scoped pickup and drop-off worklist, market/stall and consolidation point, customer digital address, pinned destination and landmark, navigation handoff or qualified turn-by-turn integration, ordered multi-stop itinerary, rerouting, delivery evidence and exception recovery.
- Buyer: order-specific live map while delivery is active, current delivery status, freshness and location accuracy, route/ETA when supported, approach/delivery notifications, authorized contact/support and delivery confirmation. Never display other customers' exact stops, addresses or identities, or driver off-duty location.
- Operations: Logistics Command Center with scoped active fleet, pickups, orders awaiting dispatch/in transit, delays/exceptions, route efficiency, driver utilization, geographic demand and delivery-cost measures from authorized data. No invented ETA, cost, location or completed delivery.

## Seven delivery batches
| Batch | Deliverable |
|---|---|
| MD7.A | Geographic infrastructure: location entities, coordinates and accuracy, GhanaPost GPS address capture/qualified validation, map pins, landmark and manual fallback, market pickup locations, service-area rules |
| MD7.B | Driver navigation: assigned itinerary, pickup/custody checks, navigation handoff, delivery confirmation/proof, offline and failed-delivery recovery |
| MD7.C | Real-time GPS: active assignment tracking sessions, consent, timestamped observations, bounded ingestion, authorization, reconnect and stale indicator |
| MD7.D | Buyer live tracking: scoped map and last known position, route/ETA confidence, approaching and delivered updates, accessible text alternative, privacy-safe fallback |
| MD7.E | Multi-stop optimization: capacity, pickup-before-dropoff, delivery windows, service areas, exceptions, dispatch approval and manual override; compare with baseline |
| MD7.F | Logistics Command Center: fleet/assignment status, delay/exception queues, geographic demand, utilization, delivery efficiency and cost reporting |
| MD7.G | Integrated acceptance: real device/browser connectivity, authorization, GPS integrity, stale/no GPS, route and ETA quality, evidence, race/replay, capacity, storage/retention, accessibility and disaster recovery |

## Candidate architecture (not a provider commitment)
- Django domain services with PostgreSQL; evaluate PostGIS for spatial queries and coordinate storage.
- Evaluate MapLibre GL JS and a properly licensed OpenStreetMap-derived tile/attribution provider; map data, tile hosting, geocoding and routing are separate capabilities and cost/availability decisions.
- Evaluate OSRM or Valhalla routing and Google OR-Tools for constrained multi-stop optimization. Benchmark route coverage, travel-time accuracy and data freshness in intended Ghana service areas.
- PWA browser geolocation with explicit driver permission, foreground location reporting and navigation handoff initially. Evaluate Django Channels/WebSocket or comparable authenticated realtime transport, Redis for short-lived state, Celery for asynchronous route/notification jobs. Qualify reconnect, throttling and backpressure; no mandatory continuous background GPS on unsupported devices.
- Validate GhanaPost GPS integration availability, terms and accuracy before using an external API. Manual digital address, confirmed pin and landmark entry remain usable without provider availability. Never treat a geocode as verified serviceability merely because it resolves.
- Integrate with existing C.18 order tracking, MD5 procurement and MD6 QA/package/custody. GPS observations and route estimates are not authoritative proof of custody/delivery or automatic signals for charging/refund/settlement. Use explicit authorized commands and evidence.
- Persist only necessary current and historical location data; define approved access, retention/deletion and consent before production. Encrypt transport, authenticate session lifecycle, scope every stream/subscription to assignment/order, revoke on reassignment/completion/revocation, prevent IDOR/replay, rate-limit and redact logs. Precise location unavailable to unrelated staff, sellers and other buyers. Never expose private provider credentials.
- For unreliable connection, display freshness and last known location/time; distinguish observed location from estimates. Provide retry/reconnect or manual navigation fallback, not false live movement. Do not silently queue private mutations into PWA cache. Qualify battery/network cost and responsive accessible UI.

## Acceptance gates
- Demonstrate real journey from assigned pickup to delivery with evidence and correct status transitions; failed/returned orders preserve custody and financial integrity.
- Verify buyer can see only their own active delivery, driver only assigned route, operations only authorized geography/role. Screen other customer stops and off-duty location.
- Test route recall/feasibility, ETA error and freshness against representative Ghana routes including poor address data and weak connectivity. Define pilot-approved targets and denominators before claiming accuracy or on-time performance.
- Benchmark GPS ingestion and concurrent map subscriptions under expected pilot load; test reconnect, duplicates, out-of-order observations, invalid coordinates, revoked/expired access, provider outages and retention cleanup.
- Verify optimized itinerary respects hard capacity, pickup/dropoff, service-area and delivery-window constraints; compare distance/time against a reasonable baseline, with dispatcher override and exception handling.
- Verify accessible map alternative, mobile and desktop light/dark, keyboard and device coverage, no excessive mobile data or battery consumption.
- Confirm provider licensing/attribution, Ghana legal/privacy review, operational coverage and budget approval; no automatic commercial fee or payout policy changes.
- Record evidence before pilot acceptance. No paid services or device/background tracking commitment without founder approval.

## Dependencies and boundaries
MD1–MD6 remain in sequence; C.18 status-based order tracking is the initial foundation, not GPS tracking. MD8 settlement and MD9 operations/notifications integrate with MD7 without duplicating their domain ownership. MD17 native capabilities may be considered if background tracking cannot be reliably provided by the PWA; no change to MD17 scope here. Commercial, retention, compliance and provider decisions deferred to approved discovery/qualification. No code or deployments authorized by this documentation update.
