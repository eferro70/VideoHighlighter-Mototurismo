import pytest

from modules.vision import detection_backend
import pipeline


def test_detector_respects_auto_install_models_false(monkeypatch):
    calls = {}

    def fake_build_object_detector(**kwargs):
        calls.update(kwargs)
        return None, []

    monkeypatch.setattr(
        detection_backend, "build_object_detector", fake_build_object_detector
    )

    pipeline._build_configured_object_detector(
        {"auto_install_models": False},
        mode="coco",
        custom_model_xml="",
        device="AUTO",
        default_prefer="small",
        log=lambda _message: None,
    )

    assert calls["auto_install"] is False


@pytest.mark.parametrize("gui_config", [{}, None])
def test_detector_auto_install_defaults_to_true(monkeypatch, gui_config):
    calls = {}

    def fake_build_object_detector(**kwargs):
        calls.update(kwargs)
        return None, []

    monkeypatch.setattr(
        detection_backend, "build_object_detector", fake_build_object_detector
    )

    pipeline._build_configured_object_detector(
        gui_config,
        mode="coco",
        custom_model_xml="",
        device="AUTO",
        default_prefer="small",
        log=lambda _message: None,
    )

    assert calls["auto_install"] is True
