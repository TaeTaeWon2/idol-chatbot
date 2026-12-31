"""비밀번호 검증과 만료형 로그인 토큰을 처리합니다."""

import hashlib
import hmac
import secrets
import time
from sqlite3 import Connection, Row

from app.core.config import SESSION_TTL_SECONDS
from app.db import user_store


class UsernameTaken(Exception):
    """이미 가입한 아이디입니다."""


class InvalidCredentials(Exception):
    """아이디 또는 비밀번호가 일치하지 않습니다."""


def _password_hash(password: str, salt: bytes) -> bytes:
    # OWASP의 scrypt 설정 중 약 32 MiB 메모리를 사용하는 조합입니다.
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)


def _create_user(connection: Connection, username: str, nickname: str, password: str, role: str) -> Row | None:
    salt = secrets.token_bytes(16)
    password_hash = _password_hash(password, salt)
    with connection:
        return user_store.create_user(connection, username, nickname, role, salt, password_hash)


def ensure_manager(connection: Connection, password: str) -> None:
    """매니저가 없으면 만들고 비밀번호가 바뀌면 기존 세션을 만료시킵니다."""
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        manager = user_store.find_credentials(connection, "manager")
        if manager is not None:
            if manager["role"] != "manager":
                raise RuntimeError("manager 아이디가 팬 계정으로 사용 중입니다.")
            if hmac.compare_digest(_password_hash(password, manager["password_salt"]), manager["password_hash"]):
                return

        salt = secrets.token_bytes(16)
        password_hash = _password_hash(password, salt)
        if manager is None:
            user_store.create_user(connection, "manager", "매니저", "manager", salt, password_hash)
        else:
            user_store.update_manager_password(connection, manager["user_number"], salt, password_hash)


def signup(connection: Connection, username: str, password: str, nickname: str) -> dict[str, str]:
    if username == "manager":
        raise UsernameTaken
    user = _create_user(connection, username, nickname, password, "fan")
    if user is None:
        raise UsernameTaken
    return {"nickname": user["nickname"], "role": user["role"]}


def login(connection: Connection, username: str, password: str) -> str:
    credentials = user_store.find_credentials(connection, username)
    if credentials is None or not hmac.compare_digest(
        _password_hash(password, credentials["password_salt"]), credentials["password_hash"]
    ):
        raise InvalidCredentials

    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).digest()
    with connection:
        user_store.create_session(
            connection, token_hash, credentials["user_number"], int(time.time()) + SESSION_TTL_SECONDS
        )
    return token


def find_current_user(connection: Connection, token: str) -> Row | None:
    token_hash = hashlib.sha256(token.encode("utf-8")).digest()
    return user_store.find_session_user(connection, token_hash, int(time.time()))
