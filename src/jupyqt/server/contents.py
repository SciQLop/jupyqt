"""Jupyverse Contents plugin that fills gaps in the upstream implementation.

These upstream gaps are patched here:

1. `_Contents.write_content` writes the base64-encoded string to disk in the
   `format:"base64"` branch instead of decoding it first, so any binary file
   dropped into JupyterLab's file browser is saved as ASCII gibberish.

2. `_Contents.create_content` does not handle the standard Jupyter Contents
   API `{"copy_from": "<src>"}` request body, so copy-paste in the file
   browser raises a 500 ValidationError.

3. fps-contents does not expose `GET /files/{path:path}`, the raw-bytes
   download endpoint that JupyterLab's file browser builds via
   `Drive.getDownloadUrl` — so clicking "Download" produces a 404 and the
   QWebEngine save dialog writes an empty (or error-page) file.

4. `SaveContent` has no `chunk` field, so `_Contents.save_content` silently
   drops it while coercing the request body. JupyterLab's file browser splits
   any dropped file over 1MiB into a sequence of base64 PUTs tagged
   `chunk: 1, 2, ..., -1` (last) — without chunk awareness, each PUT
   overwrites the file instead of appending, leaving only the last chunk
   on disk.

5. The `GET /api/contents/{path}` route drops the `format` query parameter,
   so any file that is not UTF-8 (PNG, PDF...) fails to decode and returns
   404, and every file is labelled `text/plain`. JupyterLab's image and PDF
   viewers then cannot open anything.

6. Renaming or moving a file onto another one replaces it without a word.
   JupyterLab asks the user first, but only when the server answers 409.

7. Checkpoints can be made but not restored, and two files with the same name
   in different folders share one.

8. A text file that is not UTF-8 answers 404. It is served as Latin-1 and
   read-only, since saving it would change its encoding.

This module provides a subclass that fixes them all, plus a jupyverse
Module that registers it in place of the default fps-contents ContentsModule.

It also runs the host application's notebook hooks (`NOTEBOOK_HOOKS`) when a
notebook is saved or opened, so the host can stamp or inspect notebook
metadata without a JupyterLab frontend extension.

Notebooks are served naming jupyqt's kernel (see `jupyqt.server.kernelspec`),
so Lab never asks which kernel to start.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import shutil
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

import structlog
from anyio import CancelScope, Path, to_thread
from fastapi import APIRouter, Depends, HTTPException
from fps import Module
from fps_contents.routes import _Contents, get_available_path
from jupyverse_api import App, Router
from jupyverse_auth import Auth, User
from jupyverse_contents import Contents
from jupyverse_contents.models import Checkpoint, Content, SaveContent
from starlette.responses import FileResponse, Response

from jupyqt.server.kernelspec import with_jupyqt_kernel

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.requests import Request

logger = structlog.get_logger()


class NotebookHooks:
    """Host callbacks run in the server thread when a notebook is saved or opened.

    Save hooks take ``(absolute_path, notebook_dict)`` and return the notebook
    to write. Open hooks take the same arguments and return nothing. A hook
    that raises is logged and skipped: a broken hook must never lose a save.
    Hooks run on the server's event loop, so they must be quick.
    """

    def __init__(self) -> None:
        """Start with no hooks."""
        self._save_hooks: list[Callable[[str, dict], dict]] = []
        self._open_hooks: list[Callable[[str, dict], Any]] = []

    def add_save_hook(self, hook: Callable[[str, dict], dict]) -> None:
        """Run *hook* on every notebook save; its return value is what gets written."""
        self._save_hooks.append(hook)

    def add_open_hook(self, hook: Callable[[str, dict], Any]) -> None:
        """Run *hook* every time a notebook's content is read, i.e. opened."""
        self._open_hooks.append(hook)

    def clear(self) -> None:
        """Remove every hook."""
        self._save_hooks.clear()
        self._open_hooks.clear()

    def on_save(self, path: str, notebook: dict) -> dict:
        """Pass *notebook* through every save hook."""
        for hook in self._save_hooks:
            try:
                notebook = hook(path, notebook)
            except Exception:
                logger.exception("Notebook save hook failed", path=path)
        return notebook

    def on_open(self, path: str, notebook: dict | str) -> None:
        """Notify every open hook; *notebook* may still be serialized JSON."""
        if not self._open_hooks:
            return
        if isinstance(notebook, str):
            notebook = json.loads(notebook)
        for hook in self._open_hooks:
            try:
                hook(path, notebook)
            except Exception:
                logger.exception("Notebook open hook failed", path=path)


NOTEBOOK_HOOKS = NotebookHooks()


class _JupyQtContents(_Contents):
    """fps-contents _Contents with fixed base64 writes, copy-paste, and /files downloads."""

    def __init__(self, app: App, auth: Auth) -> None:
        """Register the routes upstream lacks next to the base router."""
        self._kept_as_opened: set[str] = set()
        self._restored: set[str] = set()
        # Before upstream's: its POST /api/contents{path} would take this one's requests.
        Router(app).include_router(self._restore_checkpoint_router(auth))
        super().__init__(app, auth)
        files_router = APIRouter()
        read_user = auth.current_user(permissions={"contents": ["read"]})

        # Use the default-value Depends form: the Annotated form is not
        # recognized as a dependency by the jupyverse-pinned FastAPI, so the
        # user param falls through to a required query parameter and the
        # endpoint returns 422 before the handler is ever called.
        @files_router.get("/files/{path:path}")
        async def download_file(
            path: str,
            user: User = Depends(read_user),  # noqa: ARG001, B008, FAST002
        ) -> FileResponse:
            return await self._serve_file(path)

        self.include_router(files_router)

    def _restore_checkpoint_router(self, auth: Auth) -> APIRouter:
        router = APIRouter()
        write_user = auth.current_user(permissions={"contents": ["write"]})

        @router.post("/api/contents/{path:path}/checkpoints/{checkpoint_id}", status_code=204)
        async def restore_checkpoint(
            path: str,
            checkpoint_id: str,
            user: User = Depends(write_user),  # noqa: ARG001, B008, FAST002
        ) -> Response:
            return await self._restore_checkpoint(path, checkpoint_id)

        return router

    async def _restore_checkpoint(self, path: str, checkpoint_id: str) -> Response:
        checkpoint = _checkpoint_path(path, checkpoint_id)
        if not await checkpoint.is_file():
            raise HTTPException(status_code=404, detail=f"No checkpoint for {path}")
        async with self.file_lock(path):
            await to_thread.run_sync(shutil.copyfile, checkpoint, path)
            self._restored.add(path)
        return Response(status_code=204)

    def was_restored(self, path: str) -> bool:
        """Whether the user asked for a checkpoint since the last call: the file's older content is then no mistake."""
        restored = path in self._restored
        self._restored.discard(path)
        return restored

    async def create_checkpoint(self, path: str, user: User) -> Checkpoint:  # noqa: ARG002
        """Keep a copy of the file as it is now."""
        checkpoint = _checkpoint_path(path)
        await _copy_to_checkpoint(path, checkpoint)
        return await _checkpoint_model(path, _SAVED)

    async def get_checkpoint(self, path: str, user: User) -> list[Checkpoint]:  # noqa: ARG002
        """List the one the user made by saving, and the file as it was when opened in collaborative mode.

        Lab lets the user choose when there are two, and proposes the last one first.
        """
        ids = [_OPENED, _SAVED] if path in self._kept_as_opened else [_SAVED]
        return [await _checkpoint_model(path, kind) for kind in ids if await _checkpoint_path(path, kind).is_file()]

    async def keep_as_opened(self, path: str) -> None:
        """Keep a copy of a file about to be saved on its own after each change."""
        copy = _checkpoint_path(path, _OPENED)
        try:
            await _copy_to_checkpoint(path, copy)
        except OSError as error:  # e.g. a read-only folder
            logger.warning("No way back to the file as opened", path=path, error=str(error))
        else:
            self._kept_as_opened.add(path)

    async def rename_content(self, path: str, request: Request, user: User) -> Content:  # noqa: ARG002
        """Rename or move, unless another file has that name already."""
        new_path = (await request.json())["path"].lstrip("/")
        source, target = Path(path), Path(new_path)
        # the same file when only the case changes, on macOS and Windows
        if await target.exists() and not await target.samefile(source):
            raise HTTPException(status_code=409, detail=f"{new_path} already exists")
        await source.rename(target)
        for kind in (_SAVED, _OPENED):
            checkpoint = _checkpoint_path(path, kind)
            if await checkpoint.is_file():
                await _checkpoint_path(new_path, kind).parent.mkdir(exist_ok=True)
                await checkpoint.replace(_checkpoint_path(new_path, kind))
        if path in self._kept_as_opened:
            self._kept_as_opened.remove(path)
            self._kept_as_opened.add(new_path)
        return await self.read_content(new_path, get_content=False)

    async def delete_content(self, path: str, user: User) -> Response:
        """Delete the file and its checkpoints, which another file of that name must not get."""
        response = await super().delete_content(path, user)
        for kind in (_SAVED, _OPENED):
            await _checkpoint_path(path, kind).unlink(missing_ok=True)
        return response

    async def _serve_file(self, path: str) -> FileResponse:
        rel = path.lstrip("/")
        p = Path(rel)
        if not await p.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(str(p), filename=p.name)

    async def create_content(
        self,
        path: str | None,
        request: Request,
        user: User,
    ) -> Content:
        """Intercept {'copy_from': ...} bodies and delegate to _copy_content."""
        body = await request.json()
        if "copy_from" in body:
            return await self._copy_content(path, body["copy_from"])
        return await super().create_content(path, request, user)

    async def read_content(self, path: str | Path, get_content: bool, *args: Any, **kwargs: Any) -> Content:  # noqa: FBT001 -- upstream's signature
        """Read for the collaborative mode's rooms, which serve notebooks to Lab without get_content."""
        model = await super().read_content(path, get_content, *args, **kwargs)
        if model.type == "notebook" and model.content is not None:
            return _naming_jupyqt_kernel(model)
        return model

    async def get_content(
        self,
        path: str,
        content: int,
        user: User | None = None,  # noqa: ARG002
        format: str | None = None,  # noqa: A002 -- the Contents API's query parameter name
    ) -> Content:
        """Read content with a real format and mimetype, running notebook open hooks.

        *format* is the requested one (``base64``, ``text``, ``json``). Current
        jupyverse never passes it, so without it the format is sniffed.
        """
        if content and format == "text" and (text := await _old_encoding_text(path)) is not None:
            model = await super().read_content(path, get_content=False)
            served = {"content": text, "format": "text", "mimetype": "text/plain", "writable": False}
            return model.model_copy(update=served)
        file_format = format or (await _sniff_format(path) if content else None)
        model = await super().read_content(path, bool(content), file_format)
        if model.type == "file":
            model = _with_file_format(model, file_format)
        if content and model.type == "notebook":
            absolute = str(await Path(path.lstrip("/")).absolute())
            NOTEBOOK_HOOKS.on_open(absolute, cast("dict | str", model.content))
            model = _naming_jupyqt_kernel(model)
        return model

    async def save_content(
        self,
        path: str | None,  # noqa: ARG002
        request: Request,
        response: Response,  # noqa: ARG002
        user: User,  # noqa: ARG002
    ) -> Content:
        """Pass the raw body to write_content so chunked uploads keep their `chunk` field."""
        body = await request.json()
        try:
            await self.write_content(body)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=f"Error saving {body.get('path')}") from exc
        return await self.read_content(body["path"], get_content=False)

    async def _copy_content(self, dest_dir: str | None, src: str) -> Content:
        # FastAPI's {path:path} passes "/" for /api/contents/ and "sub" for
        # /api/contents/sub. Strip the leading slash so we stay relative to cwd.
        rel_dir = (dest_dir or "").lstrip("/")
        dest_parent = Path(rel_dir) if rel_dir else Path(".")
        src_path = Path(src.lstrip("/"))
        target = await get_available_path(
            dest_parent / src_path.name, sep="-Copy",
        )
        if await src_path.is_dir():
            if await src_path.resolve() in (await target.resolve()).parents:
                raise HTTPException(status_code=400, detail=f"Cannot copy {src} into itself")
            await to_thread.run_sync(shutil.copytree, str(src_path), str(target))
        else:
            await to_thread.run_sync(shutil.copyfile, str(src_path), str(target))
        return await self.read_content(target, get_content=False)

    async def write_document(self, path: str, type: str, format: str, content: Any) -> Any:  # noqa: A002 -- the model's names
        """Save a document open in collaborative mode. Gives what was written, which the save hooks can change."""
        saved = SaveContent(path=path, type=type, format=format, content=content)
        await self.write_content(saved)
        return saved.content

    async def keep_copy(self, path: str, text: str) -> str:
        """Save another version of a text file next to it. Gives its path."""
        file = Path(path)
        copy = await get_available_path(file.with_name(f"{file.stem}-from-file{file.suffix}"))
        await copy.write_text(text, encoding="utf-8")
        return str(copy)

    async def write_content(self, content: SaveContent | dict) -> None:
        """Write content to disk, decoding base64 payloads and assembling chunked uploads.

        JupyterLab tags chunked-upload PUTs with `chunk: 1, 2, ..., -1` (last);
        the first chunk (or a non-chunked upload, where `chunk` is absent)
        truncates the file, later chunks append.
        """
        chunk = content.get("chunk") if isinstance(content, dict) else None
        with CancelScope(shield=True):
            if not isinstance(content, SaveContent):
                content = SaveContent(**content)
            async with self.file_lock(content.path):
                if content.format == "base64":
                    content.content = cast("str", content.content)
                    data = base64.b64decode(content.content)
                    if chunk in (None, 1):
                        await Path(content.path).write_bytes(data)
                    else:
                        async with await Path(content.path).open("ab") as f:
                            await f.write(data)
                    return
                if content.format == "json":
                    dict_content = cast("dict", content.content)
                    if content.type == "notebook" and (
                        "metadata" in dict_content
                        and "orig_nbformat" in dict_content["metadata"]
                    ):
                        del dict_content["metadata"]["orig_nbformat"]
                    if content.type == "notebook":
                        absolute = str(await Path(content.path).absolute())
                        dict_content = content.content = NOTEBOOK_HOOKS.on_save(absolute, dict_content)
                    try:
                        str_content = json.dumps(dict_content, indent=2)
                    except TypeError as exc:
                        logger.warning(
                            "Error saving file", path=content.path, exc_info=exc,
                        )
                    else:
                        await Path(content.path).write_text(str_content, encoding="utf-8")
                    return
                content.content = cast("str", content.content)
                await Path(content.path).write_text(content.content, encoding="utf-8")


def _naming_jupyqt_kernel(model: Content) -> Content:
    """Serve a notebook naming jupyqt's kernel, so Lab never asks which kernel to start."""
    content = cast("dict | str", model.content)
    notebook = with_jupyqt_kernel(json.loads(content) if isinstance(content, str) else content)
    return model.model_copy(update={"content": json.dumps(notebook) if isinstance(content, str) else notebook})


# The ids of a file's checkpoints, also in the names of their files. The first is jupyter_server's.
_SAVED, _OPENED = "checkpoint", "opened"


def _checkpoint_path(path: str, kind: str = _SAVED) -> Path:
    """Where the file's checkpoint is: next to it, as jupyter_server does."""
    file = Path(path)
    return file.parent / ".ipynb_checkpoints" / f"{file.stem}-{_OPENED if kind == _OPENED else _SAVED}{file.suffix}"


async def _copy_to_checkpoint(path: str, checkpoint: Path) -> None:
    await checkpoint.parent.mkdir(exist_ok=True)
    copy = checkpoint.with_name(f".{uuid4().hex}")
    try:
        await to_thread.run_sync(shutil.copyfile, path, copy)
        await copy.replace(checkpoint)  # keeps the old one if the copy fails, and does not write through a link
    finally:
        await copy.unlink(missing_ok=True)


async def _checkpoint_model(path: str, kind: str) -> Checkpoint:
    modified = datetime.fromtimestamp((await _checkpoint_path(path, kind).stat()).st_mtime, tz=UTC)
    return Checkpoint(id=kind, last_modified=modified.isoformat().replace("+00:00", "Z"))


async def _old_encoding_text(path: str) -> str | None:
    """The text of a file that is not UTF-8, None for a UTF-8 or a binary one.

    simplify: every old encoding is read as Latin-1, which never fails but shows
    wrong accents for e.g. Cyrillic files. Detect the encoding if that matters.
    """
    file = Path(path.lstrip("/"))
    if file.suffix == ".ipynb" or not await file.is_file():
        return None
    data = await file.read_bytes()
    try:
        data.decode()
    except UnicodeDecodeError:
        return None if b"\0" in data else data.decode("latin-1")
    return None


async def _sniff_format(path: str) -> str | None:
    """Return "base64" for a file that is not UTF-8 text, None to keep upstream's text read.

    simplify: jupyverse up to fps-contents 0.11.5 drops JupyterLab's `?format=`
    query, so the format is guessed from the bytes, as jupyter_server does when
    none is given. A pure-ASCII binary (rare) is served as text. A requested
    format, once upstream forwards it, takes precedence over this guess.
    """
    p = Path(path.lstrip("/"))
    if not await p.is_file():
        return None
    try:
        (await p.read_bytes()).decode()
    except UnicodeDecodeError:
        return "base64"
    return None


def _with_file_format(model: Content, file_format: str | None) -> Content:
    """Fill the format and mimetype that upstream leaves as None and text/plain."""
    mimetype = mimetypes.guess_type(model.name)[0]
    if file_format == "base64":
        return model.model_copy(update={"format": "base64", "mimetype": mimetype or "application/octet-stream"})
    text_format = "text" if model.content is not None else None
    return model.model_copy(update={"format": text_format, "mimetype": mimetype or "text/plain"})


class JupyQtContentsModule(Module):
    """Registers _JupyQtContents in place of fps-contents' default."""

    async def prepare(self) -> None:
        """Instantiate the plugin and publish it as the Contents provider."""
        app = await self.get(App)
        auth = await self.get(Auth)
        contents = _JupyQtContents(app, auth)
        self.put(contents, Contents)
