import assert from "node:assert/strict"
import test from "node:test"

import {
  CONFIG_SAVE_DEBOUNCE_MS,
  createConfigPersistenceController,
  mergePreservingUserEdits,
} from "./configPersistence.js"

function flushPromises() {
  return new Promise((resolve) => setImmediate(resolve))
}

function createFakeClock() {
  let nextId = 1
  const timers = new Map()
  return {
    timers,
    setTimer(fn, ms) {
      const id = nextId++
      timers.set(id, { fn, ms })
      return id
    },
    clearTimer(id) {
      timers.delete(id)
    },
    flushAll() {
      const pending = [...timers.values()]
      timers.clear()
      for (const entry of pending) entry.fn()
    },
  }
}

test("successful initial load without user interaction does not trigger POST /config", () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: (payload) => calls.push(payload),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  const initial = { highlights: { clip_time: 10 } }
  controller.markLoadSucceeded(initial)
  assert.equal(controller.scheduleSave(initial), false)
  assert.equal(controller.scheduleSave({ highlights: { clip_time: 20 } }), false)

  clock.flushAll()
  assert.equal(calls.length, 0)
  assert.equal(controller.getState().dirty, false)
})

test("failed GET /config never triggers POST /config even after state changes", () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: (payload) => calls.push(payload),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  controller.markLoadFailed()
  controller.markDirty()
  assert.equal(controller.scheduleSave({ highlights: { clip_time: 15 } }), false)

  clock.flushAll()
  assert.equal(calls.length, 0)
  assert.equal(controller.getState().loadedOk, false)
})

test("real user edit triggers a single debounced POST /config after 800 ms", async () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: async (payload) => {
      calls.push(payload)
      return { ok: true }
    },
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  const initial = { highlights: { clip_time: 10 } }
  controller.markLoadSucceeded(initial)

  controller.markDirty()
  assert.equal(controller.scheduleSave({ highlights: { clip_time: 12 } }), true)
  assert.equal(clock.timers.size, 1)
  assert.equal([...clock.timers.values()][0].ms, CONFIG_SAVE_DEBOUNCE_MS)

  assert.equal(controller.scheduleSave({ highlights: { clip_time: 15 } }), true)
  assert.equal(clock.timers.size, 1)
  assert.equal(calls.length, 0)

  clock.flushAll()
  await Promise.resolve()
  assert.deepEqual(calls, [{ highlights: { clip_time: 15 } }])
  assert.equal(controller.getState().dirty, false)
})

test("equivalent payload after dirty flag does not schedule a redundant POST", () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: (payload) => calls.push(payload),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  const initial = { highlights: { clip_time: 10 } }
  controller.markLoadSucceeded(initial)
  controller.markDirty()
  assert.equal(controller.scheduleSave({ highlights: { clip_time: 10 } }), false)

  clock.flushAll()
  assert.equal(calls.length, 0)
  assert.equal(controller.getState().dirty, false)
})

test("cancel clears pending debounced save", () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: (payload) => calls.push(payload),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  controller.markLoadSucceeded({ highlights: { clip_time: 10 } })
  controller.markDirty()
  controller.scheduleSave({ highlights: { clip_time: 25 } })
  controller.cancel()

  clock.flushAll()
  assert.equal(calls.length, 0)
})


test("latest save waits for an older pending save and remains the final value", async () => {
  const clock = createFakeClock()
  const pending = []
  const controller = createConfigPersistenceController({
    save: (payload) =>
      new Promise((resolve) => pending.push({ payload, resolve })),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  const latest = { highlights: { clip_time: 20 } }
  controller.markLoadSucceeded({ highlights: { clip_time: 10 } })

  controller.markDirty()
  controller.scheduleSave({ highlights: { clip_time: 15 } })
  clock.flushAll()
  controller.markDirty()
  controller.scheduleSave(latest)
  clock.flushAll()

  assert.equal(pending.length, 1)
  assert.deepEqual(pending[0].payload, { highlights: { clip_time: 15 } })
  pending[0].resolve({ ok: true })
  await flushPromises()

  assert.equal(pending.length, 2)
  assert.deepEqual(pending[1].payload, latest)
  pending[1].resolve({ ok: true })
  await flushPromises()

  controller.markDirty()
  assert.equal(controller.scheduleSave(latest), false)
  assert.equal(controller.getState().dirty, false)
})

test("user edit made while GET is pending survives load and is saved after debounce", async () => {
  const clock = createFakeClock()
  const calls = []
  const controller = createConfigPersistenceController({
    save: async (payload) => {
      calls.push(payload)
      return { ok: true }
    },
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  let resolveGet
  const getConfig = new Promise((resolve) => { resolveGet = resolve })
  const current = {
    cfg: { clip_time: 10, max_duration: 90 },
    output: "highlight.mp4",
  }
  const editedPaths = new Set()
  const loadedState = getConfig.then((response) => {
    const loaded = {
      cfg: { ...current.cfg, ...response.cfg },
      output: response.output,
    }
    const merged = mergePreservingUserEdits(current, loaded, editedPaths)
    controller.markLoadSucceeded(merged)
    return merged
  })

  current.cfg.clip_time = 35
  editedPaths.add("cfg.clip_time")
  controller.markDirty()
  resolveGet({ cfg: { clip_time: 20, max_duration: 60 }, output: "from-config.mp4" })

  const result = await loadedState
  assert.equal(result.cfg.clip_time, 35)
  assert.equal(result.cfg.max_duration, 60)
  assert.equal(result.output, "from-config.mp4")
  assert.equal(controller.scheduleSave(result), true)
  assert.equal([...clock.timers.values()][0].ms, CONFIG_SAVE_DEBOUNCE_MS)

  clock.flushAll()
  await Promise.resolve()
  assert.deepEqual(calls, [result])
  assert.equal(calls[0].cfg.clip_time, 35)
})

test("a failed save stays dirty so a later edit can retry", async () => {
  const clock = createFakeClock()
  const calls = []
  let attempt = 0
  const controller = createConfigPersistenceController({
    save: async (payload) => {
      calls.push(payload)
      attempt += 1
      if (attempt === 1) return { ok: false }
      return { ok: true }
    },
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  controller.markLoadSucceeded({ value: 1 })
  controller.markDirty()
  controller.scheduleSave({ value: 2 })
  clock.flushAll()
  await flushPromises()
  assert.equal(controller.getState().dirty, true)

  controller.markDirty()
  controller.scheduleSave({ value: 3 })
  clock.flushAll()
  await flushPromises()
  assert.deepEqual(calls, [{ value: 2 }, { value: 3 }])
  assert.equal(controller.getState().dirty, false)
})


test("serializes HTTP saves and writes the newest pending config last", async () => {
  const clock = createFakeClock()
  const requests = []
  let backendConfig = null
  const controller = createConfigPersistenceController({
    save: (payload) =>
      new Promise((resolve) => requests.push({
        payload,
        finish() {
          backendConfig = payload
          resolve({ ok: true })
        },
      })),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  controller.markLoadSucceeded({ value: "initial" })
  controller.markDirty()
  controller.scheduleSave({ value: "first" })
  clock.flushAll()

  assert.equal(requests.length, 1)
  assert.equal(controller.getState().saveInFlight, true)

  controller.markDirty()
  controller.scheduleSave({ value: "latest" })
  clock.flushAll()
  assert.equal(requests.length, 1)
  assert.equal(controller.getState().hasPendingSave, true)

  requests[0].finish()
  await flushPromises()
  assert.equal(requests.length, 2)
  assert.deepEqual(requests[1].payload, { value: "latest" })

  requests[1].finish()
  await flushPromises()
  assert.deepEqual(backendConfig, { value: "latest" })
  assert.equal(controller.getState().dirty, false)
  assert.equal(controller.getState().saveInFlight, false)
})

test("a newer value equal to the pre-flight value is saved after an in-flight write", async () => {
  const clock = createFakeClock()
  const requests = []
  let backendConfig = null
  const controller = createConfigPersistenceController({
    save: (payload) =>
      new Promise((resolve) => requests.push({
        payload,
        finish() {
          backendConfig = payload
          resolve({ ok: true })
        },
      })),
    setTimer: clock.setTimer,
    clearTimer: clock.clearTimer,
  })

  const initial = { value: "initial" }
  controller.markLoadSucceeded(initial)
  controller.markDirty()
  controller.scheduleSave({ value: "first" })
  clock.flushAll()

  controller.markDirty()
  assert.equal(controller.scheduleSave(initial), true)
  clock.flushAll()
  assert.equal(requests.length, 1)

  requests[0].finish()
  await flushPromises()
  assert.equal(requests.length, 2)
  assert.deepEqual(requests[1].payload, initial)
  requests[1].finish()
  await flushPromises()

  assert.deepEqual(backendConfig, initial)
  assert.equal(controller.getState().dirty, false)
})
