# Decisions

## 2026-12-28: router passwords may be stored, opt-in, in Windows Credential Manager
- The user must tick "Lembrar senha"; the default stays memory-only.
- Every entry is bound to the router MAC. An unknown or different MAC never receives the password,
  because the same private IP on another network is another device. This stops accidents, not a
  targeted attacker who spoofs the MAC.
- A password the router explicitly refuses (`AuthenticationRejected`) is deleted, so launches do not
  repeat failed logins. Timeouts and other errors keep it.
- Passwords still never go to files, logs, SQLite, exports or on-screen diagnostics.

## 2026-12-28: network discovery uses route, arp and ipconfig instead of PowerShell
- The `Get-Net*` cmdlets took 2 to 8 s on a busy computer and hit the 4 s limit, which hid mesh nodes.
- When a VPN also owns a default route, the private gateway wins, then the lowest metric.

## 2026-12-28: the interface is Portuguese (pt-BR) and renders partial discovery
- `MonitorService.on_progress` publishes identified routers before ports and latency are read.
- The login dialog opens even while a refresh runs; only the login request waits its turn.
- Text rules live in `ui/formatting.py` (no Qt), so they are testable without a window.
- Missing values say why ("Entre para ver", "Não informado pelo roteador"); zero is a real value.

## 2026-12-14: Fluent Windows 11 look with PySide6-Fluent-Widgets
- Chosen by the user. The library is GPLv3, which matters if the app is ever distributed.
