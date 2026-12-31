import assert from "node:assert/strict"
import test from "node:test"

import {
  CREATE_NEW_MOMENT_OPTION,
  buildProposalResolutionPayload,
  buildResolutionOutcomeMessage,
  createLatestRequestTracker,
  findOverlappingMoments,
  getAvailableMomentsForProposal,
  getPreservedEditsWarning,
  getProposalActionState,
} from "./proposalResolution.js"

const baseMoment = {
  id: "d105bb00-041a-53c0-a5a5-8f3a4c350f7b",
  video_id: "8c2663b4-44f0-43b1-9c66-2efe8aca0d56",
  review_status: "pending_review",
  current_version: {
    current_start_seconds: 2.0,
    current_end_seconds: 4.0,
    current_title: "Evento detectado: riding motorcycle",
  },
}

const legacyProposal = {
  snapshot_id: "910443fa-e886-4c37-b2a8-b6e3aaa6708b",
  video_id: "8c2663b4-44f0-43b1-9c66-2efe8aca0d56",
  proposal_key: "key-1",
  compatible_moment_ids: [],
  unavailable_moment_ids: [],
  matching_status: "historical_tolerance_missing",
  proposal: {
    observed_start_seconds: 2.1,
    observed_end_seconds: 4.1,
    title: "Evento detectado: riding motorcycle",
    categories: [{ category: "pilotagem", role: "primary" }],
    evidence: [],
  },
}

const edits = {
  start_seconds: 2.1,
  end_seconds: 4.1,
  title: "Evento detectado: riding motorcycle",
  categories: [{ category: "pilotagem", role: "primary" }],
}

test("historical_tolerance_missing with existing moments requires explicit choice", () => {
  const available = getAvailableMomentsForProposal(legacyProposal, [baseMoment])
  assert.deepEqual(available.map((m) => m.id), [baseMoment.id])

  const state = getProposalActionState(legacyProposal, {
    selection: "",
    availableMoments: available,
  })
  assert.equal(state.requiresExplicitChoice, true)
  assert.equal(state.allowCreateOption, true)
  assert.equal(state.canApprove, false)
  assert.equal(state.canAssociate, false)
  assert.equal(state.approveLabel, "Aprovar")
  assert.equal(state.associateLabel, "Associar (manter estado)")
})

test("selecting an existing moment enables approve-and-update and associate with moment_id", () => {
  const available = getAvailableMomentsForProposal(legacyProposal, [baseMoment])
  const state = getProposalActionState(legacyProposal, {
    selection: baseMoment.id,
    availableMoments: available,
  })
  assert.equal(state.canApprove, true)
  assert.equal(state.canAssociate, true)
  assert.equal(state.approveLabel, "Aprovar e atualizar")

  const approvePayload = buildProposalResolutionPayload("approve", baseMoment.id, edits)
  assert.equal(approvePayload.decision, "approve")
  assert.equal(approvePayload.moment_id, baseMoment.id)

  const associatePayload = buildProposalResolutionPayload("associate", baseMoment.id, edits)
  assert.equal(associatePayload.decision, "associate")
  assert.equal(associatePayload.moment_id, baseMoment.id)
})

test("selecting explicit create option enables approve-and-create without moment_id", () => {
  const available = getAvailableMomentsForProposal(legacyProposal, [baseMoment])
  const state = getProposalActionState(legacyProposal, {
    selection: CREATE_NEW_MOMENT_OPTION,
    availableMoments: available,
  })
  assert.equal(state.createSelected, true)
  assert.equal(state.canApprove, true)
  assert.equal(state.canAssociate, false)
  assert.equal(state.approveLabel, "Aprovar e criar")

  const payload = buildProposalResolutionPayload("approve", CREATE_NEW_MOMENT_OPTION, edits)
  assert.equal(payload.decision, "approve")
  assert.equal("moment_id" in payload, false)

  assert.throws(
    () => buildProposalResolutionPayload("associate", CREATE_NEW_MOMENT_OPTION, edits),
    /Selecione um momento/,
  )
})

test("reject payload stays minimal and legacy proposal without moments can create", () => {
  assert.deepEqual(
    buildProposalResolutionPayload("reject", baseMoment.id, edits),
    { decision: "reject" },
  )

  const noMomentsState = getProposalActionState(legacyProposal, {
    selection: "",
    availableMoments: [],
  })
  assert.equal(noMomentsState.canApprove, true)
  assert.equal(noMomentsState.canAssociate, false)
  assert.equal(noMomentsState.approveLabel, "Aprovar e criar")

  const loadingState = getProposalActionState(legacyProposal, {
    selection: "",
    availableMoments: [],
    momentsLoading: true,
  })
  assert.equal(loadingState.canApprove, false)
})

test("overlap detection highlights near-identical intervals", () => {
  const farMoment = {
    ...baseMoment,
    id: "far",
    current_version: { current_start_seconds: 8.0, current_end_seconds: 10.0 },
  }
  const overlaps = findOverlappingMoments({ start: 2.1, end: 4.1 }, [farMoment, baseMoment])
  assert.equal(overlaps.length, 1)
  assert.equal(overlaps[0].momentId, baseMoment.id)
  assert.ok(overlaps[0].iou > 0.9)
})

test("candidates_known filters unavailable moments and forbids create option", () => {
  const candidateProposal = {
    ...legacyProposal,
    matching_status: "candidates_known",
    compatible_moment_ids: [baseMoment.id, "other"],
    unavailable_moment_ids: ["other"],
  }
  const available = getAvailableMomentsForProposal(candidateProposal, [
    baseMoment,
    { ...baseMoment, id: "other" },
    { ...baseMoment, id: "unrelated" },
  ])
  assert.deepEqual(available.map((m) => m.id), [baseMoment.id])

  const state = getProposalActionState(candidateProposal, {
    selection: CREATE_NEW_MOMENT_OPTION,
    availableMoments: available,
  })
  assert.equal(state.allowCreateOption, false)
  assert.equal(state.canApprove, false)
  assert.equal(state.canAssociate, false)
})

test("preserved edits warning reports fields kept by reconcile protection", () => {
  const protectedMoment = {
    id: baseMoment.id,
    current_version: {
      current_start_seconds: 2.0,
      current_end_seconds: 4.0,
      current_title: "Título humano",
    },
    categories: [{ category: "paisagem", role: "primary" }],
    history: [
      {
        action: "reanalysis",
        after_json: JSON.stringify({
          snapshot_id: legacyProposal.snapshot_id,
          human_edits_preserved: true,
        }),
      },
    ],
  }
  const warning = getPreservedEditsWarning(protectedMoment, edits, legacyProposal.snapshot_id)
  assert.ok(warning)
  assert.match(warning, /início/)
  assert.match(warning, /fim/)
  assert.match(warning, /título/)
  assert.match(warning, /categorias/)

  const appliedMoment = {
    id: baseMoment.id,
    current_version: {
      current_start_seconds: edits.start_seconds,
      current_end_seconds: edits.end_seconds,
      current_title: edits.title,
    },
    categories: edits.categories,
    history: [
      {
        action: "reanalysis",
        after_json: JSON.stringify({
          snapshot_id: legacyProposal.snapshot_id,
          human_edits_preserved: false,
        }),
      },
    ],
  }
  assert.equal(
    getPreservedEditsWarning(appliedMoment, edits, legacyProposal.snapshot_id),
    null,
  )
})

test("latest request tracker discards stale responses after video switches", () => {
  const tracker = createLatestRequestTracker()
  const videoARequest = tracker.begin()
  assert.equal(tracker.isLatest(videoARequest), true)

  const videoBRequest = tracker.begin()
  assert.equal(tracker.isLatest(videoARequest), false)
  assert.equal(tracker.isLatest(videoBRequest), true)

  tracker.invalidate()
  assert.equal(tracker.isLatest(videoBRequest), false)

  const videoCRequest = tracker.begin()
  assert.equal(tracker.isLatest(videoCRequest), true)
})

test("resolution outcome message distinguishes server success from refresh failure", () => {
  const approveOk = buildResolutionOutcomeMessage("approve", true)
  assert.equal(approveOk, "Proposta aprovada e vinculada ao momento existente.")

  const approveRefreshFailed = buildResolutionOutcomeMessage("approve", true, {
    refreshFailed: true,
  })
  assert.match(approveRefreshFailed, /no servidor/)
  assert.match(approveRefreshFailed, /atualização da tela falhou/)
  assert.doesNotMatch(approveRefreshFailed, /Não foi possível resolver/)

  const createRefreshFailed = buildResolutionOutcomeMessage("approve", false, {
    refreshFailed: true,
  })
  assert.match(createRefreshFailed, /novo momento no servidor/)

  const associateWithWarning = buildResolutionOutcomeMessage("associate", true, {
    refreshFailed: true,
    preservedWarning: "Valores anteriores preservados.",
  })
  assert.match(associateWithWarning, /atualização da tela falhou/)
  assert.match(associateWithWarning, /Valores anteriores preservados\./)

  const rejectRefreshFailed = buildResolutionOutcomeMessage("reject", false, {
    refreshFailed: true,
  })
  assert.match(rejectRefreshFailed, /rejeitada no servidor/)
})
