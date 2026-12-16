#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest"]
# ///

from __future__ import annotations

import importlib.util
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

SCRIPT_PATH = Path(__file__).parent.parent / "python" / "notion-pull"


def load_module() -> ModuleType:
    loader = SourceFileLoader("notion_pull", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def test_url_is_added_to_frontmatter() -> None:
    notion_pull = cast(Any, load_module())
    assert notion_pull.with_notion_url("# T\n", "u") == (
        "---\nnotion-url: u\n---\n\n# T\n"
    )


def test_url_is_merged_into_existing_frontmatter() -> None:
    notion_pull = cast(Any, load_module())
    md = '---\nnotion-properties:\n  - "Status: Done"\n---\n\n# T\n'
    assert notion_pull.with_notion_url(md, "u") == (
        '---\nnotion-url: u\nnotion-properties:\n  - "Status: Done"\n---\n\n# T\n'
    )


# How notion-fetch exports an image that notion-push uploaded, followed by the
# "d2 source" toggle that notion-push put under it.
EXPORTED = (
    "before\n"
    "\n"
    "![](Notes%20(Redis)/diagram-1.png)\n"
    "\n"
    "- d2 source\n"
    "    \n"
    "    ```\n"
    '    a -> b: "x\\ny"\n'
    "\n"
    "    c: {\n"
    "      d\n"
    "    }\n"
    "    ```\n"
    "    \n"
    "\n"
    "after\n"
)


def test_image_with_d2_source_toggle_becomes_a_d2_block() -> None:
    notion_pull = cast(Any, load_module())
    md, links = notion_pull.d2_blocks_from_images(EXPORTED)
    assert md == ('before\n\n```d2\na -> b: "x\\ny"\n\nc: {\n  d\n}\n```\n\nafter\n')
    assert links == ["Notes%20(Redis)/diagram-1.png"]


def test_image_without_d2_source_toggle_is_kept() -> None:
    notion_pull = cast(Any, load_module())
    md = "![](notes/photo.png)\n\n- a list item\n"
    assert notion_pull.d2_blocks_from_images(md) == (md, [])


def test_images_of_d2_blocks_are_removed_from_the_media_dir(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    media = tmp_path / "notes"
    media.mkdir()
    (media / "diagram 1.png").write_bytes(b"PNG")
    (media / "photo.png").write_bytes(b"PNG")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"PNG")
    notion_pull.remove_images(tmp_path, media, ["notes/diagram%201.png", "outside.png"])
    assert sorted(p.name for p in media.iterdir()) == ["photo.png"]
    assert outside.exists()


def test_a_d2_block_inside_a_toggle_is_refused() -> None:
    # notion-push refuses a d2 block inside a toggle, so notion-pull must not write one.
    notion_pull = cast(Any, load_module())
    md = (
        "<details>\n<summary><h2>Rejected option</h2></summary>\n\n"
        "```d2\na -> b\n```\n\n</details>\n"
    )
    with pytest.raises(SystemExit):
        notion_pull.check_pushable(md)


def test_a_d2_block_outside_a_toggle_is_allowed() -> None:
    notion_pull = cast(Any, load_module())
    md = (
        "<details>\n<summary>Notes</summary>\n\ntext\n\n</details>\n\n"
        "```d2\na -> b\n```\n"
    )
    notion_pull.check_pushable(md)


PULLED = "---\nnotion-url: u\n---\n\n# T\n\nbody\n"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def test_a_pull_records_when_the_page_was_last_edited() -> None:
    notion_pull = cast(Any, load_module())
    text = notion_pull.with_pull_record(PULLED, "2026-12-16T10:00:00Z")
    assert text.startswith(
        "---\nnotion-url: u\nnotion-updated: 2026-12-16T10:00:00Z\nnotion-pulled: "
    )


def test_a_new_file_can_be_written(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    notion_pull.check_overwritable(tmp_path / "page.md")


def test_a_file_as_pulled_can_be_overwritten(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    file = tmp_path / "page.md"
    file.write_text(notion_pull.with_pull_record(PULLED, "2026-12-16T10:00:00Z"))
    notion_pull.check_overwritable(file)


def test_a_file_edited_since_its_pull_is_refused_outside_git(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    file = tmp_path / "page.md"
    text = notion_pull.with_pull_record(PULLED, "2026-12-16T10:00:00Z")
    file.write_text(text + "edit\n")
    with pytest.raises(SystemExit):
        notion_pull.check_overwritable(file)


def test_a_file_never_pulled_is_refused_outside_git(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    file = tmp_path / "page.md"
    file.write_text(PULLED)
    with pytest.raises(SystemExit):
        notion_pull.check_overwritable(file)


def test_an_edited_file_that_git_has_committed_can_be_overwritten(
    tmp_path: Path,
) -> None:
    notion_pull = cast(Any, load_module())
    file = tmp_path / "page.md"
    file.write_text(PULLED + "edit\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "page.md")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m")
    notion_pull.check_overwritable(file)


def test_an_edit_that_git_has_not_committed_is_refused(tmp_path: Path) -> None:
    notion_pull = cast(Any, load_module())
    file = tmp_path / "page.md"
    file.write_text(PULLED)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "page.md")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m")
    file.write_text(PULLED + "edit\n")
    with pytest.raises(SystemExit):
        notion_pull.check_overwritable(file)
