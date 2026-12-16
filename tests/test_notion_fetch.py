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
    none: frozenset[str] = frozenset()
    toggles = [
        notion_fetch.exported_toggle(
            "t",
            2,
            "# Toggle\n\ntoggle body\n\n### Inner\n\n![](Toggle/image.png)",
            none,
        ),
        notion_fetch.exported_toggle(
            "i", 3, "# Inner\n\n![](Inner/image.png)", frozenset({"t"})
        ),
        notion_fetch.exported_toggle("e", 2, "# Empty", none),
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
    toggles = [
        notion_fetch.exported_toggle("t", 3, "# 2. Create stream\n\nbody", frozenset())
    ]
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
    toggles = [notion_fetch.exported_toggle("t", 2, "# Toggle\n\nbody", frozenset())]
    assert notion_fetch.wrap_toggle_headings(md, toggles) == (
        "# Page\n\n"
        "<details>\n<summary><h2>Toggle</h2></summary>\n\n"
        "body\n\n"
        "</details>\n        \n\n## Next\n"
    )


def test_toggle_heading_not_found_is_an_error() -> None:
    notion_fetch = cast(Any, load_module())
    with pytest.raises(SystemExit):
        notion_fetch.wrap_toggle_headings(
            "# Page\n\n## Other\n",
            [notion_fetch.exported_toggle("t", 2, "# Toggle", frozenset())],
        )


PAGE_MD = (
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
PAGE_WITH_TOGGLES_WRAPPED = (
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


def block(
    bid: str, kind: str, title: str, parent: str, content: list[str], toggle: bool
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": bid,
        "type": kind,
        "parent_id": parent,
        "parent_table": "block",
        "space_id": "space",
        "properties": {"title": [[title]]},
        "content": content,
    }
    if toggle:
        value["format"] = {"toggleable": True}
    return value


def page_blocks(after: dict[str, Any]) -> dict[str, Any]:
    """The blocks of PAGE_MD: a plain heading, a toggle heading holding a paragraph and a
    toggle heading holding an image, and an empty toggle heading, then `after`."""
    root = "root"
    return {
        root: block(
            root, "page", "Page", "space", ["h", "p", "t", "e", after["id"]], False
        ),
        "h": block("h", "sub_header", "Plain", root, [], False),
        "p": block("p", "text", "plain body", root, [], False),
        "t": block("t", "sub_header", "Toggle", root, ["tp", "i"], True),
        "tp": block("tp", "text", "toggle body", "t", [], False),
        "i": block("i", "sub_sub_header", "Inner", "t", ["img"], True),
        "img": block("img", "image", "", "i", [], False),
        "e": block("e", "sub_header", "Empty", root, [], True),
        after["id"]: after,
    }


TOGGLE_EXPORTS = {
    "t": "# Toggle\n\ntoggle body\n\n### Inner\n\n![](Toggle/image.png)",
    "i": "# Inner\n\n![](Inner/image.png)",
    "e": "# Empty",
}


def zip_of(md: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Page.md", md)
    return buf.getvalue()


def fetch_page(
    blocks: dict[str, Any],
    page_md: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exports: dict[str, str] = TOGGLE_EXPORTS,
) -> tuple[str, list[str]]:
    """Run notion-fetch on a page with these blocks, whose export is `page_md`, and
    return its output and the IDs of the blocks it exported."""
    notion_fetch = cast(Any, load_module())
    exported: list[str] = []

    def export_zip(
        block_id: str, space_id: str, cookies: Any, recursive: bool, timeout: int
    ) -> bytes:
        exported.append(block_id)
        return zip_of(page_md if block_id == "root" else exports[block_id])

    notion_fetch.notion_cookies = lambda profile: {"token_v2": "token"}
    notion_fetch.extract_block_id = lambda url: "root"
    notion_fetch.block_space_id = lambda block_id, token: "space"
    notion_fetch.load_page_records = lambda page_id, token: {"block": blocks}
    notion_fetch.export_zip = export_zip
    monkeypatch.setattr(sys, "argv", ["notion-fetch", "url", "--no-comments"])

    assert notion_fetch.main() == 0
    return capsys.readouterr().out, exported


def test_toggle_headings_followed_by_a_heading_are_not_exported_on_their_own(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    after = block("a", "sub_header", "After", "root", [], False)
    md = PAGE_MD.replace("after\n", "## After\n")
    out, exported = fetch_page(page_blocks(after), md, monkeypatch, capsys)
    assert out == PAGE_WITH_TOGGLES_WRAPPED.replace("after\n", "## After\n")
    assert exported == ["root"]


def test_toggle_headings_followed_by_a_level_4_heading_are_not_exported_on_their_own(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    after = block("a", "header_4", "After", "root", [], False)
    blocks = page_blocks(after)
    blocks["e"]["content"] = ["ep"]
    blocks["ep"] = block("ep", "text", "empty body", "e", [], False)
    md = PAGE_MD.replace("## Empty\n\n", "## Empty\n\nempty body\n\n").replace(
        "after\n", "#### After\n"
    )
    out, exported = fetch_page(blocks, md, monkeypatch, capsys)
    assert out == PAGE_WITH_TOGGLES_WRAPPED.replace(
        "<h2>Empty</h2></summary>\n\n", "<h2>Empty</h2></summary>\n\nempty body\n\n"
    ).replace("after\n", "#### After\n")
    assert exported == ["root"]


def test_toggle_heading_at_the_end_of_the_page_is_not_exported_on_its_own(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    after = block("a", "sub_header", "Last", "root", ["ap"], True)
    blocks = page_blocks(after)
    blocks["ap"] = block("ap", "text", "last body", "a", [], False)
    md = PAGE_MD.replace("after\n", "## Last\n\nlast body  \n")
    exports = TOGGLE_EXPORTS | {"a": "# Last\n\nlast body"}
    out, exported = fetch_page(blocks, md, monkeypatch, capsys, exports)
    assert out == PAGE_WITH_TOGGLES_WRAPPED.replace(
        "after\n",
        "<details>\n<summary><h2>Last</h2></summary>\n\nlast body\n\n</details>\n",
    )
    assert exported == ["root"]


def test_toggle_heading_followed_by_a_paragraph_is_exported_on_its_own(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The Markdown of a paragraph can't be found reliably from its block, so the end
    # of the children of Empty, which is followed by one, is found from its export.
    blocks = page_blocks(block("a", "text", "after", "root", [], False))
    blocks["e"]["content"] = ["ep"]
    blocks["ep"] = block("ep", "text", "empty body", "e", [], False)
    md = PAGE_MD.replace("## Empty\n\n", "## Empty\n\nempty body\n\n")
    exports = TOGGLE_EXPORTS | {"e": "# Empty\n\nempty body"}
    out, exported = fetch_page(blocks, md, monkeypatch, capsys, exports)
    assert out == PAGE_WITH_TOGGLES_WRAPPED.replace(
        "<h2>Empty</h2></summary>\n\n", "<h2>Empty</h2></summary>\n\nempty body\n\n"
    )
    assert sorted(exported) == ["e", "root"]


def test_toggle_heading_whose_children_have_the_next_heading_is_exported_on_its_own(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Toggle's and Inner's children end before the "## Empty" heading of the Empty
    # toggle heading, but Inner's children also have an "## Empty" heading, so the end
    # of their children is found from their exports.
    blocks = page_blocks(block("a", "sub_header", "After", "root", [], False))
    blocks["i"]["content"] = ["img", "c"]
    blocks["c"] = block("c", "sub_header", "Empty", "i", [], False)
    md = PAGE_MD.replace("## Empty", "## Empty\n\n## Empty").replace(
        "after\n", "## After\n"
    )
    exports = {
        "t": "# Toggle\n\ntoggle body\n\n### Inner\n\n![](Toggle/image.png)\n\n## Empty",
        "i": "# Inner\n\n![](Inner/image.png)\n\n## Empty",
        "e": "# Empty",
    }
    out, exported = fetch_page(blocks, md, monkeypatch, capsys, exports)
    assert out == PAGE_WITH_TOGGLES_WRAPPED.replace(
        "![](Page/image.png)\n\n", "![](Page/image.png)\n\n## Empty\n\n"
    ).replace("after\n", "## After\n")
    assert sorted(exported) == ["i", "root", "t"]


def test_toggle_heading_is_found_when_link_targets_contain_parentheses() -> None:
    notion_fetch = cast(Any, load_module())
    md = "## Toggle\n\n![](Page%20(R)/d.png)\n\nafter\n"
    toggles = [
        notion_fetch.exported_toggle(
            "t", 2, "# Toggle\n\n![](Untitled%201/d.png)", frozenset()
        )
    ]
    assert notion_fetch.wrap_toggle_headings(md, toggles) == (
        "<details>\n<summary><h2>Toggle</h2></summary>\n\n"
        "![](Page%20(R)/d.png)\n\n"
        "</details>\n\n"
        "after\n"
    )


def test_media_is_extracted_when_its_path_contains_parentheses(tmp_path: Path) -> None:
    notion_fetch = cast(Any, load_module())
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Page (R).md", "![](Page%20(R)/d.png)\n")
        zf.writestr("Page (R)/d.png", b"png")

    md = notion_fetch.markdown_from_zip(buf.getvalue(), tmp_path / "media")

    assert md == f"![]({(tmp_path / 'media' / 'd.png').as_posix()})\n"
    assert (tmp_path / "media" / "d.png").read_bytes() == b"png"
