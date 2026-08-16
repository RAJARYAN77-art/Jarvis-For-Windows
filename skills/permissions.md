# permissions

JARVIS uses capability-based permissions.

Capabilities:
- browser
- apps
- files_read
- files_write
- files_delete
- terminal
- screen
- keyboard
- mouse
- voice
- clipboard
- web_search

Each privileged request displays an Allow / Deny dialog. The user may optionally remember an Allow decision for that capability. Permissions are stored in permissions.json and can be reset from the HUD.
