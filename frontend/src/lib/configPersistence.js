export const CONFIG_SAVE_DEBOUNCE_MS = 800

/** Apply loaded values while retaining state paths explicitly edited by the user. */
export function mergePreservingUserEdits(current, loaded, editedPaths) {
  const merged = { ...loaded }
  for (const path of editedPaths) {
    const segments = path.split(".")
    let source = current
    let target = merged
    for (let index = 0; index < segments.length - 1; index += 1) {
      const segment = segments[index]
      source = source[segment]
      target[segment] = { ...target[segment] }
      target = target[segment]
    }
    const leaf = segments[segments.length - 1]
    target[leaf] = source[leaf]
  }
  return merged
}

function stableSerialize(value) {
  return JSON.stringify(value)
}

/**
 * Coordinates debounced config persistence so initial load and failed reads
 * never trigger POST /config. Only explicit user edits mark state dirty.
 */
export function createConfigPersistenceController({
  save,
  debounceMs = CONFIG_SAVE_DEBOUNCE_MS,
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = (id) => clearTimeout(id),
}) {
  let loadedOk = false
  let dirty = false
  let disposed = false
  let timerId = null
  let saveSequence = 0
  let saveInFlight = false
  let lastSavedSerialized = null
  let pendingPayload = null
  let pendingSerialized = null

  const cancel = () => {
    if (timerId !== null) {
      clearTimer(timerId)
      timerId = null
    }
    pendingPayload = null
    pendingSerialized = null
  }

  const markLoadSucceeded = (initialPayload) => {
    loadedOk = true
    if (!dirty && initialPayload !== undefined) {
      lastSavedSerialized = stableSerialize(initialPayload)
    }
  }

  const markLoadFailed = () => {
    loadedOk = false
    dirty = false
    cancel()
  }

  const markDirty = () => {
    dirty = true
  }

  const startPendingSave = () => {
    if (
      disposed ||
      !loadedOk ||
      !dirty ||
      saveInFlight ||
      timerId !== null ||
      pendingPayload === null
    ) {
      return
    }

    const toSave = pendingPayload
    const savedKey = pendingSerialized
    pendingPayload = null
    pendingSerialized = null
    if (savedKey === lastSavedSerialized) {
      dirty = false
      return
    }

    const sequence = ++saveSequence
    saveInFlight = true
    let savePromise
    try {
      savePromise = save(toSave)
    } catch {
      saveInFlight = false
      return
    }
    void Promise.resolve(savePromise)
      .then((result) => {
        if (disposed || sequence !== saveSequence) return
        if (result && typeof result === "object" && result.ok === false) return
        lastSavedSerialized = savedKey
        if (pendingPayload === null && timerId === null) dirty = false
      })
      .catch(() => {
        // Keep dirty=true so a subsequent change can retry.
      })
      .finally(() => {
        if (sequence !== saveSequence) return
        saveInFlight = false
        if (!disposed && pendingPayload !== null && timerId === null) {
          startPendingSave()
        }
      })
  }

  const scheduleSave = (payload) => {
    if (disposed || !loadedOk || !dirty) return false
    const serialized = stableSerialize(payload)
    if (serialized === lastSavedSerialized && !saveInFlight) {
      dirty = false
      cancel()
      return false
    }
    if (timerId !== null) {
      clearTimer(timerId)
    }
    pendingPayload = payload
    pendingSerialized = serialized
    timerId = setTimer(() => {
      timerId = null
      startPendingSave()
    }, debounceMs)
    return true
  }

  const getState = () => ({
    loadedOk,
    dirty,
    disposed,
    hasPendingTimer: timerId !== null,
    saveInFlight,
    hasPendingSave: pendingPayload !== null,
  })

  const dispose = () => {
    disposed = true
    cancel()
  }

  return {
    markLoadSucceeded,
    markLoadFailed,
    markDirty,
    scheduleSave,
    cancel,
    dispose,
    getState,
  }
}
