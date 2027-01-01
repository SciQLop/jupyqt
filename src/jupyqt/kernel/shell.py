"""InteractiveShell creation for jupyqt."""

from __future__ import annotations

import sys
from typing import Any

from IPython.core.displayhook import DisplayHook
from IPython.core.displaypub import DisplayPublisher
from IPython.core.interactiveshell import InteractiveShell
from traitlets.config import Config

from jupyqt.kernel.output import current_output


class _DisplayPublisher(DisplayPublisher):
    """Sends ``display()`` to the running cell's output."""

    def publish(
        self,
        data: dict[str, Any],
        metadata: dict[str, Any] | None = None,
        source: Any = None,  # noqa: ARG002 -- deprecated in IPython, still passed by some callers
        *,
        transient: dict[str, Any] | None = None,
        update: bool = False,
        **kwargs: Any,
    ) -> None:
        output = current_output()
        if output is None:
            super().publish(data, metadata, transient=transient, update=update, **kwargs)
        else:
            output.display(data, metadata or {}, transient or {}, update=update)

    def clear_output(self, wait: bool = False) -> None:  # noqa: FBT001, FBT002 -- IPython's signature
        output = current_output()
        if output is None:
            super().clear_output(wait)
        else:
            output.send("clear_output", {"wait": wait})


class _DisplayHook(DisplayHook):
    """Sends the value of a cell's last expression to its output, instead of printing it."""

    def write_output_prompt(self) -> None:
        pass

    def write_format_data(self, format_dict: dict[str, Any], md_dict: dict[str, Any] | None = None) -> None:
        output = current_output()
        if output is not None:
            output.result(format_dict, md_dict or {})


class _JupyQTShell(InteractiveShell):
    """InteractiveShell subclass with enable_gui no-op (Qt loop already runs)."""

    def enable_gui(self, gui: str | None = None) -> None:
        pass

    def _showtraceback(self, etype: Any, evalue: Any, stb: Any) -> None:
        """Keep a cell's traceback for its error message, instead of printing it."""
        output = current_output()
        if output is None:
            super()._showtraceback(etype, evalue, stb)
        else:
            output.traceback = stb.splitlines() if isinstance(stb, str) else list(stb)

    def ask_exit(self) -> None:
        """Answer ``exit`` and ``quit``: the kernel lives as long as the application."""
        sys.stdout.write("The kernel belongs to the application and keeps running: close the notebook instead.\n")

    def show_usage_error(self, exc: Any) -> None:
        """Keep the short message IPython shows for a wrong magic, as for other errors."""
        self._showtraceback(type(exc), exc, [f"UsageError: {exc}"])


def create_shell() -> _JupyQTShell:
    """Create and return a fresh IPython InteractiveShell instance."""
    _JupyQTShell.clear_instance()
    shell = _JupyQTShell.instance(
        colors="neutral",
        autocall=0,
        display_pub_class=_DisplayPublisher,
        displayhook_class=_DisplayHook,
        # Created here, used on the kernel thread: by default IPython < 9 then takes the
        # user's history file for a corrupt one and moves it away.
        config=Config(HistoryManager={"connection_options": {"check_same_thread": False}}),
    )
    _activate_matplotlib_inline(shell)
    return shell


def _activate_matplotlib_inline(shell: InteractiveShell) -> None:
    """Activate the matplotlib inline backend if matplotlib is available.

    Replaces matplotlib_inline's flush_figures hook with a backend-aware
    version so switching to a different backend (e.g. the jupyqt Qt backend)
    stops the hook from closing figures and rendering them inline.
    """
    try:
        import matplotlib as mpl  # noqa: PLC0415  # ty: ignore[import-not-found]

        mpl.use("module://matplotlib_inline.backend_inline")
        from matplotlib_inline.backend_inline import configure_inline_support, flush_figures  # noqa: PLC0415
        # It gives figures their picture format once per process, this is once per shell.
        configure_inline_support.current_backend = "unset"  # ty: ignore[missing-attribute]
        configure_inline_support(shell, backend="inline")

        def _flush_if_inline() -> None:
            if "inline" in mpl.get_backend().lower():
                flush_figures()

        shell.events.unregister("post_execute", flush_figures)
        shell.events.register("post_execute", _flush_if_inline)
    except (ImportError, ModuleNotFoundError):
        pass
