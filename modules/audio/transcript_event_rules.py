"""Explicit phrase rules that turn transcript segments into event observations.

Rules are opt-in and map a canonical event type to one or more multi-word
phrases. A match records the original transcript segment and its time span;
it is not a probability estimate or proof that the described event occurred.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

from modules.media.event_timeline import EventObservation


def normalize_transcript_event_rules(rules):
    """Validate and normalize event_type-to-phrases rule mappings.

    Single-word triggers are deliberately rejected: they are too ambiguous to
    act as event evidence on their own.
    """
    if not isinstance(rules, Mapping):
        raise TypeError("transcript event rules must be a mapping")

    normalized = {}
    for raw_event_type, raw_phrases in rules.items():
        if not isinstance(raw_event_type, str) or not raw_event_type.strip():
            raise ValueError("transcript event rule keys must be non-empty strings")
        event_type = raw_event_type.strip()
        if isinstance(raw_phrases, str):
            phrases = [raw_phrases]
        elif isinstance(raw_phrases, Sequence) and not isinstance(
            raw_phrases, (str, bytes)
        ):
            phrases = list(raw_phrases)
        else:
            raise TypeError(
                f"phrases for transcript event {event_type!r} must be a string or sequence"
            )

        clean_phrases = []
        for raw_phrase in phrases:
            if not isinstance(raw_phrase, str) or not raw_phrase.strip():
                raise ValueError(
                    f"phrases for transcript event {event_type!r} must be non-empty strings"
                )
            phrase = " ".join(raw_phrase.casefold().split())
            if len(re.findall(r"\w+", phrase, flags=re.UNICODE)) < 2:
                raise ValueError(
                    f"transcript event phrase {raw_phrase!r} must contain at least two words"
                )
            if phrase not in clean_phrases:
                clean_phrases.append(phrase)
        if not clean_phrases:
            raise ValueError(
                f"transcript event {event_type!r} must define at least one phrase"
            )
        normalized[event_type] = tuple(clean_phrases)
    return normalized


def _time(value, field):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be finite and non-negative")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be finite and non-negative") from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{field} must be finite and non-negative")
    return result


def _phrase_pattern(phrase):
    words = phrase.split()
    body = r"\s+".join(re.escape(word) for word in words)
    return re.compile(r"(?<!\w)" + body + r"(?!\w)", re.IGNORECASE | re.UNICODE)


def generate_transcript_event_observations(
    transcript_segments,
    rules,
    *,
    time_offset_seconds=0.0,
):
    """Return positive observations for configured phrase matches only.

    The observation timestamp is the segment midpoint. The original segment
    boundaries, exact transcript text and matched phrase remain attached as
    evidence. No absence observations are produced.
    """
    normalized_rules = normalize_transcript_event_rules(rules)
    offset = _time(time_offset_seconds, "time_offset_seconds")
    if isinstance(transcript_segments, (str, bytes)) or not isinstance(
        transcript_segments, Sequence
    ):
        raise TypeError("transcript_segments must be a sequence")

    compiled = {
        event_type: tuple(
            (phrase, _phrase_pattern(phrase)) for phrase in phrases
        )
        for event_type, phrases in normalized_rules.items()
    }
    collected = {}
    for segment in transcript_segments:
        if not isinstance(segment, Mapping):
            continue
        text = segment.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        start = _time(segment.get("start"), "transcript segment start") + offset
        end = _time(segment.get("end"), "transcript segment end") + offset
        if end < start:
            raise ValueError("transcript segment end must not precede start")
        midpoint = (start + end) / 2.0

        for event_type, phrase_rules in compiled.items():
            matches = [
                phrase for phrase, pattern in phrase_rules
                if pattern.search(text)
            ]
            if not matches:
                continue
            key = (event_type, midpoint)
            record = collected.setdefault(key, {
                "texts": [],
                "phrases": [],
                "start": start,
                "end": end,
            })
            if text.strip() not in record["texts"]:
                record["texts"].append(text.strip())
            for phrase in matches:
                if phrase not in record["phrases"]:
                    record["phrases"].append(phrase)
            record["start"] = min(record["start"], start)
            record["end"] = max(record["end"], end)

    observations = []
    for (event_type, timestamp), record in sorted(
        collected.items(), key=lambda item: (item[0][1], item[0][0])
    ):
        observations.append(EventObservation(
            event_type=event_type,
            timestamp_seconds=timestamp,
            state="present",
            source="transcript_rule",
            evidence_text=" | ".join(record["texts"]),
            matched_phrase="; ".join(record["phrases"]),
            evidence_start_seconds=record["start"],
            evidence_end_seconds=record["end"],
        ))
    return tuple(observations)
