"""Download only the official validation CSV at the pinned dataset revision; never overwrite.

The SHA-256 was recorded at the first owner-authorized download (2026-11-09) and is
pinned in ``travelplanner_validation.VALIDATION_SHA256``; later downloads must match it.
Validation is used only with a frozen method: the official evaluator scores final
plans offline and is never repair feedback.
"""

import argparse
import hashlib
from pathlib import Path
from urllib.request import urlopen

from autonomous_llm_planning.travelplanner import DATASET_REVISION

VALIDATION_URL = (
    "https://huggingface.co/datasets/osunlp/TravelPlanner/resolve/"
    f"{DATASET_REVISION}/validation.csv"
)
DEFAULT_OUTPUT = Path("data/travelplanner/validation.csv")


def download_validation(destination: Path = DEFAULT_OUTPUT, expected_sha256: str | None = None) -> str:
    if destination.exists():
        digest = hashlib.sha256(destination.read_bytes()).hexdigest()
        if expected_sha256 is not None and digest != expected_sha256:
            raise FileExistsError("Destination exists with a different SHA-256")
        return digest
    with urlopen(VALIDATION_URL, timeout=60) as response:
        raw = response.read()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise ValueError("Downloaded validation CSV does not match the pinned SHA-256")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        output.write(raw)
    return digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    try:
        from autonomous_llm_planning.travelplanner_validation import VALIDATION_SHA256 as pinned
    except ImportError:
        pinned = None
    digest = download_validation(args.output, pinned)
    print(f"Verified {args.output} (SHA-256 {digest}, pinned={pinned is not None})")


if __name__ == "__main__":
    main()
