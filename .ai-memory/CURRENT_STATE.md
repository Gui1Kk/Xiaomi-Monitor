# Current state: 2026-12-28

Owner of this round: Claude Code (Opus 5.6). The user authorized commits, pull requests and merges.

## Git
- Pull request #2 (automatic login, metrics of firmware 1.0.87) is merged into `main`.
- Branch `feat/ui-redesign-ptbr` holds the redesign, the faster discovery and the review fixes.

## What changed
- Portuguese interface: status tiles, clickable mesh map, one card per router, details, devices,
  history, thermal test, diagnostics and settings.
- The login dialog opens at once, even while a refresh runs.
- Discovery uses `route`, `arp` and `ipconfig`; routers are shown before ports and latency are read.
- Opt-in saved passwords in Windows Credential Manager, bound to the router MAC. The MAC is checked
  in the ARP table again before every login and session renewal.
- Router names are always plain text.
- Decisions: `DECISIONS.md`. History: `TASK_HISTORY.md`.

## Evidence (2026-12-28)
- 125 tests pass; `ruff check .` is clean.
- Live read-only run: both routers shown in 2.0 s and complete in 4.1 s (13.7 s before).
  RD15 `192.168.31.1` is MAIN with firmware 1.0.111; RD18 `192.168.31.238` is NODE, wired, 1.0.87.
- Three internal reviews by separate Claude agents. Every P1 and P2 was fixed. The fixes made after
  the third review have tests but no further independent review.

## Not done
- Real login on the routers. It needs the user's password, which agents must never type.
  Authenticated values (CPU, memory, traffic, devices) are only proven with simulated answers, and
  the main router's firmware changed to 1.0.111 since the mapping was made.
- Codex review and the AntiGravity audit of this round.
- The mesh map has no keyboard control; the "Detalhes" button of each card does the same.
