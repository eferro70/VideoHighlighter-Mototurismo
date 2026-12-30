"""Contracts for timestamped transcript chunk coverage."""
import csv
from contextlib import nullcontext

import pytest

from modules.audio import transcript as tc


def test_manifest_uses_actual_segment_boundaries(tmp_path):
    manifest = tmp_path / "segments.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["chunk_000.wav", "0.000", "599.920"])
        writer.writerow(["chunk_001.wav", "599.920", "1200.375"])

    chunks = [str(tmp_path / "chunk_000.wav"), str(tmp_path / "chunk_001.wav")]
    assert tc._read_chunk_manifest(str(manifest), chunks) == [
        (0.0, 599.92), (599.92, 1200.375)
    ]


@pytest.mark.parametrize("row", [
    ["chunk_000.wav", "nan", "10"],
    ["chunk_000.wav", "10", "10"],
    ["chunk_000.wav", "-1", "10"],
    ["chunk_000.wav", "0", "inf"],
])
def test_manifest_rejects_invalid_intervals(tmp_path, row):
    manifest = tmp_path / "segments.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerow(row)

    with pytest.raises(RuntimeError, match="Invalid FFmpeg segment"):
        tc._read_chunk_manifest(str(manifest), [str(tmp_path / "chunk_000.wav")])


def test_manifest_rejects_missing_or_extra_chunks(tmp_path):
    manifest = tmp_path / "segments.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["chunk_000.wav", "0", "10"])
        writer.writerow(["unexpected.wav", "10", "20"])

    with pytest.raises(RuntimeError, match="Missing FFmpeg segment timing"):
        tc._read_chunk_manifest(str(manifest), [str(tmp_path / "chunk_000.wav"),
                                                 str(tmp_path / "chunk_001.wav")])


def test_manifest_rejects_duplicate_chunk_names(tmp_path):
    manifest = tmp_path / "segments.csv"
    with manifest.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["chunk_000.wav", "0", "10"])
        writer.writerow(["chunk_000.wav", "10", "20"])

    with pytest.raises(RuntimeError, match="Duplicate FFmpeg segment"):
        tc._read_chunk_manifest(str(manifest), [str(tmp_path / "chunk_000.wav")])


def _stub_transcriber(monkeypatch, tmp_path, fail_on_call=None, cancel_after_first=False):
    chunks = [str(tmp_path / "chunk_000.wav"), str(tmp_path / "chunk_001.wav")]
    intervals = [(0.0, 599.92), (599.92, 1200.375)]
    state = {"cancelled": False}

    class Model:
        calls = 0

        def transcribe(self, _chunk, **_kwargs):
            self.calls += 1
            if self.calls == fail_on_call:
                raise ValueError("decode failed")
            if cancel_after_first and self.calls == 1:
                state["cancelled"] = True
            return {"language": "en", "segments": []}  # Includes silent chunks.

    model = Model()
    monkeypatch.setattr(tc, "whisper_device", lambda: "mps")
    monkeypatch.setattr(tc, "load_whisper", lambda *_args, **_kwargs: (model, "mps"))
    monkeypatch.setattr(tc, "_mps_fp16", lambda: False)
    monkeypatch.setattr(tc, "split_audio", lambda *_args, **_kwargs: (chunks, intervals))
    monkeypatch.setattr(tc, "_whisper_progress", lambda *_args: nullcontext())
    monkeypatch.setattr(tc.loop_recovery, "is_loop", lambda _segment: False)
    monkeypatch.setattr(tc, "is_stretched", lambda _segment: False)
    monkeypatch.setattr(tc, "clean_segments", lambda segments: list(segments))
    monkeypatch.setattr(tc, "is_valid_speech", lambda _text: True)
    return state


def test_completed_silent_chunks_emit_temporal_evidence(monkeypatch, tmp_path):
    _stub_transcriber(monkeypatch, tmp_path)
    evidence = []

    result = tc.get_transcript_segments(
        str(tmp_path / "video.mp4"),
        cleanup=False,
        on_chunk_completed=evidence.append,
    )

    assert result == []
    assert evidence == [
        {"chunk_index": 0, "start_seconds": 0.0, "end_seconds": 599.92},
        {"chunk_index": 1, "start_seconds": 599.92, "end_seconds": 1200.375},
    ]


def test_failed_chunk_does_not_emit_evidence_and_keeps_prior_chunk(monkeypatch, tmp_path):
    _stub_transcriber(monkeypatch, tmp_path, fail_on_call=2)
    evidence = []

    with pytest.raises(ValueError, match="decode failed"):
        tc.get_transcript_segments(
            str(tmp_path / "video.mp4"),
            cleanup=False,
            on_chunk_completed=evidence.append,
        )

    assert evidence == [
        {"chunk_index": 0, "start_seconds": 0.0, "end_seconds": 599.92}
    ]


def test_cancelled_run_keeps_only_previously_completed_chunks(monkeypatch, tmp_path):
    state = _stub_transcriber(monkeypatch, tmp_path, cancel_after_first=True)
    evidence = []

    with pytest.raises(tc.TranscriptionCancelled):
        tc.get_transcript_segments(
            str(tmp_path / "video.mp4"),
            cleanup=False,
            should_cancel=lambda: state["cancelled"],
            on_chunk_completed=evidence.append,
        )

    assert evidence == [
        {"chunk_index": 0, "start_seconds": 0.0, "end_seconds": 599.92}
    ]


def test_callback_is_optional_for_legacy_callers(monkeypatch, tmp_path):
    _stub_transcriber(monkeypatch, tmp_path)

    assert tc.get_transcript_segments(
        str(tmp_path / "video.mp4"), cleanup=False
    ) == []

def test_legacy_split_result_does_not_claim_verified_coverage(monkeypatch, tmp_path):
    _stub_transcriber(monkeypatch, tmp_path)
    chunks = [str(tmp_path / "chunk_000.wav"), str(tmp_path / "chunk_001.wav")]
    monkeypatch.setattr(tc, "split_audio", lambda *_args, **_kwargs: chunks)
    evidence = []

    assert tc.get_transcript_segments(
        str(tmp_path / "video.mp4"),
        cleanup=False,
        on_chunk_completed=evidence.append,
    ) == []
    assert evidence == []

