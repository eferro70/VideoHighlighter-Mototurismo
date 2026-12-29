# Automatic editorial moments — architecture and delivery plan

## Purpose

The library should create useful moment suggestions from completed video analysis. Manual moment creation remains available as an explicit override/correction tool, not the normal way to populate the library.

This document defines the boundary between technical analysis, editorial interpretation, and human curation. It is a design contract; it does not claim that every category is already detectable.

## Current building blocks

The current codebase already provides:

- Immutable analysis snapshots with a source fingerprint and a versioned JSON payload.
- A cache adapter that normalises legacy analysis output into the snapshot envelope.
- Run-scoped coverage evidence and a TemporalScope that records which portions of source time were actually analysed.
- Existing analysis outputs and UI summaries for scenes, transcripts, observations, candidates, actions, objects, waveform, and scene intervals.
- A separate editorial `library_moments` record with source video, category, title/description, interval, origin, and active/archived status.

The snapshot is the technical record. Editorial moments must be derived from it without rewriting the snapshot, its evidence, or the original media.

## Three layers

1. **Evidence** — immutable, machine-produced observations tied to a snapshot and source timebase. Examples: scene boundaries, object detections, action windows, transcript spans, motion/stop signals, and coverage.
2. **Suggestion** — a reproducible editorial interpretation of one or more evidence items. It has a proposed category, interval, title, explanation, confidence/strength, and links to the evidence that justified it.
3. **Confirmed moment** — an editorial library item accepted or corrected by the user. A suggestion is never silently treated as confirmed.

A user edit must not mutate evidence or the analysis snapshot. It creates or updates the editorial record and retains provenance that it was manually corrected.

## Generation flow

1. A video analysis snapshot is completed and activated.
2. A candidate generator reads only the active snapshot payload plus its coverage/TemporalScope.
3. Category-specific rules/adapters turn supported evidence into candidate intervals.
4. Candidates are normalised, merged when appropriate, and ranked; nearby evidence can support one candidate, but unrelated gaps must not be bridged.
5. Candidates are persisted idempotently against the source fingerprint, snapshot ID, and generator/rule version.
6. The Library presents suggestions separately from confirmed moments.
7. The user can preview, confirm, edit, dismiss/archive, or promote a suggestion. Re-running analysis must not erase user decisions.

## Time and coverage invariants

- All candidate intervals use source presentation seconds, matching the existing TemporalScope clock origin.
- Every interval must be within the source duration and intersect actual analysed coverage.
- Do not infer absence from an unanalysed interval.
- Do not bridge a gap in coverage when consolidating evidence.
- Keep evidence-level timestamps and the final consolidated candidate interval for auditability.
- When coverage is unknown, candidates must disclose that limitation and must not claim complete-video analysis.

## Category support must be evidence-driven

The first implementation should distinguish categories by what the current analysis can actually support:

- **Estradas/paisagens/cidades/pontos turísticos:** scene/CLIP or other scene-description evidence, if present in the snapshot.
- **Curvas/pilotagem:** action or motion evidence; do not infer a curve solely from camera shake.
- **Encontros/abastecimentos:** object/action/scene combinations, only where corresponding signals exist.
- **Nascer/pôr do sol:** visual scene evidence; metadata/time alone is not enough to assert what appears in the image.
- **Veículo parado/ocorrência na estrada:** temporal combination of stop/motion change and scene/object evidence.
- **Fogo/fumaça:** require a detector or explicit semantic evidence that actually recognises fire/smoke. Generic object detection, motion peaks, or a scene boundary are not proof of fire or smoke.

If a category lacks a reliable signal, mark it unsupported/not available rather than fabricating a suggestion. New detectors or models can be added as separate future work.

## Candidate lifecycle and data model

Keep technical evidence immutable and keep suggestion lifecycle separate from confirmed moments.

A suggestion should carry at least:

- stable ID;
- video ID, source fingerprint, and snapshot ID;
- generator/rule version;
- category and optional title/description;
- start/end source seconds;
- confidence or evidence strength with a documented meaning;
- evidence references (type, source key, source interval, compact payload);
- status such as pending, confirmed, dismissed, or superseded;
- created/updated timestamps.

Uniqueness/idempotency should be based on the same source fingerprint + snapshot + generator version + deterministic candidate key. Re-analysis creates a new suggestion set; it does not overwrite confirmed moments. If the source fingerprint changes, old suggestions become stale/superseded and must not be presented as current.

The existing manual `library_moments` table remains the confirmed/editorial asset. A confirmed suggestion can create a moment with origin `analysis`; a manual moment remains origin `manual`. Preserve the source suggestion ID/provenance when confirmed (either on the moment or in a relation table).

## Initial implementation sequence

### A. Read-only candidate extraction
- Add typed evidence adapters for the existing snapshot payload.
- Add pure interval builders and category rules.
- Return candidate objects without database writes.
- Test exact intervals, gaps, overlaps, deterministic IDs, unsupported categories, and incomplete coverage.

### B. Suggestion persistence
- Add a migration for suggestion records and evidence links.
- Make generation idempotent and snapshot-scoped.
- Keep confirmation/dismissal separate from the source snapshot.
- Add repository and service tests, including re-analysis and source-change cases.

### C. Library review UI
- Add a dedicated “Sugestões da análise” section.
- Preview a suggestion with the existing video player.
- Confirm, edit-and-confirm, or dismiss.
- Clearly label automated suggestions and show why each was proposed.
- Keep existing confirmed moments and manual creation intact.

### D. Category expansion
- Add category adapters only when the corresponding detector/evidence exists and has test coverage.
- Evaluate precision on representative footage before enabling a category by default.

## Non-goals for the first delivery

- No new model downloads or dependency installation.
- No reprocessing of the user's video collection.
- No modifications/deletions of original videos.
- No claim that the current installed runtime can detect fire/smoke until a suitable model/evidence path is verified.
- No automatic final video editing; that remains a later editorial-production stage.

## Acceptance criteria

- Running generation twice for the same snapshot and rule version produces no duplicate suggestions.
- Suggestions are traceable to immutable evidence and actual coverage.
- Gaps in analysed coverage are never filled by guessed intervals.
- Unsupported categories do not produce fabricated candidates.
- Confirmed/manual moments survive regeneration unchanged.
- A changed source fingerprint prevents stale suggestions from being shown as current.
- The UI makes pending suggestions visibly different from confirmed moments.
