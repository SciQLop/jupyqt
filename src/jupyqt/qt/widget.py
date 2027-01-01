"""JupyterLab widget embedding via QWebEngineView."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit, urlunsplit

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFileDialog, QLabel, QStackedWidget, QWidget

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWebEngineCore import QWebEngineFrame, QWebEngineFullScreenRequest

log = logging.getLogger(__name__)

WATCHDOG_INTERVAL_MS = 1000
# Lab boots in ~2 s on an idle machine; the first start after an update is far
# busier, so leave a slow boot room before calling it stuck.
BOOT_TIMEOUT_S = 15.0
GIVE_UP_S = 120.0
# A renderer that dies again right after each reload is not coming back: stop
# reloading after MAX_CRASHES crashes within CRASH_WINDOW_S.
MAX_CRASHES = 3
CRASH_WINDOW_S = 60.0
_LAB_BOOTED_JS = "!!document.querySelector('.jp-LabShell')"


def lab_tree_url(lab_url: str, path: str) -> str:
    """Lab's ``/lab/tree/<path>`` URL, which boots Lab with that file open.

    *lab_url* is any Lab URL of the server (``/lab`` or a ``/lab/tree/...`` one);
    its query, which carries the token, is kept.
    """
    parts = urlsplit(lab_url)
    root = parts.path.split("/lab", 1)[0]
    return urlunsplit(parts._replace(path=f"{root}/lab/tree/{quote(path)}"))


def _open_file_js(path: str) -> str:
    """Script that opens *path* in the running Lab; it evaluates to false when the page has no Lab app."""
    return (
        "(() => { const app = window.jupyterapp; if (!app) { return false; }"
        f" app.restored.then(() => app.commands.execute('docmanager:open', {{path: {json.dumps(path)}}}));"
        " return true; })()"
    )


def enable_embedded_pdf(settings: QWebEngineSettings) -> None:
    """Let Chromium's PDF viewer draw PDFs embedded in a page.

    Lab shows a PDF in an ``<object type="application/pdf">``. ``PdfViewerEnabled``
    (on by default) only covers navigating to a PDF; an embedded one stays a blank
    white page unless ``PluginsEnabled`` is on too.
    """
    settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, True)  # noqa: FBT003 -- Qt API


def enable_browser_features(settings: QWebEngineSettings) -> None:
    """Let Lab's copy buttons reach the clipboard, and plots and videos go full screen. Off by default in Qt."""
    for attribute in (
        QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
        QWebEngineSettings.WebAttribute.JavascriptCanPaste,
        QWebEngineSettings.WebAttribute.FullScreenSupportEnabled,
    ):
        settings.setAttribute(attribute, True)  # noqa: FBT003 -- Qt API


def is_web_link(url: QUrl, lab_url: QUrl) -> bool:
    """Whether *url* leads out of the server Lab runs on."""
    return url.scheme() == "mailto" or (url.scheme() in {"http", "https"} and url.authority() != lab_url.authority())


def watchdog_action(*, booted: bool, load_failed: bool, attempt_age: float, total_age: float) -> str:
    """What the boot watchdog does next: ``stop``, ``give_up``, ``reload`` or ``wait``."""
    if booted:
        return "stop"
    if total_age > GIVE_UP_S:
        return "give_up"
    if load_failed or attempt_age > BOOT_TIMEOUT_S:
        return "reload"
    return "wait"


def recent_crashes(crash_times: list[float], now: float) -> list[float]:
    """The renderer crash times that still count towards the crash loop guard."""
    return [t for t in crash_times if now - t < CRASH_WINDOW_S]


class _PopupPage(QWebEnginePage):
    """Transient page backing a ``window.open()`` target: a download, or a link for the user's browser.

    JupyterLab's *Save and Export Notebook As* opens a blank window and then
    navigates it to the nbconvert download URL. Giving that window a real page on
    the shared profile lets the navigation proceed, so the attachment response
    fires ``downloadRequested`` (handled by :class:`JupyterLabWidget`). The page
    disposes of itself once the navigation resolves.
    """

    def __init__(self, profile: QWebEngineProfile, parent: QWebEnginePage) -> None:
        """Create a transient page that self-destructs when its load finishes."""
        super().__init__(profile, parent)
        self._lab_page = parent
        self.loadFinished.connect(self._on_load_finished)

    def acceptNavigationRequest(  # noqa: N802
        self, url: QUrl | str, _type: QWebEnginePage.NavigationType, _is_main_frame: bool,  # noqa: FBT001
    ) -> bool:
        """Hand a web link to the user's browser."""
        if not is_web_link(QUrl(url), self._lab_page.url()):
            return True
        QDesktopServices.openUrl(QUrl(url))
        self.deleteLater()
        return False

    def _on_load_finished(self, ok: bool) -> None:  # noqa: FBT001
        """Nobody sees this page: one that loaded is for the user's browser. A download ends with ok False."""
        if ok and self.url().scheme() in {"http", "https"}:
            QDesktopServices.openUrl(self.url())
        self.deleteLater()


class _LabPage(QWebEnginePage):
    """Main page that grants ``window.open()`` a real target window.

    The base ``QWebEnginePage.createWindow`` returns None, which makes JavaScript
    ``window.open`` evaluate to null — JupyterLab's notebook export then silently
    does nothing.
    """

    def createWindow(self, _type: QWebEnginePage.WebWindowType) -> QWebEnginePage:  # noqa: N802
        """Return a transient page so ``window.open()`` navigations proceed."""
        return _PopupPage(self.profile(), self)


class JupyterLabWidget(QStackedWidget):
    """QWidget that embeds JupyterLab via QWebEngineView."""

    ready = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create the widget with a loading placeholder and a QWebEngineView."""
        super().__init__(parent)
        self._url: str | None = None

        self._placeholder = QLabel("Loading JupyterLab...")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.addWidget(self._placeholder)

        self._web_view = QWebEngineView(self)
        self._web_view.setPage(_LabPage(self._web_view))
        enable_embedded_pdf(self._web_view.settings())
        enable_browser_features(self._web_view.settings())
        self._web_view.loadFinished.connect(self._on_load_finished)
        self._web_view.page().renderProcessTerminated.connect(self._on_render_process_terminated)
        self._web_view.page().fullScreenRequested.connect(self._on_full_screen_requested)
        self._web_view.page().printRequested.connect(lambda: self._print(self._web_view.page().mainFrame()))
        self._web_view.page().printRequestedByFrame.connect(self._print)
        self._leave_full_screen = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._leave_full_screen.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._leave_full_screen.setEnabled(False)
        self._leave_full_screen.activated.connect(
            lambda: self._web_view.triggerPageAction(QWebEnginePage.WebAction.ExitFullScreen),
        )
        QWebEngineProfile.defaultProfile().downloadRequested.connect(
            self._on_download_requested,
        )
        self.addWidget(self._web_view)

        self.setCurrentWidget(self._placeholder)

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(WATCHDOG_INTERVAL_MS)
        self._watchdog.timeout.connect(self._check_lab_booted)
        self._first_load_at = 0.0
        self._attempt_at = 0.0
        self._load_failed = False
        self._crash_times: list[float] = []

    def load(self, url: str) -> None:
        """Navigate the embedded browser to the given URL.

        A watchdog then checks every second that JupyterLab booted, and loads the
        URL again when the page failed to load or stayed blank (see
        :func:`watchdog_action`).
        """
        self._url = url
        self._first_load_at = time.monotonic()
        self._navigate(url)
        self._watchdog.start()

    def _navigate(self, url: str) -> None:
        self._attempt_at = time.monotonic()
        self._load_failed = False
        self._web_view.load(QUrl(url))

    def _left_lab(self, lab_url: str) -> bool:
        """Lab's File > Log Out navigates away on purpose; never drag it back."""
        current = self._web_view.url().toString()
        return not self._load_failed and bool(current) and not current.startswith(lab_url.partition("?")[0])

    def _check_lab_booted(self) -> None:
        if self._url is None or self._left_lab(self._url):
            self._watchdog.stop()
            return
        self._web_view.page().runJavaScript(_LAB_BOOTED_JS, 0, self._on_boot_probe)

    def _on_boot_probe(self, booted: object) -> None:
        if self._url is None or not self._watchdog.isActive():
            return
        now = time.monotonic()
        action = watchdog_action(
            booted=bool(booted),
            load_failed=self._load_failed,
            attempt_age=now - self._attempt_at,
            total_age=now - self._first_load_at,
        )
        if action in {"stop", "give_up"}:
            self._watchdog.stop()
        if action == "give_up":
            log.warning("JupyterLab did not start after %.0f s, giving up on reloading it", GIVE_UP_S)
        if action == "reload":
            log.info("JupyterLab did not start, loading it again")
            self._navigate(self._url)

    def _on_render_process_terminated(
        self,
        status: QWebEnginePage.RenderProcessTerminationStatus,
        exit_code: int,
    ) -> None:
        """Reload Lab when its render process dies, unless it keeps dying.

        https://doc.qt.io/qt-6/qwebenginepage.html#renderProcessTerminated
        """
        if self._url is None or status == QWebEnginePage.RenderProcessTerminationStatus.NormalTerminationStatus:
            return
        now = time.monotonic()
        self._crash_times = [*recent_crashes(self._crash_times, now), now]
        if len(self._crash_times) > MAX_CRASHES:
            log.warning("JupyterLab's renderer keeps dying (%s, exit code %d), giving up on reloading it", status.name, exit_code)
            return
        log.warning("JupyterLab's renderer died (%s, exit code %d), loading it again", status.name, exit_code)
        self.load(self._url)

    def is_on(self, url_prefix: str) -> bool:
        """Whether the page currently shown starts with url_prefix.

        Reports where the view actually *is*, not where it was last sent: Lab's
        File > Log Out navigates it to /logout on its own, and only the committed
        URL reveals that.
        """
        return self._web_view.url().toString().startswith(url_prefix)

    def open_file(self, path: str, lab_url: str) -> None:
        """Open *path*, relative to the server root, with Lab's default viewer.

        A running Lab opens it with its ``docmanager:open`` command, so nothing
        reloads. When the view is not on Lab, or the page has no Lab app yet,
        Lab is loaded on the file's ``/lab/tree`` URL instead.
        """
        tree_url = lab_tree_url(lab_url, path)
        if not self.is_on(lab_url.partition("?")[0]):
            self.load(tree_url)
            return

        def fall_back_unless_opened(opened: object) -> None:
            if not opened:
                self.load(tree_url)

        self._web_view.page().runJavaScript(_open_file_js(path), 0, fall_back_unless_opened)

    def run_javascript(self, script: str, answer: Callable[[Any], None] | None = None) -> None:
        """Run *script* in Lab's page; *answer* gets its value.

        Lab's application object is ``window.jupyterapp`` once Lab has started.
        """
        self._web_view.page().runJavaScript(script, 0, answer or (lambda _value: None))

    def set_theme(self, theme: str) -> None:
        """Change the theme of a running Lab; does nothing when Lab is not running."""
        self.run_javascript(
            f"window.jupyterapp?.commands.execute('apputils:change-theme', {{theme: {json.dumps(theme)}}}); true",
        )

    def open_in_browser(self) -> None:
        """Open the current URL in the system default browser."""
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))

    def _on_full_screen_requested(self, request: QWebEngineFullScreenRequest) -> None:
        """Let a plot or a video fill Lab's view, until Escape.

        simplify: it fills the view, not the screen, which would mean taking the
        view out of the application's window.
        """
        request.accept()
        self._leave_full_screen.setEnabled(request.toggleOn())

    def _print(self, frame: QWebEngineFrame) -> None:
        """Save what Lab prints as a PDF: it needs no printer, and the user can print that."""
        path, _ = QFileDialog.getSaveFileName(self, "Print to PDF", "print.pdf", "PDF (*.pdf)")
        if path:
            frame.printToPdf(path)

    @staticmethod
    def _on_download_requested(download: Any) -> None:
        suggested = download.downloadDirectory() + "/" + download.downloadFileName()
        path, _ = QFileDialog.getSaveFileName(
            None,
            "Save File",
            suggested,
            "All Files (*)",
        )
        if path:
            download.setDownloadDirectory(path.rsplit("/", 1)[0])
            download.setDownloadFileName(path.rsplit("/", 1)[1])
            download.accept()
        else:
            download.cancel()

    def _on_load_finished(self, ok: bool) -> None:  # noqa: FBT001
        self._load_failed = not ok
        if ok:
            self.setCurrentWidget(self._web_view)
            self.ready.emit()
