"""Local, lossless access to the public TravelPlanner sole-planning inputs.

No query interpretation, evaluator imports, or network/model calls belong here.
Structured benchmark labels and annotated plans are deliberately not retained.
"""

import csv
import hashlib
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


Split = Literal["train", "validation", "test"]
DATASET_REVISION = "8736504ecfc31b7f8b7e40122873c337e83fff7c"
TRAIN_SHA256 = "2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1"
SPLITS = ("train", "validation", "test")
REQUIRED_COLUMNS = ("query", "reference_information", "days", "level")


class TravelPlannerDataError(ValueError):
    """The source cannot supply an intact sole-planning instance."""


@dataclass(frozen=True, slots=True)
class TravelPlannerInstance:
    """Planner text plus experiment metadata, without privileged labels.

    row_index is zero-based in the original CSV, excluding the header.
    The upstream submission idx is row_index + 1. Metadata is not planner input.
    """

    split: Split
    row_index: int
    source_sha256: str
    days: int
    level: str
    query: str
    reference_information: str = field(repr=False)

    def planner_input(self) -> dict[str, str]:
        """Return only the two original strings consumed by sole_planning.py."""
        return {
            "query": self.query,
            "reference_information": self.reference_information,
        }


def load_instance(
    path: str | Path,
    *,
    split: Split,
    row_index: int = 0,
    expected_sha256: str | None = None,
) -> TravelPlannerInstance:
    """Read an original upstream CSV locally; never infer missing data.

    The caller supplies the split: filenames are not authoritative. A checksum
    can bind this selection to a known source. Extra benchmark columns are
    ignored, not parsed or exposed. Query and references retain their exact
    decoded CSV values, including whitespace and Python-literal-looking text.
    """
    if split not in SPLITS:
        raise ValueError("split must be train, validation, or test")
    if type(row_index) is not int or row_index < 0:
        raise ValueError("row_index must be a non-negative integer")

    raw = Path(path).read_bytes()
    source_sha256 = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and source_sha256 != expected_sha256:
        raise TravelPlannerDataError("Source SHA-256 does not match expected_sha256")

    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        columns = reader.fieldnames or []
        if len(columns) != len(set(columns)):
            raise TravelPlannerDataError("Duplicate CSV column names")
        if not set(REQUIRED_COLUMNS).issubset(columns):
            raise TravelPlannerDataError("Missing required sole-planning CSV columns")

        for index, row in enumerate(reader):
            if None in row or any(value is None for value in row.values()):
                raise TravelPlannerDataError(f"CSV row {index} has an incorrect field count")
            if index != row_index:
                continue
            if any(not row[key].strip() for key in REQUIRED_COLUMNS):
                raise TravelPlannerDataError(f"CSV row {index} has an empty required field")
            if row["days"] not in ("3", "5", "7"):
                raise TravelPlannerDataError(f"CSV row {index} has unsupported days metadata")
            if row["level"] not in ("easy", "medium", "hard"):
                raise TravelPlannerDataError(f"CSV row {index} has unsupported level metadata")
            return TravelPlannerInstance(
                split=split,
                row_index=index,
                source_sha256=source_sha256,
                days=int(row["days"]),
                level=row["level"],
                query=row["query"],
                reference_information=row["reference_information"],
            )
    except (UnicodeDecodeError, csv.Error):
        # Avoid including source records (or their labels) in error messages.
        raise TravelPlannerDataError("Invalid UTF-8 CSV source") from None

    raise IndexError(f"row_index {row_index} is outside the dataset")
