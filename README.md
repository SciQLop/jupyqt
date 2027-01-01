# jupyqt

[![ci](https://github.com/SciQLop/jupyqt/workflows/ci/badge.svg)](https://github.com/SciQLop/jupyqt/actions?query=workflow%3Aci)
[![documentation](https://img.shields.io/badge/docs-zensical-FF9100.svg?style=flat)](https://SciQLop.github.io/jupyqt/)
[![pypi version](https://img.shields.io/pypi/v/jupyqt.svg)](https://pypi.org/project/jupyqt/)

Embed JupyterLab in PySide6 applications — no ipykernel, no ZMQ, no qasync.

## Features

- **Background-thread kernel** — cell execution never blocks the Qt event loop
- **Top-level `await`** — async/await works in notebook cells out of the box
- **Qt proxy** — safely manipulate Qt widgets from notebook code
- **jupyverse server** — full JupyterLab UI via QWebEngineView or external browser
- **Live notebooks** (optional) — your application, or an AI agent in it, edits and runs cells next to the user

## Installation

```bash
pip install jupyqt
```

With [`uv`](https://docs.astral.sh/uv/):

```bash
uv add jupyqt
```

To edit notebooks live from your application, install `jupyqt[collaboration]`.

## Quick start

```python
from PySide6.QtWidgets import QApplication, QMainWindow, QVBoxLayout, QWidget
from jupyqt import EmbeddedJupyter

app = QApplication([])
window = QMainWindow()

jupyter = EmbeddedJupyter()
jupyter.shell.push({"greeting": "Hello from jupyqt!"})
jupyter.start()

central = QWidget()
QVBoxLayout(central).addWidget(jupyter.widget())
window.setCentralWidget(central)
window.show()

app.exec()
jupyter.shutdown()
```

## Exposing Qt objects to the notebook

Wrap Qt objects with `wrap_qt()` so notebook cells can safely call methods on the main thread:

```python
jupyter.push({
    "window": jupyter.wrap_qt(main_window),
    "label": jupyter.wrap_qt(some_label),
    "do_stuff": my_function,
})
```

Then in a notebook cell:

```python
window.setWindowTitle("Controlled from Jupyter!")
label.setText("Updated from a cell")

import asyncio
for i in range(5):
    await asyncio.sleep(0.5)
    do_stuff()
```

## Opening a file in the embedded Lab

Open a file, relative to the server's root directory, with Lab's default viewer
(notebooks as notebooks, images in the image viewer, ...):

```python
jupyter.open_file("figures/plot.png")
```

When Lab is already running it opens the file without reloading the page.
Otherwise it loads Lab straight on that file. It returns the same widget as
`widget()`.

## Running code from the application

`run_cell()` runs code in the notebooks' kernel, in turn with their cells, and
returns a `concurrent.futures.Future` at once:

```python
future = jupyter.run_cell("print('hi'); 6 * 7")
result = future.result()   # not on the Qt main thread if the code uses wrapped Qt objects
result.success, result.error, result.outputs   # outputs as a notebook stores them
```

`interrupt()` stops the running cell, whoever started it.

## Driving Lab

```python
jupyter.set_theme("JupyterLab Dark")   # now, and each time the server starts
jupyter.run_in_lab("window.jupyterapp.commands.execute('docmanager:save-all'); true")
```

## Editing notebooks live, next to the user

With `jupyqt[collaboration]`, your application can work in a notebook the user
has open, for example on behalf of an AI agent. It sees what the user typed,
saved or not. Your edits show at once, and the user's undo leaves them alone.

```python
from jupyqt.live_notebook import Collaborator

jupyter = EmbeddedJupyter(collaborative=True)
...
notebook = jupyter.open_notebook("analysis.ipynb", Collaborator("My agent"))

cells = notebook.cells().result()
new = notebook.insert_cell("plot(data)").result()
notebook.set_source(cells[0]["id"], "x = 2", expected=cells[0]["source"]).result()
result = notebook.run_cell(new).result()
```

- Every method returns a `concurrent.futures.Future`; use `asyncio.wrap_future` to await it.
- Cells are named by id, because the user can move them at any time.
- With `expected`, nothing happens if the cell is no longer what you read: you get a `CellChangedError`.
- jupyqt asks for no confirmation before an edit or a run. If an agent is behind it, ask the user yourself.

Open notebooks are saved on their own, about a second after the last change.
Another program can change the file meanwhile, and both changes are kept:

- Changes to different cells are merged. So are cells added, moved or deleted on one side.
- If both sides edited the same cell, yours stays and the file's version goes in a new cell below it, tagged `from-file`. Lab shows a message.
- The same holds for a program that read the file before your last edits, and writes it back without them. If it writes back an older version as it was, like `git checkout`, what you typed since is kept next to it and Lab shows a message.
- For a text file changed on both sides, the other version is saved next to it, as `name-from-file.txt`.
- **File > Revert Notebook to Checkpoint** offers your last save, and the notebook as it was when you opened it.

## Notebook save and open hooks

Run your own code when a notebook is saved or opened, for example to stamp
metadata into every saved notebook:

```python
def stamp(path: str, notebook: dict) -> dict:
    notebook["metadata"]["my_app"] = {"version": "1.2"}
    return notebook

jupyter.notebook_hooks.add_save_hook(stamp)
jupyter.notebook_hooks.add_open_hook(lambda path, notebook: print("opened", path))
```

Hooks run in the server thread, so keep them quick and marshal any Qt work
to the main thread. A hook that raises is logged and skipped; the save still
happens.

## Examples

```bash
# Minimal smoke test
uv run python examples/minimal_app.py

# Full demo with exposed UI, counter widget, and demo notebook
uv run python examples/demo_app.py
```

## Architecture

```
┌─────────────────────────────────────┐
│  JupyterLabWidget (QWebEngineView)  │  ← Qt main thread
└───────────────┬─────────────────────┘
                │ HTTP / WebSocket
┌───────────────┴─────────────────────┐
│  jupyverse (fps + anyio)            │  ← server thread
└───────────────┬─────────────────────┘
                │ anyio MemoryObjectStreams
┌───────────────┴─────────────────────┐
│  Wire Protocol + InteractiveShell   │  ← kernel thread (asyncio)
└───────────────┬─────────────────────┘
                │ QtProxy (blocking invoke)
┌───────────────┴─────────────────────┐
│  Host Qt Application                │  ← Qt main thread
└─────────────────────────────────────┘
```

Three threads, no shared event loop, no reentrancy.

## Known limitations

- **Restarting the kernel keeps its variables.** The kernel lives in your application's process, and a real restart would also wipe the objects you pushed to it.
- **JupyterLab's debugger isn't available.**
- **What a program you start prints isn't shown**, for example with `subprocess.run([...])`: it goes to the application's terminal. `!command` and `capture_output=True` work.
- **Text files that aren't UTF-8 open read-only**, as Latin-1, so that saving can't change their encoding.
- **Printing saves a PDF**, and full screen fills Lab's view rather than the screen.
- **Concurrent uploads to the same path aren't safe.** The file-browser upload handler assembles chunked uploads by path, not by upload session — re-dragging the same file while an upload is still in flight, or retried/out-of-order chunks, can silently produce a corrupted file. Uploading distinct files concurrently is unaffected.
- **PDF / WebPDF notebook export need extra tooling nbconvert doesn't bundle.** "Export Notebook As → PDF" requires a LaTeX toolchain (e.g. TeX Live with `xelatex`) on the host machine; "WebPDF" requires Playwright. Neither is installed by jupyqt — install them separately if you need those export formats. HTML, Markdown, and script export work out of the box.
