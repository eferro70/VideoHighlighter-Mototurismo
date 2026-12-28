from __future__ import annotations

import asyncio

import sidecar.server as server
from modules.system import app_paths


def _run(coro):
    return asyncio.run(coro)


def _fail_if_coco_is_loaded(_name):
    raise AssertionError("custom lookup must not load COCO")


def test_custom_model_returns_its_class_names(tmp_path, monkeypatch):
    model = tmp_path / "custom.xml"
    model.write_text("model")
    seen = []
    monkeypatch.setattr(app_paths, "object_model_names",
                        lambda path: seen.append(path) or ["smoke", "fire"])

    result = _run(server.get_object_labels("custom", str(model)))

    assert result["labels"] == ["smoke", "fire"]
    assert result["source"] == "custom"
    assert seen == [str(model)]


def test_default_object_labels_remain_coco(monkeypatch):
    monkeypatch.setattr(app_paths, "data_file", lambda _name: "coco.json")
    monkeypatch.setattr(server, "_load_label_json",
                        lambda _path: ["person", "bicycle"])

    result = _run(server.get_object_labels())

    assert result["labels"] == ["person", "bicycle"]
    assert result["source"] == "standard"


def test_empty_custom_model_path_returns_no_labels(monkeypatch):
    monkeypatch.setattr(app_paths, "data_file", _fail_if_coco_is_loaded)

    result = _run(server.get_object_labels("custom", ""))

    assert result["labels"] == []
    assert result["source"] == "custom"


def test_missing_custom_model_path_returns_no_labels(tmp_path, monkeypatch):
    monkeypatch.setattr(app_paths, "data_file", _fail_if_coco_is_loaded)

    result = _run(server.get_object_labels(
        "custom", str(tmp_path / "missing.xml")
    ))

    assert result["labels"] == []
    assert result["source"] == "custom"


def test_legacy_object_labels_route_still_defaults_to_coco(monkeypatch):
    monkeypatch.setattr(app_paths, "data_file", lambda _name: "coco.json")
    monkeypatch.setattr(server, "_load_label_json",
                        lambda _path: ["person", "bicycle"])

    result = _run(server.get_labels("objects"))

    assert result["labels"] == ["person", "bicycle"]
    assert result["source"] == "standard"
