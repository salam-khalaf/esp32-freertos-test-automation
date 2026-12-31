#!/usr/bin/env python3
"""Emulate the serial protocol over a Linux PTY. No ESP32 hardware is used."""

import argparse
import os
import pty
import select
import time
import tty

PERIOD = 0.05


def serve(fd, args):
    running = False
    sequence = 0
    buffer = bytearray()
    next_sample = time.monotonic() + PERIOD

    def send(line):
        os.write(fd, (line + "\n").encode("ascii"))

    while True:
        wait = max(0, next_sample - time.monotonic()) if running else 0.25
        if select.select([fd], [], [], wait)[0]:
            buffer.extend(os.read(fd, 256))
            while b"\n" in buffer:
                line, _, remainder = buffer.partition(b"\n")
                buffer = bytearray(remainder)
                fields = line.strip().split()
                if len(fields) != 2 or not fields[1].isdigit() or args.unresponsive:
                    continue
                command, token = (field.decode("ascii") for field in fields)
                if command == "RESUME":
                    running = True
                    next_sample = time.monotonic() + PERIOD
                elif command == "PAUSE":
                    if not args.ignore_pause:
                        running = False
                else:
                    continue
                send(f"ACK {command} {token}")

        if running and time.monotonic() >= next_sample:
            if args.skip_sample and sequence == 2:
                sequence += 1
            send(f"SAMPLE {sequence} {1900 + sequence % 100}")
            sequence = (sequence + 1) & 0xFFFFFFFF
            next_sample = time.monotonic() + PERIOD


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unresponsive", action="store_true")
    parser.add_argument("--ignore-pause", action="store_true")
    parser.add_argument("--skip-sample", action="store_true")
    args = parser.parse_args()
    master, slave = pty.openpty()
    try:
        tty.setraw(slave)
        print(os.ttyname(slave), flush=True)
        serve(master, args)
    except KeyboardInterrupt:
        pass
    finally:
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    main()
