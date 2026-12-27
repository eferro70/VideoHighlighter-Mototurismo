"""Utilities for delivering video analysis to external persistence."""

from copy import deepcopy


class AnalysisCallbackError(RuntimeError):
    """Raised when external analysis persistence fails."""


def deliver_analysis_callback(
    callback,
    video_path,
    analysis_data,
    analysis_parameters,
    from_cache,
    coverage_stream_metadata=None,
):
    """Deliver an independent copy of completed analysis to a callback.

    The callback receives:
      - video_path
      - analysis_data
      - analysis_parameters
      - from_cache

    Callback failures are wrapped in AnalysisCallbackError.
    """
    if callback is None:
        return

    if analysis_data is None:
        raise AnalysisCallbackError(
            "Analysis callback requested, but no analysis data is available."
        )

    callback_data = deepcopy(analysis_data)
    callback_data["cache_complete"] = True
    callback_data["analysis_parameters"] = analysis_parameters
    if coverage_stream_metadata is not None:
        callback_data["_coverage_stream_metadata"] = deepcopy(coverage_stream_metadata)

    try:
        callback(
            video_path=video_path,
            analysis_data=callback_data,
            analysis_parameters=analysis_parameters,
            from_cache=from_cache,
        )
    except Exception as exc:
        raise AnalysisCallbackError(
            f"External analysis callback failed: {exc}"
        ) from exc
