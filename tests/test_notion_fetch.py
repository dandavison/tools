#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = ["pycookiecheat", "pytest"]
# ///

from __future__ import annotations

import importlib.util
import io
import sys
import zipfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

SCRIPT_PATH = Path(__file__).parent.parent / "python" / "notion-fetch"
ROOT_ID = "00000000-0000-0000-0000-000000000001"
TOGGLE_ID = "00000000-0000-0000-0000-000000000002"
BLOCK_ID = "00000000-0000-0000-0000-000000000003"
DISCUSSION_ID = "00000000-0000-0000-0000-000000000004"
COMMENT_ID = "00000000-0000-0000-0000-000000000005"


def load_module() -> ModuleType:
    loader = SourceFileLoader("notion_fetch", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def record(value: dict[str, Any]) -> dict[str, Any]:
    return {"value": value}


def test_loads_comments_from_toggleable_descendant_chunks() -> None:
    notion_fetch = cast(Any, load_module())
    calls: list[tuple[str, dict[str, Any]]] = []

    root_response = {
        "recordMap": {
            "block": {
                ROOT_ID: record(
                    {"id": ROOT_ID, "content": [TOGGLE_ID], "space_id": "space"}
                ),
                TOGGLE_ID: record(
                    {
                        "id": TOGGLE_ID,
                        "parent_id": ROOT_ID,
                        "type": "sub_header",
                        "format": {"toggleable": True},
                        "content": [BLOCK_ID],
                        "space_id": "space",
                    }
                ),
                BLOCK_ID: record(
                    {"id": BLOCK_ID, "parent_id": TOGGLE_ID, "type": "text"}
                ),
            }
        },
        "cursor": {},
    }
    descendant_response = {
        "recordMap": {
            "discussion": {
                DISCUSSION_ID: record({"id": DISCUSSION_ID, "parent_id": BLOCK_ID})
            },
            "comment": {
                COMMENT_ID: record(
                    {
                        "id": COMMENT_ID,
                        "parent_id": DISCUSSION_ID,
                        "text": [["A descendant comment"]],
                    }
                )
            },
        }
    }

    def api_post(path: str, body: dict[str, Any], token: str) -> dict[str, Any]:
        calls.append((path, body))
        if path == "loadPageChunk":
            return root_response
        assert path == "loadCachedPageChunks"
        assert [request["page"]["id"] for request in body["requests"]] == [TOGGLE_ID]
        return descendant_response

    notion_fetch.api_post = api_post
    records = notion_fetch.load_page_records(ROOT_ID, "token")

    assert list(records["comment"]) == [COMMENT_ID]
    assert [path for path, _ in calls] == ["loadPageChunk", "loadCachedPageChunks"]


def test_multi_block_table_cells_are_folded_into_one_row() -> None:
    notion_fetch = cast(Any, load_module())
    md = "| A | B |\n| --- | --- |\n| first block\n\nsecond block | other |\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Page.md", md)

    rows = [
        line
        for line in notion_fetch.markdown_from_zip(buf.getvalue(), None).splitlines()
        if line.startswith("|")
    ]

    assert rows == [
        "| A | B |",
        "| --- | --- |",
        "| first block<br><br>second block | other |",
    ]


def task_output_response(key: str, output: dict[str, Any]) -> dict[str, Any]:
    return {
        "recordMap": {
            "task_output": {key: {"spaceId": "space", "value": {"value": output}}}
        }
    }


def test_poll_export_returns_url_from_task_output_record() -> None:
    notion_fetch = cast(Any, load_module())
    outputs = iter(
        [
            {"version": 1, "status": "waiting"},
            {
                "version": 4,
                "lifecycle": "success",
                "value": {"pagesExported": 1, "exportURL": "https://export.zip"},
            },
        ]
    )
    pointers: list[dict[str, Any]] = []

    def api_post(path: str, body: dict[str, Any], token: str) -> dict[str, Any]:
        assert path == "syncRecordValues"
        pointers.append(body["requests"][0]["pointer"])
        return task_output_response("key", next(outputs))

    notion_fetch.api_post = api_post
    notion_fetch.time.sleep = lambda s: None

    assert notion_fetch.poll_export("key", "space", "token", 60) == "https://export.zip"
    assert pointers[0] == {"table": "task_output", "id": "key", "spaceId": "space"}


def test_poll_export_dies_when_task_output_reports_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    notion_fetch = cast(Any, load_module())
    failed = {"version": 2, "status": "failed", "value": {"error": "boom"}}
    notion_fetch.api_post = lambda path, body, token: task_output_response(
        "key", failed
    )
    notion_fetch.time.sleep = lambda s: pytest.fail("polled a failed export")

    with pytest.raises(SystemExit):
        notion_fetch.poll_export("key", "space", "token", 60)

    assert "boom" in capsys.readouterr().err


def test_database_row_properties_move_into_frontmatter() -> None:
    notion_fetch = cast(Any, load_module())
    md = "# Title\n\nStatus: Not started\nCreated time : May 1, 2026 1:00 PM\n\nBody\n"
    assert notion_fetch.properties_to_frontmatter(md) == (
        "---\n"
        "notion-properties:\n"
        '  - "Status: Not started"\n'
        '  - "Created time : May 1, 2026 1:00 PM"\n'
        "---\n"
        "\n"
        "# Title\n"
        "\n"
        "Body\n"
    )


def test_toggle_headings_are_wrapped_in_details() -> None:
    notion_fetch = cast(Any, load_module())
    md = (
        "# Page\n\n"
        "## Plain\n\n"
        "plain body\n\n"
        "## Toggle\n\n"
        "toggle body\n\n"
        "### Inner\n\n"
        "![](Page/image.png)\n\n"
        "## Empty\n\n"
        "after\n"
    )
    toggles = [
        (2, "# Toggle\n\ntoggle body\n\n### Inner\n\n![](Toggle/image.png)"),
        (3, "# Inner\n\n![](Inner/image.png)"),
        (2, "# Empty"),
    ]
    assert notion_fetch.wrap_toggle_headings(md, toggles) == (
        "# Page\n\n"
        "## Plain\n\n"
        "plain body\n\n"
        "<details>\n<summary><h2>Toggle</h2></summary>\n\n"
        "toggle body\n\n"
        "<details>\n<summary><h3>Inner</h3></summary>\n\n"
        "![](Page/image.png)\n\n"
        "</details>\n\n"
        "</details>\n\n"
        "<details>\n<summary><h2>Empty</h2></summary>\n\n"
        "</details>\n\n"
        "after\n"
    )


def test_toggle_heading_with_inline_formatting_is_wrapped_in_details() -> None:
    # The page export keeps a heading's formatting, but the export of the toggle
    # heading block alone makes the heading the page title, which has none.
    notion_fetch = cast(Any, load_module())
    md = "# Page\n\n### **2. Create `stream`**\n\nbody\n"
    toggles = [(3, "# 2. Create stream\n\nbody")]
    assert notion_fetch.wrap_toggle_headings(md, toggles) == (
        "# Page\n\n"
        "<details>\n<summary><h3>**2. Create `stream`**</h3></summary>\n\n"
        "body\n\n"
        "</details>\n"
    )


def test_toggle_heading_whose_last_line_has_trailing_spaces_is_wrapped() -> None:
    # The page export can keep trailing spaces on the toggle's last line, which the
    # export of the toggle heading block alone doesn't have.
    notion_fetch = cast(Any, load_module())
    md = "# Page\n\n## Toggle\n\nbody \n        \n\n## Next\n"
    toggles = [(2, "# Toggle\n\nbody")]
    assert notion_fetch.wrap_toggle_headings(md, toggles) == (
        "# Page\n\n"
        "<details>\n<summary><h2>Toggle</h2></summary>\n\n"
        "body\n\n"
        "</details>\n        \n\n## Next\n"
    )


def test_toggle_heading_not_found_is_an_error() -> None:
    notion_fetch = cast(Any, load_module())
    with pytest.raises(SystemExit):
        notion_fetch.wrap_toggle_headings("# Page\n\n## Other\n", [(2, "# Toggle")])
