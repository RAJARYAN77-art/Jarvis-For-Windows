# AI Tool & File Finder

JARVIS can resolve natural-language names without requiring the user to know the executable filename or path.

Examples:
- `find OBS studio`
- `find Chrome`
- `find tool OBS Studio`
- `find file report.pdf`
- `run OBS Studio`
- `launch OBS Studio`

Resolution order:
1. Exact path
2. Windows PATH
3. Known application aliases
4. Windows Start-menu registered applications
5. Common Program Files / LocalAppData application directories
6. Common user folders for files

The resolver returns the discovered path before launching an application.
