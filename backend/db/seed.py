"""Create the main admin account and dev player.

Edit this file when account setup changes; copy its seed pattern for another startup seed step.
"""

from __future__ import annotations

import sqlite3
import aiosqlite

from backend.auth.passwords import hash_password, verify_password
from backend.config import Settings
from backend.db.progression import initialize_promoted_admin
from backend.db.question_pack import PACK_V1, _install_new_prompts
from backend.db.users import create_user_if_missing, get_user_by_username, set_user_password_and_admin, user_exists

ADMIN_USERNAME = "admin"
PACK_V5 = PACK_V1.with_name("question_bank_v5.txt")


async def ensure_admin(db: aiosqlite.Connection, settings: Settings) -> None:
    """Make sure user "admin" exists, is an admin, and uses ADMIN_PASSWORD.

    Changing ADMIN_PASSWORD and restarting the backend resets the admin password.
    Backend unit tests (mode "test") create their own users instead.
    """
    if settings.mode == "test":
        return
    row = await get_user_by_username(db, ADMIN_USERNAME)
    if row is None:
        await create_user_if_missing(db, ADMIN_USERNAME, hash_password(settings.admin_password), True)
        return
    if not row["is_admin"] or not verify_password(row["password_hash"], settings.admin_password):
        await set_user_password_and_admin(db, row["id"], hash_password(settings.admin_password), True)
        if not row["is_admin"]:
            await initialize_promoted_admin(db, row["id"])


async def seed_startup_data(db: aiosqlite.Connection, settings: Settings) -> None:
    if settings.mode == "dev" and not await user_exists(db, "user"):
        await create_user_if_missing(db, "user", hash_password("user"), False)
    print("PACK_V5 check:", PACK_V5, PACK_V5.exists(), flush=True)
    if settings.mode != "test" and PACK_V5.exists():
        with sqlite3.connect(settings.db_path) as sync_db:
            _install_new_prompts(sync_db, PACK_V5)
            sync_db.commit()
        print("PACK_V5 installed!", flush=True)
