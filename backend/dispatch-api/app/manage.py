"""Create and remove logins.

python -m app.manage add-staff <name>
python -m app.manage add-driver <name> <vehicle-number>
python -m app.manage remove <name>
"""

from __future__ import annotations

import asyncio
import getpass
import sys

from app.auth import hash_password
from app.config import Settings
from app.services.repository import build_repository


async def main(args: list[str]) -> None:
    command = args[0] if args else ""
    if command not in {"add-staff", "add-driver", "remove"} or len(args) != (3 if command == "add-driver" else 2):
        raise SystemExit(__doc__)
    repo = await build_repository(Settings.from_env().database_url)
    try:
        name = args[1].strip().lower()
        if command == "remove":
            await repo.delete_user(name)
            print(f"Removed {name}")
            return
        ambulance_id = None
        if command == "add-driver":
            match = [a for a in await repo.list_ambulances() if a.vehicle_number == args[2]]
            if not match:
                raise SystemExit(f"No ambulance with number {args[2]}")
            ambulance_id = match[0].id
        password = getpass.getpass("Password (10 characters or more): ")
        if len(password) < 10 or password != getpass.getpass("Again: "):
            raise SystemExit("Too short, or the two entries differ")
        await repo.save_user(name, hash_password(password), "driver" if ambulance_id else "staff", ambulance_id)
        print(f"Saved {name}")
    finally:
        await repo.aclose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
