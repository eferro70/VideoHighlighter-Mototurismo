import type {
  LibraryMoment,
  LibraryMomentDetail,
  PendingMomentProposal,
  ResolvePendingMomentProposalInput,
} from "./api"

export const CREATE_NEW_MOMENT_OPTION: "__create_new__"

export interface IntervalOverlapMatch {
  momentId: string
  start: number
  end: number
  iou: number
  intersection: number
}

export interface ProposalActionState {
  isLegacyMissingTolerance: boolean
  hasAvailableMoments: boolean
  existingSelected: boolean
  createSelected: boolean
  requiresExplicitChoice: boolean
  allowCreateOption: boolean
  canApprove: boolean
  canAssociate: boolean
  approveLabel: string
  associateLabel: string
}

export interface ProposalActionOptions {
  selection?: string
  availableMoments?: LibraryMoment[]
  busy?: boolean
  momentsLoading?: boolean
  momentsError?: string
}

export interface ProposalEditValues {
  start_seconds: number
  end_seconds: number
  title: string
  categories: { category: string; role: "primary" | "secondary" }[]
}

export function isCreateNewMomentSelection(selection: string): boolean
export function isExistingMomentSelection(
  selection: string,
  availableMoments: LibraryMoment[],
): boolean
export function getAvailableMomentsForProposal(
  proposal: PendingMomentProposal,
  moments: LibraryMoment[],
): LibraryMoment[]
export function getIntervalOverlapMetrics(
  firstStart: number,
  firstEnd: number,
  secondStart: number,
  secondEnd: number,
): { intersection: number; union: number; iou: number }
export function findOverlappingMoments(
  range: { start: number; end: number } | null,
  moments: LibraryMoment[],
): IntervalOverlapMatch[]
export function getProposalActionState(
  proposal: PendingMomentProposal,
  options: ProposalActionOptions,
): ProposalActionState
export function buildProposalResolutionPayload(
  decision: "approve" | "reject" | "associate",
  selection: string,
  edits: ProposalEditValues,
): ResolvePendingMomentProposalInput
export function getPreservedEditsWarning(
  moment: LibraryMomentDetail | null | undefined,
  submitted: ProposalEditValues | null | undefined,
  proposalSnapshotId?: string,
): string | null

export interface LatestRequestTracker {
  begin(): number
  isLatest(requestId: number): boolean
  invalidate(): void
}

export function createLatestRequestTracker(): LatestRequestTracker

export function buildResolutionOutcomeMessage(
  decision: "approve" | "reject" | "associate",
  hasMomentId: boolean,
  options?: {
    preservedWarning?: string | null
    refreshFailed?: boolean
  },
): string
