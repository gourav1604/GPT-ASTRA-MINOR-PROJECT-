from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from app.config import settings
from app.security import hash_password, verify_password


@dataclass(frozen=True)
class SeedAccount:
    username: str
    role: str
    password_hash: str


# Cache bcrypt hashes per (username, raw_password) so .env overrides in tests work cleanly without slow re-hashing
_HASH_CACHE: Dict[Tuple[str, str], SeedAccount] = {}


def get_seed_accounts() -> Dict[str, SeedAccount]:
    accounts: Dict[str, SeedAccount] = {}
    specs = [
        (settings.ADMIN_USERNAME.strip(), settings.ADMIN_PASSWORD, "admin"),
        (settings.USER_USERNAME.strip(), settings.USER_PASSWORD, "user"),
    ]
    for username, raw_password, role in specs:
        key = (username, raw_password)
        cached = _HASH_CACHE.get(key)
        if cached is None:
            cached = SeedAccount(
                username=username,
                role=role,
                password_hash=hash_password(raw_password),
            )
            _HASH_CACHE[key] = cached
        accounts[username] = cached
    return accounts


def authenticate_seed_user(username: str, password: str) -> Optional[SeedAccount]:
    account = get_seed_accounts().get(username.strip())
    if account is None:
        return None
    if not verify_password(password, account.password_hash):
        return None
    return account
