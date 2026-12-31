import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

import main
import signal_timeline_viewer as viewer
from modules.report import analysis_ondemand


@pytest.mark.parametrize(("persisted", "expected_done"), [(True, 1), (False, 0)])
def test_signal_run_worker_counts_only_persisted_results(
        monkeypatch, persisted, expected_done):
    worker = main.SignalRunWorker("shots", ["sample.mp4"])
    worker._run_one = lambda *_args: {"scenes": [1]}
    monkeypatch.setattr(
        analysis_ondemand, "merge_into_cache",
        lambda *_args, **_kwargs: persisted)
    logs = []
    finished = []
    worker.log.connect(logs.append)
    worker.finished.connect(finished.append)

    worker.run()

    assert worker.done == expected_done
    assert finished == [f"Shots: {expected_done}/1 done"]
    if persisted:
        assert not any("not persisted" in line for line in logs)
    else:
        assert any("analysis completed" in line and "not persisted" in line
                   for line in logs)


@pytest.mark.parametrize("persisted", [True, False])
def test_viewer_cache_merge_returns_persistence_result(monkeypatch, persisted):
    monkeypatch.setattr(
        analysis_ondemand, "merge_into_cache",
        lambda *_args, **_kwargs: persisted)
    subject = SimpleNamespace(video_path="sample.mp4", cache_data={})

    assert viewer.SignalTimelineWindow._merge_into_cache_file(
        subject, {"scenes": []}) is persisted


def test_failed_persistence_keeps_analysis_result_in_memory():
    class _Status:
        value = ""

        def setText(self, value):
            self.value = value

        def text(self):
            return self.value

    class _StatusBar:
        message = ""

        def showMessage(self, message, _timeout):
            self.message = message

    class _Subject:
        def __init__(self):
            self.cache_data = {}
            self._analyze_rows = {"shots": {"status": _Status()}}
            self.signal_scene = SimpleNamespace(action_types=[], object_classes=[])
            self._status_bar = _StatusBar()

        def _set_analyze_busy(self, _kind, _busy):
            pass

        def _merge_into_cache_file(self, _patch):
            return False

        def _enable_layer_and_reload(self, _layer):
            pass

        def statusBar(self):
            return self._status_bar

        def _update_status(self):
            pass

    subject = _Subject()
    result = {"scenes": [{"start": 1.0, "end": 2.0}], "scenes_source": "test"}

    viewer.SignalTimelineWindow._on_analysis_finished(subject, "shots", result)

    assert subject.cache_data["scenes"] == result["scenes"]
    assert subject.cache_data["scenes_source"] == "test"
    assert "not saved (kept in memory)" in subject._analyze_rows["shots"]["status"].text()
    assert "could not be saved to cache" in subject._status_bar.message


def test_transcript_keyword_count_keeps_failed_persistence_warning():
    class _Status:
        value = ""

        def setText(self, value):
            self.value = value

        def text(self):
            return self.value

    class _StatusBar:
        def showMessage(self, _message, _timeout):
            pass

    class _KeywordInput:
        def text(self):
            return "custom phrase"

    class _SignalScene:
        action_types = []
        object_classes = []
        visible_layers = {}

        def set_transcript_keywords(self, _keywords):
            pass

        def _nav_timestamps_transcript(self):
            return [1.0, 2.0, 3.0]

    class _Subject:
        def __init__(self):
            self.cache_data = {}
            self._analyze_rows = {"transcript": {"status": _Status()}}
            self.signal_scene = _SignalScene()
            self.analyze_transcript_kw = _KeywordInput()

        def _set_analyze_busy(self, _kind, _busy):
            pass

        def _merge_into_cache_file(self, _patch):
            return False

        def _enable_layer_and_reload(self, _layer):
            pass

        def _refresh_transcript_panel(self, _segments):
            pass

        def _apply_transcript_keywords(self):
            viewer.SignalTimelineWindow._apply_transcript_keywords(self)

        def statusBar(self):
            return _StatusBar()

        def _update_status(self):
            pass

    subject = _Subject()
    result = {"segments": [{"start": 1.0, "end": 2.0, "text": "custom phrase"}]}

    viewer.SignalTimelineWindow._on_analysis_finished(
        subject, "transcript", result)

    status = subject._analyze_rows["transcript"]["status"].text()
    assert "3 match(es)" in status
    assert "not saved (kept in memory)" in status

    subject._apply_transcript_keywords()
    status = subject._analyze_rows["transcript"]["status"].text()
    assert "3 match(es)" in status
    assert "not saved (kept in memory)" in status
