"""One-off production migration: `python -m sidekick.migrate` (never run on a request).

Reads ADMIN_DATABASE_URL (owner/admin role) and SIDEKICK_APP_DB_PASSWORD (alphanumeric, becomes the
sidekick_app role password). Prints applied migration names and the app role name only, no secrets.
"""
import os
import sys

from .db import APP_ROLE, migrate


def main() -> int:
    admin, pw = os.environ.get("ADMIN_DATABASE_URL", ""), os.environ.get("SIDEKICK_APP_DB_PASSWORD", "")
    if not admin or not pw:
        print("Isi ADMIN_DATABASE_URL dan SIDEKICK_APP_DB_PASSWORD di environment.", file=sys.stderr)
        return 2
    try:
        applied = migrate(admin, pw)
    except Exception as e:  # message can echo the URL: print the type only
        print(f"Migrasi gagal ({type(e).__name__}). Periksa URL admin, jaringan, dan kata sandi.", file=sys.stderr)
        return 1
    print("migrasi diterapkan:", applied or "tidak ada (sudah terbaru)")
    print(f"role aplikasi: {APP_ROLE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
