"""Private temporary chunk directories used by transcript splitting."""

from __future__ import annotations

import os
import subprocess

import pytest

from modules.audio import transcript as tr


def _output_pattern(command):
    return command[-1]


def test_split_audio_uses_a_private_directory_and_returns_sorted_chunks(
    tmp_path, monkeypatch
):
    def fake_run(command, check):
        pattern = _output_pattern(command)
        folder = os.path.dirname(pattern)
        (tmp_path / os.path.basename(folder) / "chunk_001.wav").write_bytes(b"1")
        (tmp_path / os.path.basename(folder) / "chunk_000.wav").write_bytes(b"0")

    monkeypatch.setattr(tr.subprocess, "run", fake_run)

    chunks = tr.split_audio(str(tmp_path / "ride.mp4"))

    assert [os.path.basename(path) for path in chunks] == [
        "chunk_000.wav", "chunk_001.wav"
    ]
    chunk_dir = os.path.dirname(chunks[0])
    assert os.path.basename(chunk_dir).startswith(".transcript_chunks_")
    assert all(os.path.isfile(path) for path in chunks)


def test_split_audio_removes_partial_output_when_ffmpeg_fails(tmp_path, monkeypatch):
    def failing_run(command, check):
        folder = os.path.dirname(_output_pattern(command))
        (tmp_path / os.path.basename(folder) / "chunk_000.wav").write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(tr.subprocess, "run", failing_run)

    with pytest.raises(subprocess.CalledProcessError):
        tr.split_audio(str(tmp_path / "ride.mp4"))

    assert list(tmp_path.glob(".transcript_chunks_*")) == []


def test_split_audio_removes_output_when_cancelled(tmp_path, monkeypatch):
    class Process:
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

    process = Process()

    def fake_popen(command):
        folder = os.path.dirname(_output_pattern(command))
        (tmp_path / os.path.basename(folder) / "chunk_000.wav").write_bytes(b"partial")
        return process

    monkeypatch.setattr(tr.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(tr.time, "sleep", lambda _seconds: None)

    with pytest.raises(tr.TranscriptionCancelled):
        tr.split_audio(str(tmp_path / "ride.mp4"), should_cancel=lambda: True)

    assert list(tmp_path.glob(".transcript_chunks_*")) == []


def test_concurrent_splits_do_not_share_or_overwrite_chunks(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    rendezvous = Barrier(2)
    patterns = []

    def fake_run(command, check):
        pattern = _output_pattern(command)
        patterns.append(pattern)
        folder = os.path.dirname(pattern)
        # Both invocations must have reached FFmpeg before either writes.
        rendezvous.wait(timeout=5)
        (tmp_path / os.path.basename(folder) / "chunk_000.wav").write_bytes(
            os.path.basename(folder).encode()
        )

    monkeypatch.setattr(tr.subprocess, "run", fake_run)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(tr.split_audio, str(tmp_path / "same_video.mp4"))
            for _ in range(2)
        ]
        first, second = (future.result(timeout=10) for future in futures)

    assert len(first) == len(second) == 1
    assert first[0] != second[0]
    assert os.path.dirname(first[0]) != os.path.dirname(second[0])
    assert open(first[0], "rb").read() == os.path.basename(
        os.path.dirname(first[0])
    ).encode()
    assert open(second[0], "rb").read() == os.path.basename(
        os.path.dirname(second[0])
    ).encode()
