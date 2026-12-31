#include <stdbool.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "driver/uart.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/queue.h"
#include "freertos/task.h"

#define SERIAL_PORT UART_NUM_0
#define SAMPLE_PERIOD_MS 50
#define ACQUISITION_ENABLED (1U << 0)

typedef struct {
    uint32_t sequence;
    int adc_raw;
} sample_t;

static adc_oneshot_unit_handle_t adc;
static QueueHandle_t samples;
static EventGroupHandle_t state;

static void acquire(void *unused)
{
    (void)unused;
    TickType_t next = xTaskGetTickCount();
    uint32_t sequence = 0;
    for (;;) {
        if (xEventGroupGetBits(state) & ACQUISITION_ENABLED) {
            sample_t sample = {.sequence = sequence++};
            if (adc_oneshot_read(adc, ADC_CHANNEL_6, &sample.adc_raw) == ESP_OK) {
                // A failed conversion or a full queue causes a detectable sequence gap.
                xQueueSend(samples, &sample, 0);
            }
        }
        vTaskDelayUntil(&next, pdMS_TO_TICKS(SAMPLE_PERIOD_MS));
    }
}

static void handle_command(const char *line)
{
    char command[8], extra;
    uint32_t token;
    if (sscanf(line, "%7s %" SCNu32 " %c", command, &token, &extra) != 2) {
        return;
    }

    if (strcmp(command, "PAUSE") == 0) {
        xEventGroupClearBits(state, ACQUISITION_ENABLED);
        xQueueReset(samples);
    } else if (strcmp(command, "RESUME") == 0) {
        if (!(xEventGroupGetBits(state) & ACQUISITION_ENABLED)) {
            xQueueReset(samples);
            xEventGroupSetBits(state, ACQUISITION_ENABLED);
        }
    } else {
        return;
    }

    char ack[40];
    int length = snprintf(ack, sizeof(ack), "ACK %s %" PRIu32 "\n", command, token);
    uart_write_bytes(SERIAL_PORT, ack, length);
}

static void serial_worker(void *unused)
{
    (void)unused;
    char command[48];
    size_t size = 0;
    bool overflow = false;
    for (;;) {
        uint8_t bytes[64];
        int length = uart_read_bytes(SERIAL_PORT, bytes, sizeof(bytes), pdMS_TO_TICKS(10));
        for (int i = 0; i < length; ++i) {
            if (bytes[i] == '\n') {
                if (!overflow) {
                    command[size] = '\0';
                    handle_command(command);
                }
                size = 0;
                overflow = false;
            } else if (bytes[i] != '\r') {
                if (size < sizeof(command) - 1) {
                    command[size++] = (char)bytes[i];
                } else {
                    overflow = true;
                }
            }
        }

        sample_t sample;
        while (xQueueReceive(samples, &sample, 0) == pdTRUE) {
            if (xEventGroupGetBits(state) & ACQUISITION_ENABLED) {
                char record[40];
                int count = snprintf(record, sizeof(record), "SAMPLE %" PRIu32 " %d\n",
                                     sample.sequence, sample.adc_raw);
                uart_write_bytes(SERIAL_PORT, record, count);
            }
        }
    }
}

void app_main(void)
{
    const adc_oneshot_unit_init_cfg_t adc_settings = {.unit_id = ADC_UNIT_1};
    const adc_oneshot_chan_cfg_t channel_settings = {
        .atten = ADC_ATTEN_DB_12,
        .bitwidth = ADC_BITWIDTH_12,
    };
    ESP_ERROR_CHECK(adc_oneshot_new_unit(&adc_settings, &adc));
    // On the classic ESP32, ADC1 channel 6 is GPIO34.
    ESP_ERROR_CHECK(adc_oneshot_config_channel(adc, ADC_CHANNEL_6, &channel_settings));

    const uart_config_t uart_settings = {
        .baud_rate = 115200,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_param_config(SERIAL_PORT, &uart_settings));
    ESP_ERROR_CHECK(uart_set_pin(SERIAL_PORT, 1, 3, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(SERIAL_PORT, 1024, 1024, 0, NULL, 0));

    samples = xQueueCreate(8, sizeof(sample_t));
    state = xEventGroupCreate();
    ESP_ERROR_CHECK(samples && state ? ESP_OK : ESP_ERR_NO_MEM);

    // Stay idle until the host requests a run.
    BaseType_t serial_started = xTaskCreate(serial_worker, "serial", 4096, NULL, 4, NULL);
    BaseType_t acquisition_started = xTaskCreate(acquire, "acquire", 3072, NULL, 5, NULL);
    ESP_ERROR_CHECK(serial_started == pdPASS && acquisition_started == pdPASS
                    ? ESP_OK : ESP_ERR_NO_MEM);
}
