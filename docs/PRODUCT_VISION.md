# Product vision (proposed)

Turn compatible computers into private AI infrastructure that understands its hardware and helps users choose, validate and operate suitable models and inference runtimes.

## Signature experience hypothesis
Discover hardware → explain feasible model/runtime configurations → benchmark authorized installed models → select a configuration based on measured evidence and user priorities → expose a private stable endpoint. Adaptation is a later hypothesis, not a current capability.

## Architecture direction
Preserve the Rust recommender, Python integrations, FastAPI gateway and headless operation. Evaluate a versioned runtime adapter layer, resource estimator, benchmark store and optional native macOS companion. Do not build a new inference engine. Apple Silicon and Linux are first-class targets; other accelerators require validation.

## Release hypotheses
- Foundation: establish baseline and fix verified recommender and lifecycle issues.
- Hardware intelligence: available memory, explicit uncertainty, runtime-specific recommendations.
- Inference Autopilot: reproducible measurements and evidence-based configuration selection.
- Adaptive AI and private multi-node networking: exploratory, only after core value and security are proven.

## Acceptance
A novice understands the core value quickly; the selected signature workflow works end to end on validated hardware; recommendations distinguish estimates from measurements; installation and tests are reproducible; LAN access is opt-in and authenticated; no unsupported performance or originality claims.

Inference Autopilot and Hardware DNA are initial candidates, not predetermined winners. Follow MASTER_PROMPT.md for discovery and validation. No implementation or market uniqueness is claimed by this document.
