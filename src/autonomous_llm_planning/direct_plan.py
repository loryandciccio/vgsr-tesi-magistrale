"""Offline Direct syntax and literal reference checks, independent of evaluators.

No query parsing, fuzzy entity replacement, semantic repair, or API calls.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

PARSER_VERSION = "direct_literal_v1"
FIELDS = {
    "Current City": "current_city", "Transportation": "transportation",
    "Breakfast": "breakfast", "Attraction": "attraction", "Lunch": "lunch",
    "Dinner": "dinner", "Accommodation": "accommodation",
}
TABLES = {
    "Attractions in ": ("Name", "Latitude", "Longitude", "Address", "Phone", "Website", "City"),
    "Restaurants in ": ("Name", "Average Cost", "Cuisines", "Aggregate Rating", "City"),
    "Accommodations in ": ("NAME", "price", "room type", "house_rules", "minimum nights",
                            "maximum occupancy", "review rate number", "city"),
    "Flight from ": ("Flight Number", "Price", "DepTime", "ArrTime", "ActualElapsedTime",
                      "FlightDate", "OriginCityName", "DestCityName", "Distance"),
}
FLIGHT = re.compile(
    r"Flight Number: (?P<number>[^,]+), from (?P<origin>.+?) to (?P<destination>.+?), "
    r"Departure Time: (?P<departure>\d{2}:\d{2}), Arrival Time: (?P<arrival>\d{2}:\d{2})"
)


@dataclass(frozen=True)
class ParsedPlan:
    plan: list[dict]
    errors: tuple[str, ...]

    @property
    def valid(self) -> bool:
        return not self.errors


def parse_direct(text: str, *, expected_days: int) -> ParsedPlan:
    """Accept the example's labelled lines; preserve all field values literally.

    Only line endings, blank lines, the optional initial Travel Plan: wrapper,
    and the single separator space after a label are syntax. No fences/prose,
    duplicate/unknown/missing labels, reordered fields or day renumbering.
    '-' is a value, not proof that an activity is unnecessary.
    """
    days, errors = [], []
    current = None
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if line == "Travel Plan:" and current is None and not days and number == 1:
            continue
        match = re.fullmatch(r"Day ([1-9]\d*):", line)
        if match:
            current = {"days": int(match[1])}
            days.append(current)
            continue
        label, separator, value = line.partition(": ")
        if current is None or not separator or label not in FIELDS:
            errors.append(f"line {number}: unsupported syntax")
            continue
        key = FIELDS[label]
        if key in current:
            errors.append(f"line {number}: duplicate {key}")
            continue
        if not value.strip():
            errors.append(f"line {number}: empty {key}")
        current[key] = value
    if [day["days"] for day in days] != list(range(1, expected_days + 1)):
        errors.append("day sequence/count differs from expected duration")
    for index, day in enumerate(days, 1):
        if list(day) != ["days", *FIELDS.values()]:
            errors.append(f"block {index}: missing or reordered fields")
    return ParsedPlan(days, tuple(errors))


def submission_record(parsed: ParsedPlan, *, row_index: int, query: str) -> dict:
    """One candidate record, NOT a split-aligned official submission."""
    if not parsed.valid:
        raise ValueError("Cannot export an invalid Direct plan")
    if type(row_index) is not int or row_index < 0:
        raise ValueError("row_index must be non-negative")
    return {"idx": row_index + 1, "query": query, "plan": parsed.plan}


def reference_tables(text: str) -> tuple[dict[str, list[dict]], list[str]]:
    """Read only Description/Content literals and right-aligned pandas tables.

    Header end offsets define columns. Reject malformed/ellipsized tables;
    unsupported sections remain explicit. Never use the structured ref JSONL
    or benchmark labels. A safe literal parser does not execute Python code.
    """
    tables, issues = {}, []
    try:
        sections = ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError):
        return {}, ["reference literal unsupported"]
    if not isinstance(sections, list):
        return {}, ["reference sections must be a list"]
    for index, section in enumerate(sections):
        if (not isinstance(section, dict) or set(section) != {"Description", "Content"}
                or not all(isinstance(v, str) for v in section.values())):
            issues.append(f"section {index}: unsupported shape")
            continue
        description, content = section["Description"], section["Content"]
        columns = next((cols for prefix, cols in TABLES.items() if description.startswith(prefix)), None)
        if columns is None:
            issues.append(f"section {index}: unsupported reference type")
            continue
        if description in tables:
            issues.append(f"section {index}: duplicate table")
            continue
        lines = content.splitlines()
        try:
            header = lines[0]
            ends, position = [], 0
            for column in columns:
                position = header.index(column, position) + len(column)
                ends.append(position)
            rows = []
            for line in lines[1:]:
                if not line.strip():
                    continue
                if "..." in line or "…" in line or len(line) > ends[-1]:
                    raise ValueError
                values = [line[start:end].strip() for start, end in zip([0, *ends[:-1]], ends)]
                # pandas restaurant tables retain a numeric row index.
                if description.startswith("Restaurants in "):
                    values[0] = re.sub(r"^\d+\s+", "", values[0])
                if not all(values):
                    raise ValueError
                rows.append(dict(zip(columns, values)))
            if not rows:
                raise ValueError
            tables[description] = rows
        except (ValueError, IndexError):
            issues.append(f"section {index}: unsupported/truncated table")
    return tables, issues


def check_grounding(parsed: ParsedPlan, reference_text: str) -> dict:
    """Literal entity/city lookup and flight tuple checks, not a quality score.

    A single terminal period is diagnosed as noncanonical only if removing it
    yields an exact full entity/city match; neither plan nor export is changed.
    Duplicate names stay ambiguous, with all candidate records retained.
    """
    tables, issues = reference_tables(reference_text)
    findings = []
    if not parsed.valid:
        return {"status": "not_checked_invalid_format", "reference_issues": issues, "items": []}
    for day in parsed.plan:
        for field in ("transportation", "breakfast", "attraction", "lunch", "dinner", "accommodation"):
            value = day[field]
            if value == "-":
                findings.append({"day": day["days"], "field": field, "value": value,
                                 "status": "placeholder_not_verified"})
                continue
            values = value.split(";") if field == "attraction" else [value]
            for item in values:
                if not item:  # A trailing attraction separator has no entity.
                    continue
                candidates, status = [], "not_found"
                if field == "transportation":
                    match = FLIGHT.fullmatch(item)
                    if match is None:
                        status = "unsupported_transportation"
                    else:
                        for name, rows in tables.items():
                            if name.startswith("Flight from "):
                                candidates.extend(row for row in rows if row["Flight Number"] == match["number"])
                        exact = [row for row in candidates if
                                 (row["OriginCityName"], row["DestCityName"], row["DepTime"], row["ArrTime"]) ==
                                 (match["origin"], match["destination"], match["departure"], match["arrival"])]
                        status = "exact" if len(exact) == 1 else "ambiguous" if exact else "flight_tuple_mismatch" if candidates else "not_found"
                        if exact:
                            candidates = exact
                else:
                    prefix = ("Attractions in " if field == "attraction" else
                              "Accommodations in " if field == "accommodation" else "Restaurants in ")
                    name_key, city_key = ("NAME", "city") if field == "accommodation" else ("Name", "City")
                    pool = [row for name, rows in tables.items() if name.startswith(prefix) for row in rows]
                    candidates = [row for row in pool if item == f"{row[name_key]}, {row[city_key]}"]
                    if candidates:
                        status = "exact" if len(candidates) == 1 else "ambiguous"
                    elif item.endswith("."):
                        candidates = [row for row in pool if item[:-1] == f"{row[name_key]}, {row[city_key]}"]
                        if candidates:
                            status = "noncanonical_terminal_period"
                findings.append({"day": day["days"], "field": field, "value": item,
                                 "status": status, "candidates": candidates})
    return {"status": "partial_reference_checks", "reference_issues": issues, "items": findings}


def reference_cost_inventory(grounding: dict) -> dict:
    """Conditional arithmetic for one traveller/one room, never total trip cost.

    Each listed accommodation occurrence is assumed one paid night. Missing
    meals, attractions, local transport, taxes etc. are NOT assigned zero cost.
    Ambiguous records produce an interval, without selecting one candidate.
    """
    from decimal import Decimal, InvalidOperation

    if grounding["status"] != "partial_reference_checks":
        return {"status": "not_available_invalid_format", "known_components_range_usd": None}
    subtotals = {"flights": [Decimal(0), Decimal(0)], "meals": [Decimal(0), Decimal(0)],
                 "accommodation": [Decimal(0), Decimal(0)]}
    unresolved = []
    for item in grounding["items"]:
        field, status = item["field"], item["status"]
        if field == "attraction" or status == "placeholder_not_verified":
            continue
        category, key = (("flights", "Price") if field == "transportation" else
                         ("accommodation", "price") if field == "accommodation" else
                         ("meals", "Average Cost"))
        try:
            if status not in ("exact", "ambiguous", "exact_tuple_date_unverified"):
                raise ValueError
            values = [Decimal(row[key]) for row in item["candidates"]]
            if not values or any(not value.is_finite() or value < 0 for value in values):
                raise ValueError
            subtotals[category][0] += min(values)
            subtotals[category][1] += max(values)
        except (KeyError, ValueError, InvalidOperation):
            unresolved.append({"day": item["day"], "field": field})
    return {
        "status": "conditional_partial_cost_not_budget_verdict",
        "assumptions": ["one traveller", "one room", "one night per listed accommodation occurrence",
                        "reference average meal cost used as nominal cost"],
        "subtotals_usd": {key: [float(v) for v in values] for key, values in subtotals.items()},
        "known_components_range_usd": [float(sum(v[i] for v in subtotals.values())) for i in (0, 1)],
        "unresolved_listed_items": unresolved,
        "excluded": ["unlisted meals", "attraction fees", "local transport", "taxes and extras"],
    }


PARSER_VERSION_V2 = "direct_literal_v2"
REFERENCE_PARSER_VERSION = "reference_tables_v2"
SUBMISSION_VERSION = "direct_submission_v2"


def parse_direct_v2(text: str, *, expected_days: int) -> ParsedPlan:
    """V1 grammar with the wrapper allowed on the first nonblank line only.

    No field value or other syntax is normalized by this parser.
    """
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.strip():
            if line.rstrip("\r\n") == "Travel Plan:":
                lines[index] = "\n" if line.endswith(("\n", "\r")) else ""
            break
    return parse_direct("".join(lines), expected_days=expected_days)


def evaluation_record_v2(parsed: ParsedPlan, *, row_index: int, query: str,
                         reference_text: str) -> tuple[dict, list[dict]]:
    """Copy literal values and apply only T1/T2, recording every annotation.

    City evidence comes from reference descriptions, never entity lookup or
    privileged labels. This is not equivalent to the official GPT-4 parser.
    """
    from copy import deepcopy

    record = deepcopy(submission_record(parsed, row_index=row_index, query=query))
    cities = set()
    try:
        sections = ast.literal_eval(reference_text)
        if isinstance(sections, list):
            for section in sections:
                if isinstance(section, dict) and isinstance(section.get("Description"), str):
                    description = section["Description"]
                    for prefix in ("Attractions in ", "Restaurants in ", "Accommodations in "):
                        if description.startswith(prefix):
                            cities.add(description[len(prefix):])
    except (ValueError, SyntaxError, TypeError):
        pass
    transformations = []
    for day in record["plan"]:
        def log(field, index, op, before, after, **details):
            transformations.append({"day": day["days"], "field": field, "item_index": index,
                                    "op": op, "before": before, "after": after, **details})

        def terminal_period(field, index, value):
            if not value.endswith("."):
                return value
            city = value.rsplit(", ", 1)[-1] if ", " in value else None
            if city is not None and city[:-1] in cities and city not in cities:
                log(field, index, "remove_terminal_period", value, value[:-1])
                return value[:-1]
            log(field, index, "terminal_period_retained", value, value)
            return value

        for field in ("current_city", "transportation", "days"):
            if isinstance(day[field], str) and day[field].endswith("."):
                log(field, None, "not_normalized", day[field], day[field])
        for field in ("breakfast", "lunch", "dinner", "accommodation"):
            day[field] = terminal_period(field, None, day[field])
        value = day["attraction"]
        if value != "-":
            if not value.endswith(";"):
                log("attraction", None, "append_terminal_semicolon", value, value + ";")
                value += ";"
            items = value.split(";")[:-1]
            for index, item in enumerate(items):
                if item == "":
                    log("attraction", index, "warning", item, item, reason="empty_attraction_element")
                if item != item.strip():
                    log("attraction", index, "warning", item, item, reason="surrounding_whitespace")
                items[index] = terminal_period("attraction", index, item)
            day["attraction"] = ";".join(items) + ";"
    return record, transformations


def reference_tables_v2(text: str) -> tuple[dict[str, list[dict]], list[str], dict[str, str]]:
    """Read only Description/Content literals and right-aligned pandas tables.

    Header end offsets define columns. Reject standalone ellipsis rows;
    unsupported sections remain explicit. Never use the structured ref JSONL
    or benchmark labels. A safe literal parser does not execute Python code.
    """
    tables, issues, empty_sections = {}, [], {}
    try:
        sections = ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError):
        return {}, ["reference literal unsupported"], {}
    if not isinstance(sections, list):
        return {}, ["reference sections must be a list"], {}
    for index, section in enumerate(sections):
        if (not isinstance(section, dict) or set(section) != {"Description", "Content"}
                or not all(isinstance(v, str) for v in section.values())):
            issues.append(f"section {index}: unsupported shape")
            continue
        description, content = section["Description"], section["Content"]
        columns = next((cols for prefix, cols in TABLES.items() if description.startswith(prefix)), None)
        if columns is None:
            issues.append(f"section {index}: unsupported reference type")
            continue
        if description in tables:
            issues.append(f"section {index}: duplicate table")
            continue
        if description.startswith("Flight from ") and re.fullmatch(
                r"There is no flight from .+ to .+ on \d{4}-\d{2}-\d{2}\.", content):
            tables[description] = []
            empty_sections[description] = "no_flight_listed"
            continue
        lines = content.splitlines()
        try:
            header = lines[0]
            ends, position = [], 0
            for column in columns:
                position = header.index(column, position) + len(column)
                ends.append(position)
            rows = []
            for line in lines[1:]:
                if not line.strip():
                    continue
                if all(token in ("...", "…") for token in line.split()) or len(line) > ends[-1]:
                    raise ValueError
                values = [line[start:end].strip() for start, end in zip([0, *ends[:-1]], ends)]
                # pandas restaurant tables retain a numeric row index.
                if description.startswith("Restaurants in "):
                    values[0] = re.sub(r"^\d+\s+", "", values[0])
                if not all(values):
                    raise ValueError
                rows.append(dict(zip(columns, values)))
            if not rows:
                raise ValueError
            tables[description] = rows
        except (ValueError, IndexError):
            issues.append(f"section {index}: unsupported/truncated table")
    return tables, issues, empty_sections


def check_grounding_v2(parsed: ParsedPlan, reference_text: str) -> dict:
    """Literal entity/city lookup and flight tuple checks, not a quality score.

    A single terminal period is diagnosed as noncanonical only if removing it
    yields an exact full entity/city match; neither plan nor export is changed.
    Duplicate names stay ambiguous, with all candidate records retained.
    """
    tables, issues, empty_sections = reference_tables_v2(reference_text)
    findings = []
    flights_by_number = {}
    if not parsed.valid:
        return {"status": "not_checked_invalid_format", "reference_issues": issues, "empty_sections": empty_sections, "items": [], "diagnostics": []}
    for day in parsed.plan:
        for field in ("transportation", "breakfast", "attraction", "lunch", "dinner", "accommodation"):
            value = day[field]
            if value == "-":
                findings.append({"day": day["days"], "field": field, "value": value,
                                 "status": "placeholder_not_verified"})
                continue
            values = value.split(";") if field == "attraction" else [value]
            for item in values:
                if not item:  # A trailing attraction separator has no entity.
                    continue
                candidates, status = [], "not_found_literal"
                if field == "transportation":
                    match = FLIGHT.fullmatch(item)
                    stripped_match = False
                    if match is None and item != item.strip():
                        match = FLIGHT.fullmatch(item.strip())
                        stripped_match = match is not None
                    if match is not None:
                        flights_by_number.setdefault(match["number"], set()).add(day["days"])
                    if match is None:
                        status = "unsupported_transportation"
                    else:
                        for name, rows in tables.items():
                            if name.startswith("Flight from "):
                                candidates.extend(row for row in rows if row["Flight Number"] == match["number"])
                        exact = [row for row in candidates if
                                 (row["OriginCityName"], row["DestCityName"], row["DepTime"], row["ArrTime"]) ==
                                 (match["origin"], match["destination"], match["departure"], match["arrival"])]
                        status = "exact_tuple_date_unverified" if len(exact) == 1 else "ambiguous" if exact else "flight_tuple_mismatch" if candidates else "not_found_literal"
                        if exact:
                            candidates = exact
                            if stripped_match:
                                status = "match_after_whitespace_strip"
                else:
                    prefix = ("Attractions in " if field == "attraction" else
                              "Accommodations in " if field == "accommodation" else "Restaurants in ")
                    name_key, city_key = ("NAME", "city") if field == "accommodation" else ("Name", "City")
                    pool = [row for name, rows in tables.items() if name.startswith(prefix) for row in rows]
                    candidates = [row for row in pool if item == f"{row[name_key]}, {row[city_key]}"]
                    if candidates:
                        status = "exact" if len(candidates) == 1 else "ambiguous"
                    elif item != item.strip() and any(item.strip() == f"{row[name_key]}, {row[city_key]}" for row in pool):
                        candidates = [row for row in pool if item.strip() == f"{row[name_key]}, {row[city_key]}"]
                        status = "match_after_whitespace_strip"
                    elif item.endswith("."):
                        candidates = [row for row in pool if item[:-1] == f"{row[name_key]}, {row[city_key]}"]
                        if candidates:
                            status = "noncanonical_terminal_period"
                findings.append({"day": day["days"], "field": field, "value": item,
                                 "status": status, "candidates": candidates})
    return {"status": "partial_reference_checks", "reference_issues": issues,
            "empty_sections": empty_sections, "items": findings,
            "diagnostics": [{"kind": "flight_reused_across_days", "flight_number": number, "days": sorted(days)}
                            for number, days in flights_by_number.items() if len(days) > 1]}
