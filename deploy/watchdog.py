#!/usr/bin/env python3
"""Restarts the machine if it freezes.

The chip on the motherboard restarts the computer unless somebody tells it
"still alive" within the time limit. This tells it, every ten seconds. If the
system freezes this freezes too, and the chip does its job.

Stopping the service normally switches the chip off first, so updates and
ordinary shutdowns never cause a restart.
"""
import fcntl
import os
import signal
import struct
import sys
import time

DEVICE = os.environ.get("WATCHDOG_DEVICE", "/dev/watchdog0")
SECONDS = 60
SET_TIMEOUT, GET_TIMEOUT = 0xC0045706, 0x80045707      # linux/watchdog.h


def stop(_signal, _frame):
    raise SystemExit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    device = os.open(DEVICE, os.O_WRONLY)
    try:
        try:
            fcntl.ioctl(device, SET_TIMEOUT, struct.pack("i", SECONDS))
        except OSError as error:
            print(f"cannot set {SECONDS} s, keeping the chip's own limit: {error}", flush=True)
        try:
            limit = struct.unpack("i", fcntl.ioctl(device, GET_TIMEOUT, struct.pack("i", 0)))[0]
        except OSError:
            limit = 0
        pause = min(10, limit / 3) if limit > 0 else 5
        print(f"watching through {DEVICE}, limit {limit or 'unknown'} s", flush=True)
        while True:
            os.write(device, b".")
            time.sleep(pause)
    finally:
        os.write(device, b"V")                         # the agreed "switch off"
        os.close(device)


if __name__ == "__main__":
    sys.exit(main())
