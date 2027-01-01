"""Jupyverse module giving the host application access to the notebooks open in Lab.

Only loaded in collaborative mode, which needs the ``jupyqt[collaboration]`` extra.
"""

from __future__ import annotations

import getpass
from typing import TYPE_CHECKING, Any

from anyio import Path
from fastapi import APIRouter
from fps import Module
from jupyverse_api import Router
from jupyverse_api.app import App
from jupyverse_file_id import FileId  # ty: ignore[import-not-found]
from jupyverse_yjs import Yjs

from jupyqt.server.contents import NOTEBOOK_HOOKS

if TYPE_CHECKING:
    from collections.abc import Callable

    from jupyverse_yrooms import YRoom  # ty: ignore[import-not-found]


class Rooms:
    """The shared documents. To use on the server's event loop only."""

    def __init__(self, yjs: Yjs, file_id: FileId) -> None:
        """Wrap jupyverse's own rooms, the ones Lab connects to."""
        self._yjs = yjs
        self._file_id = file_id

    async def get(self, room_id: str) -> YRoom:
        """The room called *room_id*, opened if needed."""
        return await self._yjs.get_room(room_id)

    async def notebook(self, path: str) -> YRoom:
        """The room of a notebook, by its path relative to the server's root."""
        file_id = await self._file_id.get_id(path) or await self._file_id.index(path)
        if file_id is None:
            raise FileNotFoundError(path)
        return await self.get(f"json:notebook:{file_id}")


def _identity_router() -> APIRouter:
    """Serve who the user is: Lab shows no collaborator until it knows, and jupyverse has no such route."""
    router = APIRouter()
    name = getpass.getuser()
    names = dict.fromkeys(("username", "name", "display_name"), name)

    @router.get("/api/me")
    async def identity() -> dict[str, Any]:
        look = {"initials": name[:1].upper(), "avatar_url": None, "color": "var(--jp-collaborator-color1)"}
        return {"identity": {**names, **look}, "permissions": {}}

    return router


class JupyQtCollaborationModule(Module):
    """Hands the rooms over, says who the user is, and keeps the notebook open hooks working.

    In collaborative mode Lab asks for a room instead of a notebook's content, so
    the contents route, which runs the hooks otherwise, is never called.
    """

    def __init__(self, name: str, on_ready: Callable[[Rooms], None]) -> None:
        """*on_ready* gets the rooms once the server has them."""
        super().__init__(name)
        self._on_ready = on_ready

    async def prepare(self) -> None:
        """Wrap the route that opens a room; it looks ``self.create_roomid`` up at request time."""
        Router(await self.get(App)).include_router(_identity_router())
        yjs = await self.get(Yjs)  # ty: ignore[invalid-argument-type]
        file_id = await self.get(FileId)  # ty: ignore[invalid-argument-type]
        create_room_id = yjs.create_roomid

        async def create_room_id_and_run_hooks(path: str, *args: Any, **kwargs: Any) -> Any:
            answer = await create_room_id(path, *args, **kwargs)
            if answer.get("type") == "notebook":
                file = await Path(path).absolute()
                NOTEBOOK_HOOKS.on_open(str(file), await file.read_text(encoding="utf-8"))
            return answer

        yjs.create_roomid = create_room_id_and_run_hooks  # ty: ignore[invalid-assignment]
        self._on_ready(Rooms(yjs, file_id))
