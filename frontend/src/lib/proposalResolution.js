export const CREATE_NEW_MOMENT_OPTION = "__create_new__"

export function isCreateNewMomentSelection(selection) {
  return selection === CREATE_NEW_MOMENT_OPTION
}

export function isExistingMomentSelection(selection, availableMoments) {
  if (!selection || isCreateNewMomentSelection(selection)) return false
  return availableMoments.some((moment) => moment.id === selection)
}

export function getAvailableMomentsForProposal(proposal, moments) {
  const unavailable = new Set(proposal.unavailable_moment_ids ?? [])
  const compatible = new Set(proposal.compatible_moment_ids ?? [])
  return moments.filter((moment) =>
    !unavailable.has(moment.id)
    && (proposal.matching_status === "historical_tolerance_missing" || compatible.has(moment.id)),
  )
}

export function getIntervalOverlapMetrics(firstStart, firstEnd, secondStart, secondEnd) {
  if (
    !Number.isFinite(firstStart) || !Number.isFinite(firstEnd)
    || !Number.isFinite(secondStart) || !Number.isFinite(secondEnd)
    || firstEnd <= firstStart || secondEnd <= secondStart
  ) {
    return { intersection: 0, union: 0, iou: 0 }
  }
  const intersection = Math.max(0, Math.min(firstEnd, secondEnd) - Math.max(firstStart, secondStart))
  const union = Math.max(firstEnd, secondEnd) - Math.min(firstStart, secondStart)
  return {
    intersection,
    union,
    iou: union > 0 ? intersection / union : 0,
  }
}

export function findOverlappingMoments(range, moments) {
  if (!range || !Number.isFinite(range.start) || !Number.isFinite(range.end) || range.end <= range.start) {
    return []
  }
  const matches = []
  for (const moment of moments) {
    const version = moment.current_version
    if (!version) continue
    const start = version.current_start_seconds
    const end = version.current_end_seconds
    const metrics = getIntervalOverlapMetrics(range.start, range.end, start, end)
    if (metrics.intersection > 0) {
      matches.push({
        momentId: moment.id,
        start,
        end,
        iou: metrics.iou,
        intersection: metrics.intersection,
      })
    }
  }
  return matches.sort((a, b) => b.iou - a.iou || a.start - b.start)
}

export function getProposalActionState(proposal, options) {
  const {
    selection = "",
    availableMoments = [],
    busy = false,
    momentsLoading = false,
    momentsError = "",
  } = options
  const isLegacyMissingTolerance = proposal.matching_status === "historical_tolerance_missing"
  const hasAvailableMoments = availableMoments.length > 0
  const existingSelected = isExistingMomentSelection(selection, availableMoments)
  const createSelected = isLegacyMissingTolerance && isCreateNewMomentSelection(selection)
  const requiresExplicitChoice = isLegacyMissingTolerance
    ? hasAvailableMoments
    : (proposal.compatible_moment_ids?.length ?? 0) > 0
  const allowCreateOption = isLegacyMissingTolerance
  const canCreateWithoutSelection = isLegacyMissingTolerance && !hasAvailableMoments
  const momentsUnavailable = momentsLoading || Boolean(momentsError)

  const canApprove = !busy && !momentsUnavailable && (
    existingSelected
    || createSelected
    || canCreateWithoutSelection
  )
  const canAssociate = !busy && !momentsUnavailable && existingSelected

  let approveLabel = "Aprovar"
  if (existingSelected) approveLabel = "Aprovar e atualizar"
  else if (createSelected || canCreateWithoutSelection) approveLabel = "Aprovar e criar"

  return {
    isLegacyMissingTolerance,
    hasAvailableMoments,
    existingSelected,
    createSelected,
    requiresExplicitChoice,
    allowCreateOption,
    canApprove,
    canAssociate,
    approveLabel,
    associateLabel: "Associar (manter estado)",
  }
}

export function buildProposalResolutionPayload(decision, selection, edits) {
  if (decision === "reject") return { decision: "reject" }
  const payload = {
    decision,
    start_seconds: edits.start_seconds,
    end_seconds: edits.end_seconds,
    title: edits.title,
    categories: edits.categories,
  }
  if (decision === "associate") {
    if (!selection || isCreateNewMomentSelection(selection)) {
      throw new Error("Selecione um momento deste vídeo para associar.")
    }
    return { ...payload, moment_id: selection }
  }
  if (selection && !isCreateNewMomentSelection(selection)) {
    return { ...payload, moment_id: selection }
  }
  return payload
}

export function getPreservedEditsWarning(moment, submitted, proposalSnapshotId) {
  if (!moment?.current_version || !submitted) return null
  const preservedFields = []
  const version = moment.current_version
  if (
    submitted.start_seconds != null
    && Math.abs(version.current_start_seconds - submitted.start_seconds) > 1e-6
  ) {
    preservedFields.push("início")
  }
  if (
    submitted.end_seconds != null
    && Math.abs(version.current_end_seconds - submitted.end_seconds) > 1e-6
  ) {
    preservedFields.push("fim")
  }
  if (submitted.title != null && version.current_title !== submitted.title) {
    preservedFields.push("título")
  }
  if (Array.isArray(submitted.categories) && Array.isArray(moment.categories)) {
    const serialize = (items) => items
      .map((item) => `${item.role}:${item.category}`)
      .sort()
      .join("|")
    if (serialize(submitted.categories) !== serialize(moment.categories)) {
      preservedFields.push("categorias")
    }
  }
  const hasPreservedHistory = Array.isArray(moment.history) && moment.history.some((entry) => {
    if (entry?.action !== "reanalysis") return false
    try {
      const after = typeof entry.after_json === "string"
        ? JSON.parse(entry.after_json)
        : entry.after_json
      return after?.human_edits_preserved === true
        && (!proposalSnapshotId || after?.snapshot_id === proposalSnapshotId)
    } catch {
      return false
    }
  })
  if (!preservedFields.length && !hasPreservedHistory) return null
  if (preservedFields.length) {
    return `Proposta vinculada e nova evidência registrada em nova versão, mas as edições enviadas (${preservedFields.join(", ")}) não substituíram os valores protegidos do momento.`
  }
  return "Proposta vinculada e nova evidência registrada em nova versão; os valores anteriores do momento foram preservados."
}

export function createLatestRequestTracker() {
  let latestId = 0
  return {
    begin() {
      latestId += 1
      return latestId
    },
    isLatest(requestId) {
      return requestId === latestId
    },
    invalidate() {
      latestId += 1
    },
  }
}

export function buildResolutionOutcomeMessage(
  decision,
  hasMomentId,
  options = {},
) {
  const { preservedWarning = null, refreshFailed = false } = options
  const baseMessage = decision === "approve"
    ? (hasMomentId
      ? "Proposta aprovada e vinculada ao momento existente."
      : "Proposta aprovada em um novo momento.")
    : decision === "reject"
      ? "Proposta rejeitada."
      : "Proposta associada ao momento (estado mantido)."
  if (refreshFailed) {
    const baseWithoutPeriod = baseMessage.endsWith(".")
      ? baseMessage.slice(0, -1)
      : baseMessage
    const detail = preservedWarning ? ` ${preservedWarning}` : ""
    return `${baseWithoutPeriod} no servidor, mas a atualização da tela falhou e pode exigir recarregamento.${detail}`
  }
  return preservedWarning || baseMessage
}
