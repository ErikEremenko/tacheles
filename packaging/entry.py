"""Entry point for the self-contained Windows build (PyInstaller; .github/workflows/windows.yml)."""

from tacheles.cli import main

raise SystemExit(main())
