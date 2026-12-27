#!/usr/bin/env python3
"""
Console Output Window
The one console of a GUI process: every long-running job writes its output here.

The main window calls install_shared_console(self) once; any other code reaches the console
through shared_console(). A job starts with start_job(title, on_cancel), which shows the
console, and ends with job.finish(). Closing the window only hides it.
"""

import re
import time
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QTextEdit, QPushButton, QHBoxLayout
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QTextCursor


class ConsoleJob:
    """One job writing to the console. log(text) appends output; finish() marks it done."""

    def __init__(self, console, title, on_cancel=None):
        self.console = console
        self.title = title
        self.on_cancel = on_cancel
        self.cancelled = False
        self.finished = False

    def log(self, text):
        self.console.append_text(text)

    def finish(self):
        if self.finished:
            return
        self.finished = True
        self.console._finish_job(self)


class ConsoleOutputWindow(QWidget):
    """A window for displaying real-time console output from one or more jobs."""

    visibility_changed = pyqtSignal(bool)

    def __init__(self, title="Console", parent=None):
        super().__init__(parent)
        self.title = title
        self._active_jobs = []
        self.init_ui()

    def init_ui(self):
        """Initialize the user interface."""
        self.setWindowTitle(self.title)
        self.setGeometry(100, 100, 640, 480)
        self.setWindowFlags(Qt.WindowType.Window)  # Make it a proper window with title bar

        # Create layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)

        # Create text area for console output
        self.text_area = QTextEdit()
        self.text_area.setReadOnly(True)
        self.text_area.setFont(QFont("Monospace", 8))
        self.text_area.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.text_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.text_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        layout.addWidget(self.text_area)

        # Create button layout
        button_layout = QHBoxLayout()

        # Cancel button: cancels every running job that can be cancelled
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Cancel all running jobs")
        self.cancel_button.clicked.connect(self.on_cancel)
        button_layout.addWidget(self.cancel_button)

        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear_output)
        button_layout.addWidget(self.clear_button)

        self.hide_button = QPushButton("Hide")
        self.hide_button.clicked.connect(self.hide)
        button_layout.addWidget(self.hide_button)

        button_layout.addStretch()  # Push buttons to the left
        layout.addLayout(button_layout)
        self._update_cancel_button()

    def ansi_to_html(self, text):
        """Convert ANSI escape codes in text to HTML for QTextEdit."""
        ansi_escape = re.compile(r'\x1b\[(?P<code>[0-9;]+)m')
        # Mapping of ANSI color codes to HTML color names
        ansi_colors = {
            '30': 'black', '31': 'red', '32': 'green', '33': 'yellow',
            '34': '#7faaff', '35': 'magenta', '36': 'cyan', '37': 'white',
            '90': 'gray', '91': 'lightcoral', '92': 'lightgreen', '93': 'lightyellow',
            '94': 'lightblue', '95': 'violet', '96': 'lightcyan', '97': 'white',
        }
        # Stack for nested styles
        style_stack = []
        html = ''
        last_end = 0
        for match in ansi_escape.finditer(text):
            start, end = match.span()
            code = match.group('code')
            # Append text before this escape
            html += self.escape_html(text[last_end:start])
            codes = code.split(';')
            # Reset
            if '0' in codes:
                while style_stack:
                    html += '</span>'
                    style_stack.pop()
                codes = [c for c in codes if c != '0']
            style = ''
            for c in codes:
                if c == '1':
                    style += 'font-weight: bold;'
                elif c in ansi_colors:
                    style += f'color: {ansi_colors[c]};'
            if style:
                html += f'<span style="{style}">'  # Open new style
                style_stack.append('</span>')
            last_end = end
        html += self.escape_html(text[last_end:])
        while style_stack:
            html += style_stack.pop()
        # Replace newlines with <br> for HTML display
        html = html.replace('\n', '<br>')
        return html

    def escape_html(self, text):
        """Escape HTML special characters."""
        return (
            text.replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
                .replace("'", '&#39;')
        )

    def append_text(self, text):
        """Append text to the console output, parsing ANSI codes to HTML."""
        cursor = self.text_area.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.text_area.setTextCursor(cursor)
        html = self.ansi_to_html(text)
        self.text_area.insertHtml(html)
        # Auto-scroll to bottom
        self.text_area.ensureCursorVisible()

    def clear_output(self):
        """Clear all console output."""
        self.text_area.clear()

    def show_and_raise(self):
        """Show the window and bring it to front."""
        self.show()
        self.raise_()
        self.activateWindow()

    # --- Jobs ---

    def start_job(self, title, on_cancel=None):
        """Start a job: log a header, show the console, and return its ConsoleJob.
        on_cancel() is called when the user presses Cancel while the job runs."""
        job = ConsoleJob(self, title, on_cancel)
        self._active_jobs.append(job)
        self._ensure_new_line()
        self.append_text(f"\033[1;36m━━ {time.strftime('%H:%M:%S')} · {title} ━━\033[0m\n")
        self._update_cancel_button()
        self.show_and_raise()
        return job

    def _finish_job(self, job):
        if job in self._active_jobs:
            self._active_jobs.remove(job)
        self._ensure_new_line()
        self.append_text(f"\033[90m── {job.title} finished ──\033[0m\n\n")
        self._update_cancel_button()

    def _ensure_new_line(self):
        text = self.text_area.toPlainText()
        if text and not text.endswith(('\n', ' ', ' ')):
            self.append_text("\n")

    def _cancellable_jobs(self):
        return [j for j in self._active_jobs if j.on_cancel is not None and not j.cancelled]

    def _update_cancel_button(self):
        self.cancel_button.setEnabled(bool(self._cancellable_jobs()))

    def on_cancel(self):
        for job in self._cancellable_jobs():
            job.cancelled = True
            self._ensure_new_line()
            self.append_text(f"\033[1;31mCancel requested: {job.title}\033[0m\n")
            job.on_cancel()
        self._update_cancel_button()

    # --- Visibility ---

    def closeEvent(self, event):
        """Closing only hides the console."""
        event.ignore()
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        # Minimizing also sends a hide event, but the window stays "visible"
        self.visibility_changed.emit(self.isVisible())


_shared_console = None


def install_shared_console(owner):
    """Create the process's console, owned by its main window, and return it."""
    global _shared_console
    console = ConsoleOutputWindow("Console", owner)
    _shared_console = console
    console.destroyed.connect(_forget_shared_console)
    return console


def _forget_shared_console(*_):
    global _shared_console
    _shared_console = None


def shared_console():
    """The process's console (an unowned one is created if no main window installed one)."""
    global _shared_console
    if _shared_console is None:
        _shared_console = ConsoleOutputWindow("Console")
        _shared_console.destroyed.connect(_forget_shared_console)
    return _shared_console
