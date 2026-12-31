export function mergePreservingUserEdits<T extends object>(
  current: T,
  loaded: T,
  editedPaths: Iterable<string>,
): T

export const CONFIG_SAVE_DEBOUNCE_MS: number

export interface ConfigPersistenceState {
  loadedOk: boolean
  dirty: boolean
  disposed: boolean
  hasPendingTimer: boolean
  saveInFlight: boolean
  hasPendingSave: boolean
}

export interface ConfigPersistenceController {
  markLoadSucceeded(initialPayload?: Record<string, unknown>): void
  markLoadFailed(): void
  markDirty(): void
  scheduleSave(payload: Record<string, unknown>): boolean
  cancel(): void
  dispose(): void
  getState(): ConfigPersistenceState
}

export interface ConfigPersistenceOptions {
  save: (payload: Record<string, unknown>) => unknown
  debounceMs?: number
  setTimer?: (fn: () => void, ms: number) => unknown
  clearTimer?: (id: unknown) => void
}

export function createConfigPersistenceController(
  options: ConfigPersistenceOptions,
): ConfigPersistenceController
