"""Entry point for the self-contained builds.

Used by both PyInstaller workflows: .github/workflows/windows.yml and macos.yml.
"""

from tacheles.cli import main

raise SystemExit(main())
