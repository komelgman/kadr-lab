"""Isolated development evaluations. Not imported by the engine or laboratory."""

def source_annotations(cases):
    """Standalone cases already include their published source annotations."""
    return cases


def canonical_context(context):
    """The standalone catalogue has no historical path aliases."""
    return context
