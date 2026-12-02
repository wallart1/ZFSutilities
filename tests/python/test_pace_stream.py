"""Tests for lib/pace_stream.py, the transfer-rate pacer.

Unit tests use injectable clocks (the module's _monotonic/_sleep hooks) so
pacing arithmetic is verified deterministically; CLI tests run the script as
a subprocess with timeouts. Real sleeps are kept at ~0.1s scale, following
the test_log_index timing precedent.
"""

import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PACER_PATH = REPO_ROOT / "lib" / "pace_stream.py"


def load_pacer():
    spec = importlib.util.spec_from_file_location("pace_stream", PACER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeClock:
    """Injectable clock: sleep advances time, stalls advance it explicitly."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, duration):
        self.sleeps.append(duration)
        self.now += duration

    def stall(self, seconds):
        self.now += seconds


class ChunkSrc:
    """File-like source yielding fixed chunks, with an optional stall."""

    def __init__(self, sizes, stall_before=None, stall_seconds=5.0):
        self.sizes = list(sizes)
        self.index = 0
        self.stall_before = stall_before
        self.stall_seconds = stall_seconds

    def read(self, _size):
        if self.index >= len(self.sizes):
            return b""
        if self.stall_before is not None and self.index == self.stall_before:
            self.clock.stall(self.stall_seconds)
        data = b"x" * self.sizes[self.index]
        self.index += 1
        return data


class NullSink:
    def __init__(self, clock, write_cost=0.001):
        self.clock = clock
        self.write_cost = write_cost
        self.bytes = 0

    def write(self, data):
        self.clock.now += self.write_cost
        self.bytes += len(data)

    def flush(self):
        pass


class PieceSrc:
    """Source yielding queued pieces through read1, logging each read request.

    Pieces come back whole whatever the requested size, the way a pipe read
    returns only what has arrived. An optional clock stall precedes a piece.
    """

    def __init__(self, pieces, events, clock=None, stalls=None):
        self.pieces = list(pieces)
        self.events = events
        self.clock = clock
        self.stalls = stalls or {}

    def read1(self, size):
        self.events.append(("read", size))
        if not self.pieces:
            return b""
        if self.clock is not None and len(self.pieces) in self.stalls:
            self.clock.stall(self.stalls[len(self.pieces)])
        data = self.pieces.pop(0)
        self.events.append(("piece", len(data)))
        return data


class RecordingSink:
    """Sink logging each write; optionally charging time per byte written.

    *after_write*, when given, is called with the sink after every write —
    a hook for invariant checks at each point of the schedule.
    """

    def __init__(self, events, clock=None, cost_ratio=0.0, rate=1, after_write=None):
        self.events = events
        self.clock = clock
        self.cost_ratio = cost_ratio
        self.rate = rate
        self.after_write = after_write
        self.bytes = 0

    def write(self, data):
        self.events.append(("write", len(data)))
        self.bytes += len(data)
        if self.clock is not None:
            self.clock.now += len(data) / self.rate * self.cost_ratio
        if self.after_write is not None:
            self.after_write(self)

    def flush(self):
        pass


class TestParseRate(unittest.TestCase):
    def setUp(self):
        self.pacer = load_pacer()

    def test_valid_values(self):
        cases = {
            "100M": 100 * 1024**2,
            "500KiB": 500 * 1024,
            "4096": 4096,
            "10m": 10 * 1024**2,
            "1Gi": 1024**3,
            "2GB": 2 * 1024**3,
            "3tib": 3 * 1024**4,
            "7K": 7 * 1024,
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.pacer.parse_rate(text), want)

    def test_invalid_values(self):
        for text in ("", "M100", "100X", "1.5M", "-5M", "5Q", "100MBx", "0", "0k", "00"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    self.pacer.parse_rate(text)

    def test_chunk_size_clamps(self):
        self.assertEqual(self.pacer.chunk_size_for(1024), 64 * 1024)
        self.assertEqual(self.pacer.chunk_size_for(100 * 1024**2), 4 * 1024**2)
        self.assertEqual(self.pacer.chunk_size_for(8 * 1024**3), 16 * 1024**2)


class TestPacedCopy(unittest.TestCase):
    def setUp(self):
        self.pacer = load_pacer()

    def _run(self, sizes, stall_before=None):
        clock = FakeClock()
        module = self.pacer
        module._monotonic = clock.monotonic
        module._sleep = clock.sleep
        rate = 100 * 1024**2  # 100 MiB/s -> 4 MiB chunks, ~0.0419s budget
        chunk = module.chunk_size_for(rate)
        self.assertEqual(sizes, [chunk] * len(sizes))
        src = ChunkSrc(sizes, stall_before=stall_before)
        src.clock = clock
        sink = NullSink(clock)
        module.paced_copy(src, sink, rate)
        return clock, sink

    def test_smooth_stream_sleeps_each_chunk(self):
        clock, sink = self._run([4 * 1024**2] * 3)
        budget = 4 * 1024**2 / (100 * 1024**2)
        self.assertEqual(sink.bytes, 3 * 4 * 1024**2)
        self.assertEqual(len(clock.sleeps), 3)
        for duration in clock.sleeps:
            self.assertGreater(duration, budget * 0.9)

    def test_stall_forfeits_its_budget(self):
        # A 5s stall on chunk 2 must not buy a later burst: the deficit is
        # forfeited, so chunk 3 still sleeps its full budget. Catch-up
        # semantics (the pv -L behavior) would sleep ~0 there.
        clock, sink = self._run([4 * 1024**2] * 3, stall_before=1)
        budget = 4 * 1024**2 / (100 * 1024**2)
        self.assertEqual(sink.bytes, 3 * 4 * 1024**2)
        self.assertEqual(len(clock.sleeps), 2)  # chunk 2 spent 5s: no sleep
        self.assertGreater(clock.sleeps[1], budget * 0.9)


class TestRelayPacing(unittest.TestCase):
    """The transparent-relay contract that lets the pacer sit in rsync's path."""

    KIB = 1024
    MIB = 1024**2

    def setUp(self):
        self.pacer = load_pacer()
        self.clock = FakeClock()
        self.pacer._monotonic = self.clock.monotonic
        self.pacer._sleep = self.clock.sleep
        self.events = []

    def _relay(self, pieces, rate, cost_ratio=0.0, stalls=None):
        src = PieceSrc(pieces, self.events, clock=self.clock, stalls=stalls)
        sink = RecordingSink(self.events, clock=self.clock, cost_ratio=cost_ratio, rate=rate)
        self.pacer.paced_copy(src, sink, rate)
        return sink

    def test_small_message_goes_out_before_the_next_read(self):
        # Each piece is written as soon as it is read; nothing waits for a
        # full chunk. 100 bytes at 1 MiB/s cost 95 us, under MIN_SLEEP, so a
        # run of small messages never sleeps at all.
        sink = self._relay([b"a" * 100, b"b" * 100, b"c" * 100], self.MIB)
        self.assertEqual(
            self.events,
            [
                ("read", 64 * self.KIB),
                ("piece", 100),
                ("write", 100),
                ("read", 64 * self.KIB),
                ("piece", 100),
                ("write", 100),
                ("read", 64 * self.KIB),
                ("piece", 100),
                ("write", 100),
                ("read", 64 * self.KIB),
            ],
        )
        self.assertEqual(sink.bytes, 300)
        self.assertEqual(self.clock.sleeps, [])

    def test_read_requests_never_exceed_one_pipe_buffer(self):
        # 8 GiB/s paces in 16 MiB chunks, but a read still asks for 64 KiB:
        # larger requests cost a fresh allocation of that size per read.
        self._relay([b"x" * 65536] * 3, 8 * 1024**3)
        requested = [size for kind, size in self.events if kind == "read"]
        self.assertEqual(requested, [64 * self.KIB] * 4)  # three pieces + EOF

    def test_each_read_is_charged_its_own_bytes(self):
        # 48 pipe-sized reads at 100 MiB/s cost 0.625 ms each: too little to
        # sleep on alone, so the lead accumulates and is slept off in
        # installments of at least MIN_SLEEP. Total sleep = the bytes' cost
        # minus whatever lead is still owed at the end.
        self._relay([b"x" * 65536] * 48, 100 * self.MIB)
        total_cost = 48 * 65536 / (100 * self.MIB)
        slept = sum(self.clock.sleeps)
        self.assertGreaterEqual(len(self.clock.sleeps), 3)
        self.assertLessEqual(len(self.clock.sleeps), 6)
        for duration in self.clock.sleeps:
            self.assertGreaterEqual(duration, self.pacer.MIN_SLEEP)
        self.assertGreater(slept, total_cost - 0.006)
        self.assertLessEqual(slept, total_cost + 1e-9)  # float sum of 48 reads

    def test_two_chunk_bound_holds_under_variable_reads_and_stalls(self):
        # Whatever the read sizes and whenever the source stalls, bytes
        # written never exceed rate x elapsed + two chunks.
        import random

        rng = random.Random(20261130)
        pieces = [b"x" * rng.randint(1, 65536) for _ in range(400)]
        stalls = {len(pieces) - n: rng.uniform(0.0, 0.3) for n in (5, 60, 150, 260)}
        for rate in (self.MIB, 100 * self.MIB, 8 * 1024**3):
            with self.subTest(rate=rate):
                self.clock.now = 1000.0
                self.clock.sleeps = []
                self.events = []
                chunk = self.pacer.chunk_size_for(rate)
                started = self.clock.now

                def check_bound(sink, started=started, rate=rate, chunk=chunk):
                    self.assertLessEqual(sink.bytes, rate * (self.clock.now - started) + 2 * chunk)

                sink = RecordingSink(
                    self.events,
                    clock=self.clock,
                    cost_ratio=0.1,
                    rate=rate,
                    after_write=check_bound,
                )
                src = PieceSrc(pieces, self.events, clock=self.clock, stalls=stalls)
                self.pacer.paced_copy(src, sink, rate)
                self.assertEqual(sink.bytes, sum(len(p) for p in pieces))

    def test_source_without_read1_still_works(self):
        # Plain file-like objects expose only read(); the relay falls back.
        src = ChunkSrc([1000, 1000])
        src.clock = self.clock
        sink = RecordingSink(self.events, clock=self.clock)
        self.pacer.paced_copy(src, sink, self.MIB)
        self.assertEqual(sink.bytes, 2000)


class TestCli(unittest.TestCase):
    def _run_cli(self, args, stdin_data=None, timeout=10):
        return subprocess.run(
            [sys.executable, str(PACER_PATH)] + args,
            input=stdin_data,
            capture_output=True,
            timeout=timeout,
            check=False,
        )

    def test_file_passthrough_is_byte_identical(self):
        data = os.urandom(256 * 1024)
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            with open(src, "wb") as handle:
                handle.write(data)
            result = self._run_cli(["1G", "--", src])
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, data)

    def test_stdin_passthrough_is_byte_identical(self):
        data = os.urandom(128 * 1024)
        result = self._run_cli(["1G"], stdin_data=data)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, data)

    def test_short_final_chunk(self):
        data = os.urandom(100 * 1024 + 123)
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "src")
            with open(src, "wb") as handle:
                handle.write(data)
            result = self._run_cli(["1G", "--", src])
        self.assertEqual(result.stdout, data)

    def test_bad_rate_exits_2(self):
        result = self._run_cli(["wat"])
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"rate", result.stderr)

    def test_missing_file_exits_1(self):
        result = self._run_cli(["100M", "--", "/nonexistent/pace-stream-nope"])
        self.assertEqual(result.returncode, 1)

    def test_rate_bounds_elapsed_time(self):
        # 256 KiB at 2 MiB/s paces to ~0.125s of sleep; keep bounds generous
        # so scheduler noise cannot flake the suite.
        import time as time_module

        data = os.urandom(256 * 1024)
        started = time_module.monotonic()
        result = self._run_cli(["2M"], stdin_data=data, timeout=15)
        elapsed = time_module.monotonic() - started
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, data)
        self.assertGreaterEqual(elapsed, 0.1)
        self.assertLess(elapsed, 5.0)

    def test_sigpipe_exits_141(self):
        script = (
            "set -o pipefail; "
            f"{sys.executable} '{PACER_PATH}' 100M /dev/zero"
            " | head -c 65536 > /dev/null"
        )
        result = subprocess.run(
            ["bash", "-c", script], capture_output=True, timeout=15, check=False
        )
        self.assertEqual(result.returncode, 141)

    def test_small_message_on_an_open_pipe_is_forwarded(self):
        # The relay property end to end: bytes go out while the pipe stays
        # open. (A loop that reads a full chunk before writing would hold
        # these five bytes until EOF — and deadlock a request/response peer.)
        import select

        proc = subprocess.Popen(
            [sys.executable, str(PACER_PATH), "1K"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            proc.stdin.write(b"hello")
            proc.stdin.flush()
            ready, _, _ = select.select([proc.stdout], [], [], 2.0)
            self.assertTrue(ready, "five bytes were not forwarded within 2 s")
            self.assertEqual(os.read(proc.stdout.fileno(), 16), b"hello")
        finally:
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=10), 0)

    # FIONREAD: the bytes waiting in a pipe, readable from either end.
    _FIONREAD = 0x541B

    @staticmethod
    def _pipe_bytes(fd):
        import fcntl
        import struct

        return struct.unpack("I", fcntl.ioctl(fd, TestCli._FIONREAD, struct.pack("I", 0)))[0]

    @classmethod
    def _pipe_capacity(cls):
        # A pipe is full when the unread count stops growing; measured, not
        # assumed, because a restricted environment can size pipes down.
        read_fd, write_fd = os.pipe()
        os.set_blocking(write_fd, False)
        filled = 0
        try:
            while True:
                filled += os.write(write_fd, b"x" * 4096)
        except BlockingIOError:
            pass
        finally:
            os.close(write_fd)
            os.close(read_fd)
        return filled

    @staticmethod
    def _wait_until(predicate, what, timeout=15.0):
        import time as time_module

        deadline = time_module.monotonic() + timeout
        while not predicate():
            if time_module.monotonic() >= deadline:
                raise AssertionError(f"timed out waiting for {what}")
            time_module.sleep(0.01)

    def test_non_blocking_stdout_waits_out_a_stalled_consumer(self):
        # rsync hands its remote shell a NON-BLOCKING stdout
        # (lib/rsync-paced-rsh), and a receiver busy with the filesystem
        # stops reading while data keeps arriving. "Would block" is not an
        # error: the pacer waits for room and resumes where it stopped, and
        # every byte arrives exactly once. (2026-12-01: the pacer died on
        # the would-block, and two production /home pulls went with it.)
        import threading

        data = os.urandom(3 * 1024 * 1024)
        capacity = self._pipe_capacity()
        read_fd, write_fd = os.pipe()
        os.set_blocking(write_fd, False)  # the description the remote shell inherits
        proc = subprocess.Popen(
            [sys.executable, str(PACER_PATH), "1G"],
            stdin=subprocess.PIPE,
            stdout=write_fd,
            stderr=subprocess.PIPE,
        )
        os.close(write_fd)

        def feed():
            try:
                proc.stdin.write(data)
                proc.stdin.close()
            except OSError:
                pass

        threading.Thread(target=feed, daemon=True).start()
        try:
            # Hold the consumer back until both pipes are full: the pacer has
            # data to move and nowhere to put it.
            self._wait_until(
                lambda: (
                    self._pipe_bytes(read_fd) >= capacity
                    and self._pipe_bytes(proc.stdin.fileno()) >= capacity
                ),
                "the stalled pacer",
            )
            if proc.poll() is not None:
                self.fail(
                    "the pacer exited on a would-block: "
                    + proc.stderr.read().decode(errors="replace")
                )
            received = bytearray()
            while True:
                chunk = os.read(read_fd, 65536)
                if not chunk:
                    break
                received.extend(chunk)
            self.assertEqual(proc.wait(timeout=15), 0)
            self.assertEqual(proc.stderr.read(), b"")
            self.assertEqual(bytes(received), data)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.stdin.close()
            os.close(read_fd)
            proc.wait(timeout=10)

    def test_non_blocking_stdin_is_waited_out(self):
        # The reading side under the same rule: a source that has nothing
        # yet is not EOF. The pacer is started on an empty non-blocking
        # pipe; the bytes arrive afterwards, and the EOF after them.
        data = os.urandom(32 * 1024)
        in_read, in_write = os.pipe()
        os.set_blocking(in_read, False)
        proc = subprocess.Popen(
            [sys.executable, str(PACER_PATH), "1G"],
            stdin=in_read,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        os.close(in_read)
        try:
            self.assertEqual(os.write(in_write, data), len(data))
            os.close(in_write)
            received, stderr = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.assertEqual(proc.returncode, 0, stderr)
        self.assertEqual(received, data)


class TestWaitReadyBound(unittest.TestCase):
    """_wait_ready never waits forever: a silent peer ends the pacer's wait."""

    def test_a_silent_descriptor_fails_after_the_idle_bound(self):
        pacer = load_pacer()
        read_fd, write_fd = os.pipe()  # a writer that stays connected, silent
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        with (
            unittest.mock.patch.object(pacer, "WAIT_SLICE", 0.05),
            unittest.mock.patch.object(pacer, "MAX_IDLE", 0.12),
        ):
            with self.assertRaisesRegex(OSError, "no progress for 0s"):
                pacer._wait_ready(read_fd, pacer.selectors.EVENT_READ)

    def test_a_ready_descriptor_returns_at_once(self):
        pacer = load_pacer()
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        os.write(write_fd, b"x")
        pacer._wait_ready(read_fd, pacer.selectors.EVENT_READ)
        self.assertEqual(os.read(read_fd, 1), b"x")


if __name__ == "__main__":
    unittest.main()
