# Profiles

A **profile** is a saved sync configuration that pairs a source folder with a
target folder, an optional mapping preset, and optional content parsers.
Saving a profile means you never have to type paths or flags again — just
`mcru run <name>`.

---

## When to use profiles

- You sync the same source → target pair repeatedly.
- You want a short, memorable name for a long or complex sync command.
- You need to group multiple syncs into a suite for one-command execution.

---

## Quick start

```bash
# 1. Save a profile
mcru profile add myproject ./src ./dist

# 2. Run it any time
mcru run myproject

# 3. Preview without writing files
mcru run myproject --dry-run
```

---

## Profile schema

Profiles are stored in `~/.mcru/profiles.json`:

```json
{
  "profiles": [
    {
      "name": "myproject",
      "description": "Main mod recipe sync",
      "source": "./src",
      "target": "./dist",
      "parsers": [],
      "mapping": "mc-arch",
      "created_at": "2026-02-26T12:00:00"
    }
  ]
}
```

- `name` — unique identifier, used with `mcru run`.
- `description` — optional, shown in `mcru profile list`.
- `source` — path to the source folder.
- `target` — path to the target folder.
- `parsers` — list of content parser names applied before hashing (may be empty).
- `mapping` — mapping preset name, or `null` if none.
- `tags` — optional list of tags for organizing profiles (stored as lowercase; omitted if empty).
- `protected_files` — optional list of target-relative paths (forward slashes; no absolute paths or `..`) protected from removal and overwrite across any run whose final target equals, contains, or is inside this profile's resolved target (rebased automatically). Managed with `mcru profile set <name> --protect <path>` and `--unprotect <path>` (repeatable); preserved by `profile update`.
- `created_at` — set automatically; preserved across `profile update`.

---

## Managing profiles

### Add a profile
```bash
mcru profile add <name> <source> <target> [options]
```

| Flag | Description |
|------|-------------|
| `-p, --parser <name>` | Apply a content parser before hashing (repeatable) |
| `-d, --desc <text>` | Optional description |
| `--mapping <preset>` | Mapping preset name |
| `--tags <tags>` | Comma-separated tags for organizing this profile (optional) |

```bash
mcru profile add myproject ./src ./dist
mcru profile add recipes ./my-mod ./target-pack --mapping mc-arch
mcru profile add configs ~/dotfiles ~/.config --parser strip_bom --parser normalize_line_endings
mcru profile add fabric-mods ./src ./dist --tags fabric,priority-high
```

---

## Organizing Profiles with Tags

Tags help you organize and filter profiles by category, mod type, version, priority, or any other
logical grouping. Each profile can have any number of tags.

### Tag behavior

- **Free-form** — use any string as a tag (e.g., `fabric`, `forge`, `priority-high`, `1.20.1`).
- **Case-insensitive** — tags are automatically normalized to lowercase for comparisons.
- **Optional** — tags are only stored if explicitly set; a profile without tags takes no space in the JSON.

### Adding Tags to Profiles

Add tags when creating a profile with `--tags`:

```bash
mcru profile add fabric-recipes ./src ./dist --tags fabric,priority-high
mcru profile add forge-mod ./src ./dist --tags forge,mod-content
mcru profile add datapack ./src ./dist --tags vanilla,datapack-1.20.1
```

Use commas to separate multiple tags. Spaces around tags are trimmed automatically.

### Managing Tags with `profile set`

Add or remove tags without re-specifying the entire profile using `--add-tags` and `--remove-tags`:

```bash
# Add one or more tags
mcru profile set myproject --add-tags critical
mcru profile set myproject --add-tags fabric,priority-high

# Remove one or more tags
mcru profile set myproject --remove-tags old-tag
mcru profile set myproject --remove-tags fabric,priority-high

# Add and remove in one command
mcru profile set myproject --add-tags priority-high --remove-tags wip
```

### Filtering Profiles by Tag

Use `--filter-tag` with `profile list` to find profiles by their tags:

```bash
# Show all profiles with tag "fabric"
mcru profile list --filter-tag fabric

# Show profiles with tag "fabric" OR "forge" (OR logic between filter groups)
mcru profile list --filter-tag fabric --filter-tag forge
```

#### AND logic within a group

To require profiles to have **all** tags in a group, add `,+and` to the group:

```bash
# Show profiles that have BOTH "fabric" AND "priority-high"
mcru profile list --filter-tag fabric,priority-high,+and
```

#### Complex filtering

Combine OR and AND logic:

```bash
# Show profiles with ("fabric" AND "priority-high") OR "forge"
mcru profile list --filter-tag fabric,priority-high,+and --filter-tag forge
```

This filters for profiles that either:
- Have BOTH `fabric` AND `priority-high`, OR
- Have `forge`

### Future Tag Use

Tags will be used in the TUI to organize and filter profiles in a visual interface,
making it easier to navigate large profile collections.

---

### List all profiles
```bash
mcru profile list
```
Prints a table with name, source, target, parsers, mapping preset, and description
for every saved profile.

### Inspect a profile
```bash
mcru profile show <name>
```
Prints all details for the named profile, including the creation timestamp.

### Snapshot a profile's source/target state
```bash
mcru profile snapshot <name>
```
Prints a full folder/file tree for the profile's source and target locations,
followed by per-side totals and a comprehensive source-vs-target summary.

If the profile uses a mapping preset, snapshot is scoped to mapping roots only:

- Source scan uses resolved `source_roots`
- Target scan uses mapped `target_roots`

This makes the snapshot reflect exactly where mapped sync logic will look.

### Delete a profile
```bash
mcru profile remove <name>
```
Removes the profile from `profiles.json`. Any suites that reference it will flag
the missing profile when inspected or run.

### Update a profile
```bash
mcru profile update <name> <source> <target> [options]
```
Overwrites the saved profile with new values (same options as `add`).
The `created_at` timestamp is preserved.

```bash
mcru profile update myproject ./new-src ./new-dist --mapping mc-arch
```

### Update specific profile fields
```bash
mcru profile set <name> [options]
```
Update individual profile fields without re-specifying the entire configuration.
Only the fields you provide are changed; all other profile settings are preserved.

| Flag | Description |
|------|-------------|
| `-d, --description <text>` | Update profile description |
| `--mapping <preset>` | Change mapping preset |
| `--parser <name>` | Replace parser list (repeatable; leaves empty if none specified) |
| `--target-changelog <on\|off>` | Enable or disable target changelog |
| `--source <path>` | Update source folder path |
| `--target <path>` | Update target folder path |

```bash
# Change only the mapping preset
mcru profile set myproject --mapping mc-arch-recipes-split

# Add/change parsers without touching paths
mcru profile set myproject --parser strip_bom --parser normalize_line_endings

# Toggle target changelog
mcru profile set myproject --target-changelog on

# Update description
mcru profile set myproject -d "Updated mon sync for 1.20.1"

# Fix a path without losing other settings
mcru profile set myproject --source /correct/path

# Combine multiple updates
mcru profile set myproject --mapping mc-arch --parser normalize_line_endings --target-changelog on
```

---

## Running a profile

```bash
mcru run myproject            # live run
mcru run myproject --dry-run  # preview — no files written
mcru run myproject --no-report  # skip saving the report file
```

### One-off overrides

Pass `--source`, `--target`, or `--mapping` to override saved values for a
single run without modifying the profile:

```bash
mcru run myproject --target /other/path
mcru run myproject --mapping mc-arch-recipes-split
```

---

## Report format

After a profile run, a `.txt` file is saved to `~/.mcru/reports/` with the
filename pattern `<profile-name>_YYYYMMDD_HHMMSS.txt`.

```
mcru Report
============================================================
Profile  : myproject
Date     : 2026-02-28T12:00:00
Mode     : LIVE
Source   : /path/to/src
Target   : /path/to/dist
Parsers  : none
Mapping  : mc-arch
============================================================

Added (2):
  + data/mymod/recipes/foo.json
  + data/mymod/recipes/bar.json

Updated (1):
  ~ data/mymod/recipes/baz.json

Removed (0):
  (none)

Unchanged (14):
  ...
```

Pass `--no-report` to skip saving the file. Quick runs (`mcru quick`) never
save a report file.

See [reports.md](reports.md) for full details on browsing and managing saved reports.

---

## Tips

- **Use `--dry-run` first** — always safe to preview before a live run,
  especially when changing a mapping preset.
- **Group related profiles** — if you sync several mods together, add them to
  a [suite](suites.md) and run everything with one command.
- **Parsers are ordered** — when specifying multiple `--parser` flags, they are
  applied in the order given before hashing.
- **Paths are stored as-is** — relative paths are relative to the working
  directory at run time, not at profile creation time. Use absolute paths for
  portability.
