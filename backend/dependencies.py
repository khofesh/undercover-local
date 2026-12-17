"""FastAPI dependencies shared by the backend's operations."""

from typing import Annotated

from fastapi import Depends

from backend.database import Connection, connection

Database = Annotated[Connection, Depends(connection)]
