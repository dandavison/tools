#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = ["pycookiecheat", "pytest"]
# ///

from __future__ import annotations

import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

SCRIPT_PATH = Path(__file__).parent.parent / "python" / "notion-push"

ISSUE_MARKDOWN = """---
number: 42
date: 2026-08-25
title: "Why: the thing broke"
---

# Why: the thing broke

*Issue by @dandavison on 2026-08-25T00:00:00Z*

body
"""


def load_module() -> ModuleType:
    loader = SourceFileLoader("notion_push", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def test_frontmatter_supplies_title_and_is_dropped_with_its_duplicate_heading() -> None:
    notion_push = cast(Any, load_module())
    title, body = notion_push.title_and_body(ISSUE_MARKDOWN, None)
    assert title == "Why: the thing broke"
    assert body.startswith("*Issue by @dandavison")
    assert "---" not in body
    assert "# Why" not in body


def test_first_heading_supplies_title() -> None:
    notion_push = cast(Any, load_module())
    title, body = notion_push.title_and_body("# Heading\n\nbody\n", None)
    assert (title, body) == ("Heading", "body\n")


def test_override_keeps_a_differing_heading() -> None:
    notion_push = cast(Any, load_module())
    title, body = notion_push.title_and_body("# Heading\n\nbody\n", "Override")
    assert (title, body) == ("Override", "# Heading\n\nbody\n")


def test_untitled_when_nothing_supplies_a_title() -> None:
    notion_push = cast(Any, load_module())
    assert notion_push.title_and_body("just prose\n", None) == (
        "Untitled",
        "just prose\n",
    )


def test_file_stem_flattens_path_separators_and_newlines() -> None:
    notion_push = cast(Any, load_module())
    assert notion_push.file_stem("a/b\nc") == "a b c"


def test_unwrap_paragraphs_keeps_the_indentation_of_nested_blocks() -> None:
    notion_push = cast(Any, load_module())
    md = (
        "- item\n"
        "    - nested item\n"
        "      wrapped\n"
        "\n"
        "    indented paragraph\n"
        "    wrapped\n"
    )
    assert notion_push.unwrap_paragraphs(md) == (
        "- item\n    - nested item wrapped\n\n    indented paragraph wrapped\n"
    )


def test_frontmatter_ignores_nested_lines() -> None:
    notion_push = cast(Any, load_module())
    md = '---\nnotion-url: u\nnotion-properties:\n  - "title: Not this"\n---\n\nbody\n'
    fields, body = notion_push.split_frontmatter(md)
    assert fields == {"notion-url": "u", "notion-properties": ""}
    assert body == "body\n"


def fake_d2_render(monkeypatch: Any, notion_push: Any) -> None:
    def run(cmd: list[Any], **kwargs: Any) -> Any:
        assert Path(cmd[0]).name == "d2-render"
        return notion_push.subprocess.CompletedProcess(cmd, 0, b"PNG", b"")

    monkeypatch.setattr(notion_push.subprocess, "run", run)


def test_d2_block_becomes_its_image_then_a_toggle_holding_its_source(
    monkeypatch: Any, tmp_path: Path
) -> None:
    notion_push = cast(Any, load_module())
    fake_d2_render(monkeypatch, notion_push)
    markers = notion_push.Markers("NONCE")
    md = "before\n\n```d2\na -> b\n```\n\nafter\n"
    out = markers.mark_media(markers.mark_details(md), tmp_path, True)
    assert [p.read_bytes() for p in markers.media] == [b"PNG"]
    positions = [
        out.index(f"{markers.media_prefix}0"),
        out.index(markers.open),
        out.index("d2 source"),
        out.index("```d2\na -> b\n```"),
        out.index(markers.close),
    ]
    assert positions == sorted(positions)
    assert out.startswith("before\n")
    assert out.rstrip().endswith("after")


def test_d2_block_inside_a_toggle_is_an_error(monkeypatch: Any, tmp_path: Path) -> None:
    notion_push = cast(Any, load_module())
    fake_d2_render(monkeypatch, notion_push)
    markers = notion_push.Markers("NONCE")
    md = "<details><summary>s</summary>\n\n```d2\na -> b\n```\n\n</details>\n"
    try:
        markers.mark_media(markers.mark_details(md), tmp_path, True)
    except SystemExit:
        return
    raise AssertionError("expected an error")


PULLED = (
    "---\nnotion-url: u\nnotion-updated: 2026-12-16T10:00:00Z\n"
    "notion-pulled: x\n---\n\n# T\n"
)


def test_a_page_unchanged_since_the_pull_can_be_pushed() -> None:
    notion_push = cast(Any, load_module())
    notion_push.check_unchanged_since_pull(PULLED, "2026-12-16T10:00:00Z")


def test_a_page_edited_on_notion_since_the_pull_is_refused() -> None:
    notion_push = cast(Any, load_module())
    with pytest.raises(SystemExit):
        notion_push.check_unchanged_since_pull(PULLED, "2026-12-16T11:00:00Z")


def test_a_file_without_a_pull_record_is_refused() -> None:
    notion_push = cast(Any, load_module())
    with pytest.raises(SystemExit):
        notion_push.check_unchanged_since_pull(
            "---\nnotion-url: u\n---\n\n# T\n", "2026-12-16T10:00:00Z"
        )


def test_a_push_records_the_page_as_pulled() -> None:
    # After a push the file is what Notion has, so notion-pull may overwrite it.
    notion_push = cast(Any, load_module())
    loader = SourceFileLoader("notion_pull", str(SCRIPT_PATH.with_name("notion-pull")))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    notion_pull = cast(Any, importlib.util.module_from_spec(spec))
    loader.exec_module(notion_pull)
    edited = PULLED + "\nedit\n"
    pushed = notion_push.with_pull_record(edited, "2026-12-16T12:00:00Z")
    assert "notion-updated: 2026-12-16T12:00:00Z\n" in pushed
    assert pushed == notion_pull.with_pull_record(edited, "2026-12-16T12:00:00Z")
