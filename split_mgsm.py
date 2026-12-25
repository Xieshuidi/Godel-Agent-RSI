"""The existing split is frozen. Importing this module never writes data."""


def main():
    raise SystemExit(
        "Existing split preserved. Use scripts/audit_data.py to audit it. "
        "A changed split requires a new, explicitly frozen research protocol."
    )


if __name__ == "__main__":
    main()
