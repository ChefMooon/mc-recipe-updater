# Vision

<!-- vision: author-approved 2026-12-02 -->

`mc-recipe-updater` exists to make it practical to bring a target folder into alignment with an authoritative source.
It serves people maintaining related sets of local files who need to understand and control changes to their target folders.
It owns the comparison and one-way synchronization of those folders.

## Source authority

The source defines the intended content for a sync.
The target is brought into alignment with the source under the user's chosen mapping and protection rules.
The tool does not copy target changes back to the source.

## Control before change

Users can preview the effects of a sync before applying it.
Users can configure how source files are compared and routed to the target.
Saved configuration remains under the user's control.
Runs can be started interactively or automated, including through external schedulers.

## Protect data and expose outcomes

The tool validates sync roots before operating on them.
It provides ways to recover from unwanted changes and attempts to roll back failed sync operations.
It reports incomplete runs, failures and recovery problems rather than presenting them as success.

## Terminal workflows

Core sync capabilities are available through both scriptable commands and an interactive terminal interface.
Both interfaces respect the same source authority and synchronization rules.

## Scope

The project synchronizes local filesystem folders.
It compares file content generically rather than interpreting application-specific meaning.
It is not a two-way merge tool or a remote storage synchronization service.

A change aligns when it makes local one-way folder synchronization more understandable, controllable or reliable while preserving access through both interfaces.
A change should be resisted when it obscures destructive effects, hides failures, interprets domain-specific content or turns the target into a competing source of truth.
