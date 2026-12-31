"""요청별 DB 연결과 로그인 회원, 매니저 권한을 제공합니다."""

from collections.abc import Iterator
from contextlib import closing
from secrets import compare_digest
from sqlite3 import Connection, Row
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from langchain_core.runnables import Runnable

from app.core.config import DeploymentSettings
from app.db.database import connect_db
from app.services import auth_service


def get_db() -> Iterator[Connection]:
    with closing(connect_db()) as connection:
        yield connection


DatabaseConnection = Annotated[Connection, Depends(get_db)]
bearer = HTTPBearer(auto_error=False)
service_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_deployment_settings(request: Request) -> DeploymentSettings:
    return request.app.state.deployment_settings


Deployment = Annotated[DeploymentSettings, Depends(get_deployment_settings)]


def require_service_key(
    settings: Deployment,
    supplied_key: Annotated[str | None, Depends(service_key_header)],
) -> None:
    expected_key = settings.service_api_key
    if expected_key is None and not settings.deployment_mode:
        return
    if (
        expected_key is None
        or supplied_key is None
        or not compare_digest(supplied_key.encode("utf-8"), expected_key.get_secret_value().encode("utf-8"))
    ):
        raise HTTPException(status_code=401, detail="유효한 서비스 API 키가 필요합니다.")


def get_current_user(
    connection: DatabaseConnection,
    settings: Deployment,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Row:
    user = auth_service.find_current_user(connection, credentials.credentials) if credentials is not None else None
    if user is None or (user["role"] == "manager" and settings.manager_password is None):
        raise HTTPException(
            status_code=401,
            detail="유효한 로그인 토큰이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[Row, Depends(get_current_user)]


def require_manager(user: CurrentUser) -> None:
    if user["role"] != "manager":
        raise HTTPException(status_code=403, detail="매니저 권한이 필요합니다.")


def get_chat_agent(request: Request) -> Runnable:
    return request.app.state.chat_agent


ChatAgent = Annotated[Runnable, Depends(get_chat_agent)]
