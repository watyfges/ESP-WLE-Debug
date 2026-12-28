"""PyInstaller / source entry point for the ESP-WLE Python desktop client."""

from wle_client.__main__ import main


if __name__ == "__main__":
    raise SystemExit(main())
