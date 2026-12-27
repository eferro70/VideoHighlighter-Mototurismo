import ast
from pathlib import Path

import pytest

from modules.mototurismo.analysis.callback import (
    AnalysisCallbackError,
    deliver_analysis_callback,
)


def test_callback_receives_independent_analysis_copy():
    original = {"transcript": {"segments": [{"text": "original"}]}}
    received = {}

    def callback(**kwargs):
        received.update(kwargs)
        kwargs["analysis_data"]["transcript"]["segments"][0]["text"] = "changed"

    deliver_analysis_callback(
        callback,
        "/tmp/video.mp4",
        original,
        {"sample_rate": 5},
        False,
    )

    assert original["transcript"]["segments"][0]["text"] == "original"
    assert received["analysis_data"]["cache_complete"] is True
    assert received["analysis_data"]["analysis_parameters"] == {
        "sample_rate": 5
    }
    assert received["analysis_parameters"] == {"sample_rate": 5}
    assert received["from_cache"] is False
    assert received["video_path"] == "/tmp/video.mp4"


def test_callback_receives_cache_origin():
    received = {}

    deliver_analysis_callback(
        lambda **kwargs: received.update(kwargs),
        "/tmp/video.mp4",
        {"scenes": []},
        {"sample_rate": 10},
        True,
    )

    assert received["from_cache"] is True


def test_missing_analysis_data_raises_callback_error():
    with pytest.raises(AnalysisCallbackError, match="no analysis data"):
        deliver_analysis_callback(
            lambda **kwargs: None,
            "/tmp/video.mp4",
            None,
            {},
            False,
        )


def test_callback_exception_is_wrapped_and_chained():
    def callback(**kwargs):
        raise ValueError("database unavailable")

    with pytest.raises(AnalysisCallbackError) as exc_info:
        deliver_analysis_callback(
            callback,
            "/tmp/video.mp4",
            {"scenes": []},
            {},
            False,
        )

    assert isinstance(exc_info.value.__cause__, ValueError)
    assert "database unavailable" in str(exc_info.value)


@pytest.fixture
def pipeline_tree():
    source = Path("pipeline.py").read_text()
    return ast.parse(source)


def get_run_highlighter(tree):
    return next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "run_highlighter"
    )


def calls_named(node, name):
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == name
    ]


def test_pipeline_exposes_optional_analysis_callback(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)
    arguments = [arg.arg for arg in function.args.args]

    assert "analysis_callback" in arguments


def test_pipeline_delivers_analysis_before_editorial_selection(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)

    delivery_calls = calls_named(function, "deliver_analysis_callback")
    collection_calls = calls_named(function, "collect_analysis_data")

    assert len(delivery_calls) == 1
    assert len(collection_calls) >= 1
    assert any(
        call.lineno < delivery_calls[0].lineno
        for call in collection_calls
    )

    avoid_conditions = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.If)
        and "AVOID_ENABLED" in ast.unparse(node.test)
    ]

    assert avoid_conditions
    assert delivery_calls[0].lineno < min(
        node.lineno for node in avoid_conditions
    )


def test_batch_processing_forwards_callback_and_propagates_error(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)

    recursive_calls = [
        call
        for call in calls_named(function, "run_highlighter")
        if any(
            keyword.arg == "analysis_callback"
            for keyword in call.keywords
        )
    ]

    assert recursive_calls

    handlers = [
        handler
        for node in ast.walk(function)
        if isinstance(node, ast.Try)
        for handler in node.handlers
    ]

    assert any(
        isinstance(handler.type, ast.Name)
        and handler.type.id == "AnalysisCallbackError"
        and any(
            isinstance(statement, ast.Raise)
            for statement in handler.body
        )
        for handler in handlers
    )


def test_pipeline_propagates_callback_error_at_outer_level(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)

    assert any(
        isinstance(node, ast.ExceptHandler)
        and isinstance(node.type, ast.Name)
        and node.type.id == "AnalysisCallbackError"
        and any(
            isinstance(statement, ast.Raise)
            for statement in node.body
        )
        for node in ast.walk(function)
    )


def test_pipeline_collects_detector_observations_into_event_timeline(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)

    observation_callbacks = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.FunctionDef)
        and node.name == "report_object_event_observation"
    ]
    assert len(observation_callbacks) == 1
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "append"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "event_observations"
        for node in ast.walk(observation_callbacks[0])
    )

    detector_calls = [
        node
        for node in calls_named(function, "run_object_detection_single")
        if any(
            keyword.arg == "event_observation_callback"
            for keyword in node.keywords
        )
    ]
    assert len(detector_calls) == 1

    timeline_calls = calls_named(function, "group_event_observations")
    assert timeline_calls
    assert any(
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id == "analysis_data"
        and isinstance(node.slice, ast.Constant)
        and node.slice.value == "event_timeline"
        for node in ast.walk(function)
    )


def test_pipeline_serializes_observations_and_consolidated_gaps(pipeline_tree):
    function = get_run_highlighter(pipeline_tree)

    timeline_assignments = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Name)
            and target.value.id == "analysis_data"
            and isinstance(target.slice, ast.Constant)
            and target.slice.value == "event_timeline"
            for target in node.targets
        )
    ]
    assert len(timeline_assignments) >= 1

    serialized_keys = {
        key.value
        for assignment in timeline_assignments
        for node in ast.walk(assignment.value)
        if isinstance(node, ast.Dict)
        for key in node.keys
        if isinstance(key, ast.Constant)
    }
    assert {"schema", "max_gap_seconds", "observations", "candidates"} <= serialized_keys
