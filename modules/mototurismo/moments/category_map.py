"""Conservative mappings from emitted event labels to library categories.

Event labels from object/action models and transcript rules may be dynamic.
Only exact, reviewed labels belong here; unknown labels remain withheld by
``generate_moment_proposals``. In particular, object presence does not prove
an action, and generic actions do not establish a road or travel context.

Reviewed mapping:
* ``riding motorcycle`` -> ``pilotagem``: the action label explicitly
  describes operating a motorcycle.

Other editorial categories remain available for human review, but are not
inferred from generic object detections, contextual signals, or ambiguous
action labels.
"""

from types import MappingProxyType


EVENT_CATEGORY_MAP = MappingProxyType({
    "riding motorcycle": "pilotagem",
})
