#!/usr/bin/env python3
"""Verify the ESP32 serial protocol on Linux using only the Python standard library."""

import argparse
from datetime import datetime, timezone
import math
import os
import select
import sys
import termios
import time
import tty

UINT32_MAX = (1 << 32) - 1


class RunFailure(Exception):
    """The device did not satisfy the selected test."""


def log(message):
    print(f"{datetime.now(timezone.utc).isoformat(timespec='milliseconds')} {message}", flush=True)


class SerialPort:
    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(self.fd)
            settings = termios.tcgetattr(self.fd)
            settings[2] &= ~(termios.HUPCL | termios.CSTOPB | termios.PARENB |
                             getattr(termios, "CRTSCTS", 0))
            settings[2] |= termios.CLOCAL | termios.CREAD
            settings[4] = settings[5] = termios.B115200
            termios.tcsetattr(self.fd, termios.TCSANOW, settings)
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except BaseException:
            os.close(self.fd)
            raise
        self.buffer = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        os.close(self.fd)

    def send(self, line):
        pending = memoryview((line + "\n").encode("ascii"))
        deadline = time.monotonic() + 1
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.fd], [], remaining)[1]:
                raise RunFailure("serial write timed out")
            try:
                pending = pending[os.write(self.fd, pending):]
            except BlockingIOError:
                continue

    def read_line(self, deadline):
        while True:
            end = self.buffer.find(b"\n")
            if end >= 0:
                if end > 1024:
                    raise RunFailure("serial record exceeded 1024 bytes")
                record = self.buffer[:end]
                del self.buffer[:end + 1]
                return record.decode("ascii", errors="replace").strip()
            if len(self.buffer) > 1024:
                self.buffer.clear()
                raise RunFailure("serial record exceeded 1024 bytes")
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                return None
            try:
                chunk = os.read(self.fd, 256)
            except BlockingIOError:
                continue
            if not chunk:
                raise RunFailure("serial connection closed")
            self.buffer.extend(chunk)


class Device:
    def __init__(self, serial):
        self.serial = serial
        self.token = time.monotonic_ns() & UINT32_MAX

    def command(self, name, attempts=1):
        self.token = (self.token + 1) & UINT32_MAX
        expected = f"ACK {name} {self.token}"
        for _ in range(attempts):
            self.serial.send(f"{name} {self.token}")
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                line = self.serial.read_line(deadline)
                if line == expected:
                    log(f"device acknowledged {name}")
                    return
                if line is None:
                    break
        raise RunFailure(f"no acknowledgement for {name}")

    def check_samples(self, count):
        deadline = time.monotonic() + 3
        previous = None
        received = 0
        while received < count and time.monotonic() < deadline:
            line = self.serial.read_line(deadline)
            if line is None:
                break
            if not line.startswith("SAMPLE "):
                continue
            try:
                _, sequence_text, raw_text = line.split()
                sequence, raw = int(sequence_text), int(raw_text)
            except ValueError as exc:
                raise RunFailure(f"malformed sample: {line!r}") from exc
            if not (0 <= sequence <= UINT32_MAX and 0 <= raw <= 4095):
                raise RunFailure(f"sample outside protocol bounds: {line!r}")
            if previous is not None and sequence != ((previous + 1) & UINT32_MAX):
                raise RunFailure(f"sequence gap after {previous}: received {sequence}")
            previous = sequence
            received += 1
            log(f"seq={sequence} adc_raw={raw}")
        if received != count:
            raise RunFailure(f"expected {count} samples within 3 s, received {received}")

    def check_silence(self, duration):
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            line = self.serial.read_line(deadline)
            if line is None:
                break
            if line.startswith("SAMPLE "):
                raise RunFailure(f"sample received while acquisition was paused: {line!r}")
        log(f"no samples during the {duration:.3f} s post-ACK window")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Local Linux serial-device path")
    parser.add_argument("--case", required=True, choices=["nominal", "dropout"])
    parser.add_argument("--silence", type=float, default=0.30)
    args = parser.parse_args()
    if not math.isfinite(args.silence) or args.silence < 0.1:
        parser.error("--silence must be finite and at least 0.1 s")

    try:
        with SerialPort(args.port) as serial:
            device = Device(serial)
            try:
                # USB serial bridges may reset the board when the port opens.
                device.command("RESUME", attempts=4)
                device.check_samples(6)
                if args.case == "dropout":
                    device.command("PAUSE")
                    device.check_silence(args.silence)
                    device.command("RESUME")
                    device.check_samples(6)
            except (OSError, RunFailure):
                # Preserve the original test error if the device also ignores cleanup.
                try:
                    device.command("PAUSE")
                except (OSError, RunFailure) as exc:
                    log(f"cleanup: {exc}")
                raise
            else:
                device.command("PAUSE")
    except (OSError, termios.error, RunFailure) as exc:
        log(f"FAIL {args.case}: {exc}")
        return 1
    log(f"PASS {args.case}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
