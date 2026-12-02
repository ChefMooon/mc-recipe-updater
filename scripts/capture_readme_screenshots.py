"""Capture synthetic mcru CLI help, CLI preview and default-theme TUI profiles.

Run: python scripts/capture_readme_screenshots.py
Outputs: docs/images/{cli-help,cli-sync-preview,tui-profiles}.svg.
Edit capture_demo() below to change the fixtures, commands and pilot navigation.
No new dependencies: uses Click, Rich and Textual already shipped with mcru.
Application data and fixtures are temporary; only final SVGs enter the repository.
Paths and timestamps are redacted before layout; SVG text is not altered.
Whitespace-only SVG template lines are trimmed separately as formatting cleanup.
"""

import asyncio
from contextlib import contextmanager
import io
import os
from pathlib import Path
import re
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True


@contextmanager
def chdir(directory: Path):
    """Temporarily change directory, including on supported Python 3.10."""
    previous = Path.cwd()
    try:
        os.chdir(directory)
        yield
    finally:
        os.chdir(previous)


def assert_temporary(path: Path) -> None:
    """Refuse application data outside the operating system temporary directory."""
    if not path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        raise RuntimeError(f"Unsafe capture data location: {path}")


def cli_svg(command, args: list[str], title: str) -> str:
    """Invoke the real Click command and render its ANSI output with Rich."""
    from click.testing import CliRunner
    from rich.console import Console
    from rich.text import Text

    result = CliRunner().invoke(command, args, color=True, terminal_width=100,
                                prog_name="mcru")
    if result.exit_code:
        raise RuntimeError(result.output) from result.exception
    output = re.sub(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", "", result.output)
    console = Console(record=True, width=100, force_terminal=True,
                      color_system="truecolor", file=io.StringIO())
    console.print(Text.from_ansi(f"$ {title}\n{output}"), end="")
    return console.export_svg(title=title, unique_id=title.replace(" ", "-"))


async def capture_demo(home: Path) -> dict[str, str]:
    """The single place to edit the synthetic scenario and captured navigation."""
    # Path.home is patched BEFORE importing any application module: all constants,
    # including backups/reports, bind to the temporary home, never the user's home.
    import config
    import backup
    import reporter
    import cli
    from tui.app import MCRecipeApp
    import tui.screens.profiles as profiles_screen

    for path in (config.CONFIG_DIR, config.CONFIG_FILE, config.SUITES_FILE,
                 config.DEFAULT_MAPPING_FILE, config.GLOBAL_CONFIG_FILE,
                 config.REPORTS_DIR, backup.BACKUPS_DIR, backup.BACKUPS_REGISTRY,
                 reporter.REPORTS_DIR):
        assert_temporary(path)
        if not path.resolve().is_relative_to(home.resolve()):
            raise RuntimeError(f"Data location escaped capture home: {path}")

    for folder in ("source", "target"):
        Path(folder).mkdir()
    fixtures = {
        "source/oak_table.json": '{"ingredient": "oak_planks", "count": 4}\n',
        "source/stone_steps.json": '{"ingredient": "stone", "count": 6}\n',
        "source/torch.json": '{"ingredient": "coal", "count": 4}\n',
        "target/oak_table.json": '{"ingredient": "oak_planks", "count": 2}\n',
        "target/torch.json": '{"ingredient": "coal", "count": 4}\n',
        "target/old_recipe.json": '{"obsolete": true}\n',
    }
    for name, content in fixtures.items():
        Path(name).write_text(content, encoding="utf-8")
    manager = config.ConfigManager()
    for name, description in (
        ("recipe-pack", "Crafting recipes for a sample pack"),
        ("quest-book", "Adventure quest definitions"),
        ("loot-tables", "Sample rewards and drop tables"),
        ("world-structures", "Generated structure templates"),
    ):
        manager.add_profile(name, "source", "target", ["normalize_line_endings"],
                            description=description)

    images = {
        "cli-help.svg": cli_svg(cli.cli, ["--help"], "mcru --help"),
        "cli-sync-preview.svg": cli_svg(cli.cli,
            ["quick", "source", "target", "--dry-run"],
            "mcru quick source target --dry-run"),
    }

    # Redact presentation data BEFORE Textual lays it out. Relative paths still
    # point at the actual temporary fixtures; the saved profiles retain full paths.
    original_detail = profiles_screen.ProfileDetail.update_detail

    def safe_detail(panel, profile):
        if profile:
            profile = dict(profile)
            for key in ("source", "target"):
                profile[key] = str(Path(profile[key]).relative_to(home))
            profile["created_at"] = "synthetic demo"
        original_detail(panel, profile)

    app = MCRecipeApp()
    app.title = "mcru - synthetic profiles"
    with patch.object(profiles_screen.ProfileDetail, "update_detail", safe_detail):
        async with app.run_test(size=(110, 22)) as pilot:
            await pilot.pause()
            await pilot.press(*"profile", "enter")
            await pilot.pause()
            await pilot.wait_for_scheduled_animations()
            await pilot.pause()
            assert len(app.screen._profiles) == 4
            images["tui-profiles.svg"] = app.export_screenshot(
                title="mcru profiles", simplify=True)
    # Preview must not modify either source or target.
    assert {name: Path(name).read_text(encoding="utf-8") for name in fixtures} == fixtures
    assert sorted(p.name for p in Path("target").iterdir()) == [
        "oak_table.json", "old_recipe.json", "torch.json"]
    for svg in images.values():
        if str(home) in svg or re.search(r"\d{4}-\d{2}-\d{2}", svg):
            raise RuntimeError("Capture leaked a temporary path or timestamp")
    return images


def main() -> None:
    """Isolate the application, clean up, then write only the final SVG images."""
    with tempfile.TemporaryDirectory(prefix="mcru-capture-") as directory:
        home = Path(directory)
        assert_temporary(home)
        with chdir(home), patch.object(Path, "home", return_value=home), \
                patch.dict("os.environ", {"MCRU_MAPPING_FILE": str(home / ".mcru/mapping-presets.json")}):
            images = asyncio.run(capture_demo(home))
    output = ROOT / "docs" / "images"
    output.mkdir(parents=True, exist_ok=True)
    for name, svg in images.items():
        # Formatting only: keep template blank lines but remove their whitespace.
        # This does not change SVG text nodes, colors, layout or redaction.
        svg = "\n".join("" if not line.strip() else line
                        for line in svg.split("\n"))
        if len(svg.encode("utf-8")) > 300_000:
            raise RuntimeError(f"Oversized capture: {name}")
        (output / name).write_text(svg, encoding="utf-8")
        print(f"{name}: {len(svg.encode('utf-8')):,} bytes")


if __name__ == "__main__":
    main()
