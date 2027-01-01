# ESP32 FreeRTOS Test Automation

ESP32 firmware and Linux-based test automation for ADC acquisition, serial telemetry, fault detection and recovery.

The original hardware setup consisted of an ESP32 DevKitC running ESP-IDF and FreeRTOS, connected to a Raspberry Pi running Ubuntu Server 24.04 LTS (64-bit). The Raspberry Pi operated headlessly over wired Ethernet with SSH access.

This repository contains a reconstructed implementation of the original bench workflow.

## System Architecture

```text
          Ethernet / SSH             USB / UART
Operator <-------------> Raspberry Pi <----------> ESP32 DevKitC
                         Ubuntu Server                 |
                         Python / Bash           ADC -> Queue -> UART
```

## Hardware and Software

| Component | Configuration |
|---|---|
| Microcontroller | ESP32 DevKitC |
| Host | Raspberry Pi |
| Operating system | Ubuntu Server 24.04 LTS |
| Firmware framework | ESP-IDF v5.4.3 |
| RTOS | FreeRTOS |
| Communication | USB serial, UART |
| Network | Ethernet, SSH |
| Host scripting | Python, Bash |
| Service management | systemd |

## Firmware Implementation

ADC acquisition and UART communication run in separate FreeRTOS tasks to avoid blocking the acquisition loop during serial operations.

- Periodic acquisition using `vTaskDelayUntil()`.
- Nominal sampling period of 50 ms (20 Hz).
- Eight-entry FreeRTOS queue for sample transfer.
- Event group for acquisition control.
- 12-bit ADC acquisition through ADC1.
- Unsigned 32-bit sequence counter for detecting missing samples.
- UART communication at 115200 baud, 8N1.

The acquisition task increments the sequence counter before each conversion. Failed ADC conversions or full-queue conditions can therefore be detected by discontinuities in the received sequence.

Acquisition remains disabled after startup until a command is received from the host.

## Serial Protocol

Records are ASCII encoded and newline terminated.

| Direction | Record |
|---|---|
| Host to ESP32 | `RESUME <token>` |
| Host to ESP32 | `PAUSE <token>` |
| ESP32 to host | `ACK <command> <token>` |
| ESP32 to host | `SAMPLE <sequence> <raw_adc>` |

Command acknowledgments include the original token so the host can associate each response with its corresponding request.

ADC readings are represented as raw values between 0 and 4095.

## Host Test Automation

The Python verifier uses Linux serial interfaces through the standard library.

The Bash wrapper handles:

- Serial device validation.
- Exclusive device locking.
- Test execution deadlines.
- Timestamped logging.
- Pass/fail exit codes.

A Python pseudo-terminal (PTY) emulator allows the host verification logic to be tested independently of the ESP32.

## Verification

| Test | Acceptance criteria |
|---|---|
| Nominal telemetry | Six consecutive valid samples within 3 s |
| Acquisition interruption | No telemetry during a 300 ms post-ACK window |
| Acquisition recovery | Six valid samples after resume |
| Sequence integrity | Reject missing or nonconsecutive samples |
| Missing serial device | Return exit code 2 |
| Execution timeout | Return exit code 124 |

### Timing Configuration

| Parameter | Configured value |
|---|---|
| ADC sampling period | 50 ms |
| Nominal sampling frequency | 20 Hz |
| Expected span between six consecutive samples | 250 ms |
| Interruption observation window | 300 ms |
| Sample collection deadline | 3 s |
| Overall test deadline | 12 s |

The timing values above are firmware settings and test acceptance criteria, rather than measured hardware performance.

### Software Verification

The host regression suite passed all six tests. Both GitHub Actions jobs also completed successfully.

| Verification | Result |
|---|---|
| Python regression tests | 6/6 passed |
| ESP-IDF firmware compilation | Passed |
| Ubuntu host CI | Passed |
| Physical hardware implementation | Completed in original project |
| Hardware verification of repository revision | Pending |

## Build and Flash

Target: ESP32 DevKitC with a classic ESP32 module.

For analog input testing, connect a 10 kΩ potentiometer between 3V3 and GND, with the wiper connected to GPIO34 (ADC1 channel 6).

```bash
source ~/esp/esp-idf/export.sh
idf.py -C firmware set-target esp32
idf.py -C firmware build
idf.py -C firmware -p /dev/ttyUSB0 flash
```

Check the available serial devices:

```bash
ls -l /dev/serial/by-id/
```

Replace `/dev/ttyUSB0` with the corresponding device path.

## Test Execution

With the ESP32 connected:

```bash
bash scripts/run_tests.sh --port /dev/ttyUSB0 --case nominal
bash scripts/run_tests.sh --port /dev/ttyUSB0 --case dropout
```

Test logs are stored in timestamped directories under `runs/`.

### Host-Side Testing Without Hardware

Start the serial emulator:

```bash
python3 host/virtual_board.py
```

Use the PTY path printed by the emulator in a second terminal:

```bash
bash scripts/run_tests.sh --port /dev/pts/3 --case nominal
bash scripts/run_tests.sh --port /dev/pts/3 --case dropout
```

Run the regression suite:

```bash
python3 -m unittest discover -s tests -v
```

No external Python packages are required.

## Headless Linux Configuration

The Raspberry Pi can execute tests remotely through SSH.

```bash
ssh YOUR_USER@HOST_IP
cd ~/esp32-freertos-test-automation
```

Install the systemd user service:

```bash
mkdir -p ~/.config/systemd/user ~/.config/esp32-test
cp systemd/esp32-test.service ~/.config/systemd/user/
cp systemd/bench.env.example ~/.config/esp32-test/bench.env
```

Configure `ESP32_PORT` in the environment file, then execute:

```bash
systemctl --user daemon-reload
systemctl --user start esp32-test.service
journalctl --user -u esp32-test.service -n 50 --no-pager
```

Transfer the recorded logs:

```bash
scp -r YOUR_USER@HOST_IP:~/esp32-freertos-test-automation/runs ./esp32-bench-runs
```

## Repository Structure

```text
.
├── .github/workflows/
│   └── verify.yml
├── firmware/
│   ├── CMakeLists.txt
│   ├── sdkconfig.defaults
│   └── main/
│       ├── CMakeLists.txt
│       └── main.c
├── host/
│   ├── check_telemetry.py
│   └── virtual_board.py
├── scripts/
│   └── run_tests.sh
├── systemd/
│   ├── bench.env.example
│   └── esp32-test.service
├── tests/
│   └── test_runner.py
├── .gitignore
└── README.md
```

## Limitations

- ADC measurements are not calibrated to voltage.
- The interruption test uses commanded acquisition pauses rather than physical USB disconnection.
- Sequence continuity is evaluated within individual capture windows.
- CI verifies firmware compilation and host-side functionality without physical hardware.

## Author

Salam Khalaf
