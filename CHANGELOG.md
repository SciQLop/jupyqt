# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/en/1.0.0/)
and this project adheres to [Semantic Versioning](http://semver.org/spec/v2.0.0.html).

<!-- insertion marker -->
## [0.8.1](https://github.com/jeandet/jupyqt/releases/tag/0.8.1) - 2027-01-01

<small>[Compare with 0.8.0](https://github.com/jeandet/jupyqt/compare/0.8.0...0.8.1)</small>

### Bug Fixes

- lose neither typing nor outside changes in collaborative mode ([23c3a3f](https://github.com/jeandet/jupyqt/commit/23c3a3f8818170220c9ccb4dedc0387102b36f74) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- keep the server alive when an open notebook's file disappears ([d5ebb69](https://github.com/jeandet/jupyqt/commit/d5ebb69c6c42d0be1fd4791e116d4e5fd7a7a222) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- start the collaborative mode at once in a large folder ([ca4199e](https://github.com/jeandet/jupyqt/commit/ca4199ee28c45d2d23cb853d755ae7d62ad8a395) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- start Lab even when its theme cannot be saved ([a1989b9](https://github.com/jeandet/jupyqt/commit/a1989b9ad961792ca1122fb02519f3811c8001bc) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- show figures without plt.show(), and run the end-of-cell callbacks ([f712020](https://github.com/jeandet/jupyqt/commit/f712020cfb36e26c310b868789c5279dbaa26b60) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

## [0.8.0](https://github.com/jeandet/jupyqt/releases/tag/0.8.0) - 2027-01-01

<small>[Compare with 0.7.2](https://github.com/jeandet/jupyqt/compare/0.7.2...0.8.0)</small>

### Features

- run cells, drive Lab and edit notebooks live from the application ([bae4622](https://github.com/jeandet/jupyqt/commit/bae462247b4b90c02500e5a81196c9c816c6ae0e) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- show a cell's output while it runs ([5f80826](https://github.com/jeandet/jupyqt/commit/5f80826a69018e6b0769cccd15f6d2680231e9e5) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

### Bug Fixes

- let Lab write to the clipboard, not read it ([544855d](https://github.com/jeandet/jupyqt/commit/544855dcd4af2facfa94311ef63ba18234af5c7b) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- ask getpass() in the notebook, and answer exit ([8217bb4](https://github.com/jeandet/jupyqt/commit/8217bb4e3871f7e4ab421e3254d5173198c3d15c) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- links, clipboard, printing and full screen in the embedded Lab ([f2018d9](https://github.com/jeandet/jupyqt/commit/f2018d937b85a5f4245d34176a9e220c9dd5d4b6) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- never replace a file on rename, and restore checkpoints ([d36df34](https://github.com/jeandet/jupyqt/commit/d36df3434e7eaf636dde773bc4e58f9ac2bd6370) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- open notebooks when the collaboration extra is installed but off ([32d2d43](https://github.com/jeandet/jupyqt/commit/32d2d43c13b6069f5592fd7497a000cf512cd84d) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- read history on IPython 8 from the kernel thread ([e36afee](https://github.com/jeandet/jupyqt/commit/e36afee4ca2e65beeeac1df064cf8e51121c419f) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- date the kernel's messages ([efe8ae1](https://github.com/jeandet/jupyqt/commit/efe8ae1ed3913f9247c0d46fae4970eb51f600d7) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
- interrupting an idle kernel no longer kills it ([ef70187](https://github.com/jeandet/jupyqt/commit/ef7018794202e0ab6aac81bd000938bd450e0541) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

## [0.7.2](https://github.com/jeandet/jupyqt/releases/tag/0.7.2) - 2026-11-27

<small>[Compare with 0.7.1](https://github.com/jeandet/jupyqt/compare/0.7.1...0.7.2)</small>

### Bug Fixes

- let Starlette send Lab's files, not anycorn ([7b3d9f0](https://github.com/jeandet/jupyqt/commit/7b3d9f0cc9075971484b270a1cd22c282d95502f) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- reload Lab when its renderer process dies ([705ef7a](https://github.com/jeandet/jupyqt/commit/705ef7a0ba1523ddcf0f1e146a8cdb98db36de21) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- serve Lab's files whole when the socket fills up ([e1712df](https://github.com/jeandet/jupyqt/commit/e1712dfb14165ad67193f0ff8ace30c7bebe9f8c) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

## [0.7.1](https://github.com/jeandet/jupyqt/releases/tag/0.7.1) - 2026-11-27

<small>[Compare with 0.7.0](https://github.com/jeandet/jupyqt/compare/0.7.0...0.7.1)</small>

### Bug Fixes

- show PDFs instead of a blank white page ([b17fc7b](https://github.com/jeandet/jupyqt/commit/b17fc7b996d4f0f3dbb8ac7881b898f6061df86b) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

## [0.7.0](https://github.com/jeandet/jupyqt/releases/tag/0.7.0) - 2026-11-24

<small>[Compare with 0.6.6](https://github.com/jeandet/jupyqt/compare/0.6.6...0.7.0)</small>

### Build

- add Python 3.15 ([20cc66d](https://github.com/jeandet/jupyqt/commit/20cc66d163599f92179c518b6a80babdcdc6c354) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- drop Python 3.10 ([fc142bd](https://github.com/jeandet/jupyqt/commit/fc142bd3e24d61996c9b5f4f4c4cb03f9a74d02c) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- pin ty so CI and local checks agree ([3522b8c](https://github.com/jeandet/jupyqt/commit/3522b8cdfe3cb0a6b7829bc0eac4353f2c71495e) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

### Features

- open a file in the running Lab without reloading it ([950d374](https://github.com/jeandet/jupyqt/commit/950d374f5ba3620d5607bd46dd7607dc64a64f58) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

### Bug Fixes

- pass ty 0.0.109 on existing code ([9bf71e1](https://github.com/jeandet/jupyqt/commit/9bf71e153e7f5b45877ab1c993573dc100fefa8c) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- remove the broken kernelspec older jupyqt wrote ([c2ab52b](https://github.com/jeandet/jupyqt/commit/c2ab52bf5343faf0476364cea38e5cdcfb9bccf4) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- accept the requested contents format ([10b76a4](https://github.com/jeandet/jupyqt/commit/10b76a471d81003705cf5392be65199d6a195d38) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- offer only jupyqt's kernel and never ask which to start ([afede44](https://github.com/jeandet/jupyqt/commit/afede44d3b5efaa6583fcc98c3ffa4a15c337334) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
- serve binary files so JupyterLab can open images and PDFs ([02477f4](https://github.com/jeandet/jupyqt/commit/02477f44408df44b975df5ccff94c9630014485b) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

## [0.6.6](https://github.com/jeandet/jupyqt/releases/tag/0.6.6) - 2026-10-06

<small>[Compare with 0.6.5](https://github.com/jeandet/jupyqt/compare/0.6.5...0.6.6)</small>

### Bug Fixes

- load JupyterLab again when it fails to load or boot ([c2703fb](https://github.com/jeandet/jupyqt/commit/c2703fb152ff450f1a0c7d21a759779af096fd98) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>

## [0.6.5](https://github.com/jeandet/jupyqt/releases/tag/0.6.5) - 2026-09-26

<small>[Compare with 0.6.4](https://github.com/jeandet/jupyqt/compare/0.6.4...0.6.5)</small>

### Features

- notebook save and open hooks ([1c8082f](https://github.com/jeandet/jupyqt/commit/1c8082fa39242c70f2dc8cf762217c5a144ea103) by Alexis Jeandet). Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>

## [0.6.4](https://github.com/jeandet/jupyqt/releases/tag/0.6.4) - 2026-08-07

<small>[Compare with 0.6.3](https://github.com/jeandet/jupyqt/compare/0.6.3...0.6.4)</small>

### Bug Fixes

- relaunch JupyterLab after Shut Down or Log Out ([d953254](https://github.com/jeandet/jupyqt/commit/d95325486428805369ec2a88bfea8d30c87ec696) by Alexis Jeandet). Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>
- marshal everything QtProxy hands out or takes back ([05ae2a1](https://github.com/jeandet/jupyqt/commit/05ae2a17001837dead534ac6457414d91e3919be) by Alexis Jeandet). Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>

## [0.6.3](https://github.com/jeandet/jupyqt/releases/tag/0.6.3) - 2026-08-06

<small>[Compare with 0.6.2](https://github.com/jeandet/jupyqt/compare/0.6.2...0.6.3)</small>

### Bug Fixes

- pass transformed_cell to run_cell_async ([078e572](https://github.com/jeandet/jupyqt/commit/078e572385843b8036aab5570f6d284d7b6d8699) by Alexis Jeandet). Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>, [Claude-Session](https://claude.ai/code/session_01FMkJCUTBBSJvvhcBUYFb6r)

## [0.6.2](https://github.com/jeandet/jupyqt/releases/tag/0.6.2) - 2026-07-12

<small>[Compare with 0.6.1](https://github.com/jeandet/jupyqt/compare/0.6.1...0.6.2)</small>

### Bug Fixes

- cancel the download when the save-file dialog is dismissed ([f0690e5](https://github.com/jeandet/jupyqt/commit/f0690e5f996f3046a26772a124a5df652a266bfa) by Alexis Jeandet).
- pass get_content as keyword to satisfy ruff FBT003 ([c27c610](https://github.com/jeandet/jupyqt/commit/c27c6105cf0737e8727448b76c65184befd4816b) by Alexis Jeandet).
- assemble chunked file-browser uploads instead of overwriting ([c98c75e](https://github.com/jeandet/jupyqt/commit/c98c75e0347f098624ef4b5f72d319edf04842d4) by Alexis Jeandet).

## [0.6.1](https://github.com/jeandet/jupyqt/releases/tag/0.6.1) - 2026-06-25

<small>[Compare with 0.6.0](https://github.com/jeandet/jupyqt/compare/0.6.0...0.6.1)</small>

### Bug Fixes

- silence ruff N802 on the QWebEnginePage.createWindow override ([b878abc](https://github.com/jeandet/jupyqt/commit/b878abcd1e042ec1c0e7e94a3eff72bd63a8825e) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
- support window.open() so notebook export downloads work ([f3f3878](https://github.com/jeandet/jupyqt/commit/f3f38785530c7ea9e50da3cdefb62efd641fe1c7) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
- re-enable jupyverse nbconvert module so notebook export works ([9f250db](https://github.com/jeandet/jupyqt/commit/9f250db3353b2805511ccab1da92aae8f5a4f4d5) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>

## [0.6.0](https://github.com/jeandet/jupyqt/releases/tag/0.6.0) - 2026-06-24

<small>[Compare with 0.5.3](https://github.com/jeandet/jupyqt/compare/0.5.3...0.6.0)</small>

### Features

- expose EmbeddedJupyter.interrupt() and kernel_thread ([3781a73](https://github.com/jeandet/jupyqt/commit/3781a736011361bc9e53d20f7b217b5274f994d2) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>

### Bug Fixes

- catch concurrent.futures.TimeoutError on Python 3.10 ([21258b8](https://github.com/jeandet/jupyqt/commit/21258b826e376e54f31ba1a5e65ded33707dabdf) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
- satisfy ruff and ty on the kernel module ([af530c0](https://github.com/jeandet/jupyqt/commit/af530c0392bac8d717b817fef8b24a0d344a18e7) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
- completion/inspect on a busy kernel must not crash the server ([aae1aaa](https://github.com/jeandet/jupyqt/commit/aae1aaa05083cc39ba8cd2beb660c5bceb59babe) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>

## [0.5.3](https://github.com/jeandet/jupyqt/releases/tag/0.5.3) - 2026-04-19

<small>[Compare with 0.5.2](https://github.com/jeandet/jupyqt/compare/0.5.2...0.5.3)</small>

### Bug Fixes

- forward metadata and buffers on comm messages ([5893081](https://github.com/jeandet/jupyqt/commit/5893081e8e7ee419e4279bfc67c273f27189b924) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.7 <noreply@anthropic.com>

## [0.5.2](https://github.com/jeandet/jupyqt/releases/tag/0.5.2) - 2026-04-13

<small>[Compare with 0.5.1](https://github.com/jeandet/jupyqt/compare/0.5.1...0.5.2)</small>

### Bug Fixes

- use default-value Depends in /files/{path} route ([bfbbd9e](https://github.com/jeandet/jupyqt/commit/bfbbd9ecf921ce28f1b3092ecd8e2166b2df8ba8) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.6 <noreply@anthropic.com>

## [0.5.1](https://github.com/jeandet/jupyqt/releases/tag/0.5.1) - 2026-04-13

<small>[Compare with 0.5.0](https://github.com/jeandet/jupyqt/compare/0.5.0...0.5.1)</small>

### Bug Fixes

- patch fps-contents gaps for uploads, copy-paste, and downloads ([6a0e2ef](https://github.com/jeandet/jupyqt/commit/6a0e2ef1b39eae77512dd4c40e56ff804cfcbf77) by Alexis Jeandet). Co-Authored-By: Claude Opus 4.6 <noreply@anthropic.com>

## [0.5.0](https://github.com/SciQLop/jupyqt/releases/tag/0.5.0) - 2026-04-08

### Added

- File download support in the embedded JupyterLab webview (notebook export, etc.) via QWebEngineProfile download hook with a save-file dialog

### Fixed

- Server startup crash when `fps_nbconvert` is installed — exclude `nbconvert` module to avoid pulling in tornado/SSL

## [0.4.1](https://github.com/SciQLop/jupyqt/releases/tag/0.4.1) - 2026-04-05

### Fixed

- Crash on macOS when creating a QWebEngineProfile — use the default profile instead of constructing a new one, which triggers a fatal assertion in Chromium's ProfileAdapter on Qt 6.10

## [0.4.0](https://github.com/SciQLop/jupyqt/releases/tag/0.4.0) - 2026-03-25

### Added

- Kernel interrupt support (`interrupt_request` handler)
- `input()` / stdin support for interactive prompts
- Non-blocking kernel dispatch (execute requests no longer block the Qt event loop)
- Auto-create python3 kernel spec so JupyterLab finds a kernel on all OSes, with fallback to user Jupyter data dir when `sys.prefix` isn't writable

### Fixed

- Server startup timeout now raises `TimeoutError` instead of silently proceeding
- Server thread restores working directory after shutdown (`os.chdir` is process-wide)
- Bumped `PySide6>=6.8` (6.5 segfaults on Python 3.12+)
- Bumped `ipython>=8.14` / `>=9.2` (Python 3.14 compatibility)
- CI: install `libegl1` on Linux, use `QT_QPA_PLATFORM=offscreen`, drop Python 3.15-dev
- Resolved pre-existing ruff lint and ty type checker errors

## [0.3.1](https://github.com/SciQLop/jupyqt/releases/tag/0.3.1) - 2026-03-19

### Fixed

- `NotImplementedError: Implement enable_gui in a subclass` when switching matplotlib backends
- All repository URLs now point to the SciQLop org instead of personal fork

## [0.3.0](https://github.com/SciQLop/jupyqt/releases/tag/0.3.0) - 2026-03-19

### Added

- Rich display support: `display()` calls produce `display_data` iopub messages with base64-encoded binary MIME types
- Matplotlib inline backend auto-activation with backend-aware flush hook (switching to Qt backend stops inline rendering from closing figures)
- Matplotlib Qt backend (`module://jupyqt.matplotlib.backend`): native Qt figure windows with zoom/pan toolbar, created on the main thread via `MainThreadInvoker`
- ipywidgets/comm protocol support: `comm_open`, `comm_msg`, `comm_close`, `comm_info_request` handlers enabling interactive widgets
- Example apps and notebooks for matplotlib and ipywidgets

### Fixed

- QtProxy now recursively wraps non-callable QObject attributes
- Matplotlib Qt backend lifecycle: proper Gcf cleanup on window close, guarded destroy() against deleted C++ objects

## [0.2.0](https://github.com/SciQLop/jupyqt/releases/tag/0.2.0) - 2026-03-19

### Added

- `cwd` parameter on `EmbeddedJupyter` to set the JupyterLab file browser root directory
- Lazy server start — `start()` only starts the kernel thread; the jupyverse server launches on first `widget()` or `open_in_browser()` call

### Fixed

- All ruff lint errors resolved across source and test files
- Release workflow only triggers on tag pushes (no more spurious failures)
- Documentation deployment added to release workflow

## [0.1.0](https://github.com/SciQLop/jupyqt/releases/tag/0.1.0) - 2026-03-18

### Added

- Embed JupyterLab in PySide6 applications — no ipykernel, no ZMQ, no qasync
- Background-thread kernel with IPython InteractiveShell and asyncio event loop
- Jupyter wire protocol handler over anyio memory streams (execute, complete, inspect, is_complete, history, shutdown)
- jupyverse kernel plugin with FPS module integration
- Server launcher managing jupyverse lifecycle in a background thread
- QtProxy for safe cross-thread access to Qt objects from notebook cells
- JupyterLabWidget (QWebEngineView) with loading placeholder and ready signal
- EmbeddedJupyter public API: `push()`, `wrap_qt()`, `widget()`, `start()`, `shutdown()`
- Top-level `await` support in notebook cells via `run_cell_async()`
- Minimal smoke test example (`examples/minimal_app.py`)
- Demo app with exposed UI widgets and pre-loaded notebook (`examples/demo_app.py`)

### Fixed

- All shell access (complete, inspect, is_complete) dispatched to kernel thread
- IPython completions wrapped in `provisionalcompleter()` context manager
