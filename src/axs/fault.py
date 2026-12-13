"""Named process interruption points for the recovery scenarios."""

import os


def fault_point(stage: str) -> None:
    """End the writer immediately when a scenario selects this stage."""
    if os.environ.get("AXS_FAULT") == stage:
        os._exit(137)
