# ESP32 FreeRTOS test automation

ESP32 firmware and a Linux-side test runner for checking ADC telemetry, serial communication and recovery after an acquisition interruption.

The original bench used an ESP32 DevKitC with ESP-IDF and FreeRTOS, and a Raspberry Pi running Ubuntu Server 24.04 LTS (64-bit), connected to the network over Ethernet and accessed through SSH. The code here is a reconstruction of the bench workflow; original hardware photos and test captures are not included yet.

## Implementation

```text
                     Ethernet / SSH        USB serial (115200, 8N1)
Operator  <------------------------>  Raspberry Pi  <-------------->  ESP32
                                     Ubuntu Server                     |
                                     Python / Bash              ADC -> queue -> UART
```

- ADC acquisition and serial I/O run in separate FreeRTOS tasks. The ADC task uses `vTaskDelayUntil()` to schedule conversions every 50 ms.
- The sample queue holds eight entries. A failed conversion or a full queue causes a sequence gap rather than blocking the acquisition task.
- A FreeRTOS event group controls acquisition. The ESP32 boots with acquisition disabled and waits for a host command.
- The host verifier uses the Linux serial interface and Python's standard library. The Bash wrapper handles the overall deadline, device locking and per-run logs.

### Serial protocol

The UART runs at 115200 baud, 8N1. Records are ASCII and newline-terminated.

| Direction | Record |
| --- | --- |
| Host → ESP32 | `RESUME <token>` |
| Host → ESP32 | `PAUSE <token>` |
| ESP32 → host | `ACK <command> <token>` |
| ESP32 → host | `SAMPLE <sequence> <raw_adc>` |

The command token is echoed in the acknowledgment so the host can match it to the request. The sample sequence is an unsigned 32-bit counter; ADC values are raw 12-bit counts (0–4095).

## Test cases

| Case | Expected behavior |
| --- | --- |
| Nominal | Six consecutive valid samples within 3 s |
| Acquisition interruption | Six samples, pause ACK, no samples for 300 ms, resume ACK, six more samples |
| Sequence gap | Reject nonconsecutive samples within a capture window |
| PAUSE ignored | Reject telemetry received during the post-ACK silence window |
| Missing serial device | Exit with code 2 |
| Unresponsive device | Runner exits with code 124 when its deadline expires |

The six host regression tests passed using the Python PTY emulator on Linux. Firmware build and physical rerun of this revision are pending. The 50 ms acquisition period is a configured target, not a measured timing result.

## Run without the board

Start the serial emulator:

```bash
python3 host/virtual_board.py
```

In a second terminal, use the device path printed by the emulator (e.g. `/dev/pts/3`):

```bash
bash scripts/run_tests.sh --port /dev/pts/3 --case nominal
bash scripts/run_tests.sh --port /dev/pts/3 --case dropout
```

Run the regression suite:

```bash
python3 -m unittest discover -s tests -v
```

No external Python packages are needed. The runner requires Linux, Bash, GNU coreutils and `flock` (util-linux).

## Build and flash

Target: classic ESP32 DevKitC (e.g. ESP32-WROOM-32). For this revision, connect a 10 kΩ potentiometer between 3V3 and GND, with the wiper on GPIO34 (ADC1 channel 6). Keep the input within the 3.3 V domain.

ESP-IDF v5.4.3:

```bash
source ~/esp/esp-idf/export.sh
idf.py -C firmware set-target esp32
idf.py -C firmware build
ls -l /dev/serial/by-id/
idf.py -C firmware -p /dev/ttyUSB0 flash
```

Use the actual serial device path, preferably its `/dev/serial/by-id/` symlink. If access is denied, check serial device permissions (usually the `dialout` group on Ubuntu). Close any serial monitor before testing.

```bash
bash scripts/run_tests.sh --port /dev/ttyUSB0 --case nominal
bash scripts/run_tests.sh --port /dev/ttyUSB0 --case dropout
```

Logs are saved under `runs/`. Exit codes: 0 pass, 1 verification or runtime failure, 2 invalid input, 124 overall deadline.

## Headless test runner

The systemd user service runs the dropout test once. With the repository at `~/esp32-freertos-test-automation` on the Ubuntu host:

```bash
ssh YOUR_USER@HOST_IP
cd ~/esp32-freertos-test-automation
mkdir -p ~/.config/systemd/user ~/.config/esp32-test
cp systemd/esp32-test.service ~/.config/systemd/user/
cp systemd/bench.env.example ~/.config/esp32-test/bench.env
```

Set `ESP32_PORT` in the copied environment file, then:

```bash
systemctl --user daemon-reload
systemctl --user start esp32-test.service
journalctl --user -u esp32-test.service -n 50 --no-pager
```

Retrieve the saved logs from another machine:

```bash
scp -r YOUR_USER@HOST_IP:~/esp32-freertos-test-automation/runs ./esp32-bench-runs
```

## Notes

- ADC readings are not calibrated to voltage.
- The dropout test checks a commanded pause and recovery, not a physical USB disconnection.
- Sequence continuity is checked within each capture window; it is not checked across pause/resume.
- UART0 may carry ROM boot messages even with the application console disabled.
- CI is configured to run host tests and build the firmware; it does not flash a board.
