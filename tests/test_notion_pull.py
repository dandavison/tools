#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.12"
# dependencies = ["pytest"]
# ///

from __future__ import annotations

import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any, cast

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
