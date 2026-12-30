import assert from "node:assert/strict"
import test from "node:test"

import { createMomentPlaybackController } from "./momentPlayback.js"

class FakeVideo {
  readyState = 1
  duration = 240
  currentTime = 0
  paused = true
  listeners = new Map()

  addEventListener(event, listener) {
    const listeners = this.listeners.get(event) ?? new Set()
    listeners.add(listener)
    this.listeners.set(event, listeners)
  }

  removeEventListener(event, listener) {
    this.listeners.get(event)?.delete(listener)
  }

  dispatch(event) {
    for (const listener of this.listeners.get(event) ?? []) listener()
  }

  pause() {
    this.paused = true
  }

  play() {
    this.paused = false
    this.dispatch("play")
    return Promise.resolve()
  }
}

function setup() {
  const video = new FakeVideo()
  const controller = createMomentPlaybackController(video)
  return { video, controller }
}

test("selecting a moment seeks to its start, including before metadata loads", () => {
  const video = new FakeVideo()
  video.readyState = 0
  const controller = createMomentPlaybackController(video)

  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 }, true)
  assert.equal(video.currentTime, 0)

  video.readyState = 1
  video.dispatch("loadedmetadata")
  assert.equal(video.currentTime, 125)
})

test("review playback pauses at and cannot seek beyond the moment end", async () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 }, true)
  await controller.play()

  video.currentTime = 143.2
  video.dispatch("timeupdate")
  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 143)

  video.currentTime = 180
  video.dispatch("seeking")
  assert.equal(video.currentTime, 143)
})

test("starting playback from outside the interval returns to its start", async () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 })
  video.currentTime = 180
  await controller.play()

  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 125)
  video.dispatch("seeked")
  assert.equal(video.paused, false)
  assert.equal(video.currentTime, 125)
})

test("changing moment cancels resume from a pending seek in the previous moment", () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 })
  video.currentTime = 180
  video.dispatch("play")

  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 125)

  controller.setRange({ start: 205, end: 218 }, true)
  video.dispatch("seeked")

  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 205)
})

test("repeat returns to the start and plays the selected interval", async () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 })
  video.currentTime = 143
  await controller.repeat()

  assert.equal(video.currentTime, 125)
  assert.equal(video.paused, false)
})

test("changing moment replaces both playback boundaries", async () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 }, true)
  controller.setRange({ start: 205, end: 218 }, true)

  assert.equal(video.currentTime, 205)
  await controller.play()
  video.currentTime = 143
  video.dispatch("timeupdate")
  assert.equal(video.paused, false)

  video.currentTime = 218
  video.dispatch("timeupdate")
  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 218)
})

test("full-video mode removes review limits and destroy unregisters listeners", async () => {
  const { video, controller } = setup()
  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 }, true)
  controller.setMode("full")
  await controller.play()
  video.currentTime = 190
  video.dispatch("timeupdate")

  assert.equal(video.paused, false)
  assert.equal(video.currentTime, 190)

  controller.setMode("review")
  controller.setRange({ start: 125, end: 143 }, true)
  await controller.play()
  video.currentTime = 143
  video.dispatch("timeupdate")
  assert.equal(video.paused, true)
  assert.equal(video.currentTime, 143)

  controller.destroy()
  assert.equal([...video.listeners.values()].every((set) => set.size === 0), true)
})
