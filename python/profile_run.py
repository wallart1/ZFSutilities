"""profile_run — the GUI's supervisor for one Run Now profile process.

The Schedule tab's Run Now starts ``profile_runner.py`` as a child process.
This module gives that child the numbered-prompt channel the tab Run buttons
give their jobs: a pseudo-terminal on its stdin carrying the input-hold
protocol. It also presents the child to the GUI as a runner, so the same
registry, Input entry, and shutdown release cover a Run Now run.

Runner face expected by ``input_requests`` and the main window:

    ``label``         the profile name, shown on the held message
    ``running``       True from launch until the child exits
    ``step_active``   True while the child is alive (bare input goes to it)
    ``send_input``    write one answer line to the child's terminal
    ``log_input``     log a prompt exchange under the profile's prefix

The GUI callbacks are injected and nothing here imports GTK, so the class is
unit-testable with plain fakes (the ``input_requests`` pattern).
"""

import os

from input_channel import LineAssembler, parse_marker

# Bytes read from an output stream per readiness event.
_READ_BYTES = 8192


class ProfileRun:
    """Owns one Run Now child's answer channel and parses its output."""

    def __init__(
        self,
        profile_name,
        process,
        master_fd,
        on_line,
        input_event,
        log_func,
        prefix=None,
    ):
        self.label = profile_name
        self.process = process
        self.running = True
        self._master_fd = master_fd
        self._on_line = on_line
        self._input_event = input_event
        self._log = log_func
        self._prefix = f"[{profile_name}] " if prefix is None else prefix
        # Per-stream (pipe fd) line reassembly: a read can end mid-line, and
        # a marker split across two reads must still parse as one line.
        self._assemblers = {}
        self._finished = False

    @property
    def step_active(self):
        """True while the child is alive: a bare reply may be meant for it."""
        return self.running and self.process.poll() is None

    def send_input(self, text):
        """Write one answer line to the child's terminal."""
        if self._master_fd is None:
            return
        try:
            os.write(self._master_fd, (text + "\n").encode())
        except OSError:
            # The child closed its end first; its exit releases the hold.
            pass

    def log_input(self, msg):
        """Log a prompt exchange so it is attributed to this run."""
        self._log(f"{self._prefix}{msg}")

    def read_output(self, fd, readable):
        """Handle one readiness event on an output stream.

        Returns True while the stream should stay watched. *readable* is the
        watch's IN flag; a call without it means the stream ended, and a last
        fragment that never got its newline is relayed then.
        """
        assembler = self._assemblers.get(fd)
        if readable:
            try:
                data = os.read(fd, _READ_BYTES)
            except OSError:
                data = b""
            if data:
                if assembler is None:
                    assembler = self._assemblers[fd] = LineAssembler(self._handle_line)
                for line in assembler.feed(data):
                    self._handle_line(line)
                return True
        if assembler is not None:
            self._assemblers.pop(fd, None)
            fragment = assembler.take_partial()
            if fragment is not None and fragment.strip():
                self._handle_line(fragment)
        return False

    def _handle_line(self, line):
        line = line.strip()
        if not line:
            return
        marker = parse_marker(line)
        if marker is not None:
            self._input_event(self, *marker)
            return
        self._on_line(line)

    def finish(self):
        """The child exited: close the channel and release what it still holds.

        Safe to call again: the terminal is closed once and the withdrawal
        is announced once.
        """
        if self._finished:
            return
        self._finished = True
        self.running = False
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None
        self._assemblers.clear()
        self._input_event(self, "clear", None, None)
