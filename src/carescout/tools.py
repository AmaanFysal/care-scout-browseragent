"""The action schema the model can call. Every tool is strict (schema-validated)."""

from typing import Any

RATINGS = ["Outstanding", "Good", "Requires improvement", "Inadequate", "Not rated"]

BROWSER_ACTIONS = {"navigate", "click", "type", "select", "scroll", "back"}


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


REF = {
    "type": "integer",
    "description": "The [ref] number of an element in the latest observation.",
}

TOOLS: list[dict[str, Any]] = [
    _tool("navigate", "Load a URL on www.cqc.org.uk.", {"url": {"type": "string"}}),
    _tool("click", "Click an element.", {"ref": REF}),
    _tool(
        "type",
        "Replace the text in a text field. Set submit to true to press Enter afterwards.",
        {"ref": REF, "text": {"type": "string"}, "submit": {"type": "boolean"}},
    ),
    _tool(
        "select",
        "Choose an option in a dropdown, by its visible label.",
        {"ref": REF, "option": {"type": "string"}},
    ),
    _tool(
        "scroll",
        "Scroll the page.",
        {"direction": {"type": "string", "enum": ["up", "down"]}},
    ),
    _tool("back", "Go back to the previous page.", {}),
    _tool(
        "extract",
        "Record one care home that you have checked meets every criterion in the goal. "
        "Only use values you read on the CQC pages. Dates are YYYY-MM-DD.",
        {
            "name": {"type": "string"},
            "address": {"type": "string"},
            "overall_rating": {"type": "string", "enum": RATINGS},
            "report_published": {
                "type": ["string", "null"],
                "description": "The 'Report published' date on the profile page, as YYYY-MM-DD.",
            },
            "distance_miles": {
                "type": ["number", "null"],
                "description": "The distance shown in the search results.",
            },
            "profile_url": {"type": "string", "description": "The /location/... profile URL."},
        },
    ),
    _tool(
        "skip",
        "Log a candidate care home that fails the criteria, with the reason.",
        {
            "name": {"type": "string"},
            "profile_url": {"type": ["string", "null"]},
            "reason": {"type": "string"},
        },
    ),
    _tool(
        "done",
        "Finish the task. Use status 'complete' when the goal is met, otherwise "
        "'incomplete' with the reason.",
        {
            "status": {"type": "string", "enum": ["complete", "incomplete"]},
            "reason": {"type": "string"},
        },
    ),
]
