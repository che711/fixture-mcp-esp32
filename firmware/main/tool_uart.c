#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "driver/uart.h"
#include "esp_check.h"
#include "freertos/FreeRTOS.h"
#include "pins.h"
#include "sdkconfig.h"
#include "tools.h"

static const char *TAG = "uart";

#define UART_PORT      ((uart_port_t)CONFIG_FIXTURE_UART_PORT)
#define UART_RX_BUF    2048
#define SEND_MAX_BYTES 256
#define READ_MAX_BYTES 1024
#define READ_MAX_MS    5000

esp_err_t uart_tools_init(void)
{
    const pin_map_t *m = pins_get();
    const uart_config_t cfg = {
        .baud_rate = CONFIG_FIXTURE_UART_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_RETURN_ON_ERROR(uart_driver_install(UART_PORT, UART_RX_BUF, 0, 0, NULL, 0), TAG, "install");
    ESP_RETURN_ON_ERROR(uart_param_config(UART_PORT, &cfg), TAG, "config");
    ESP_RETURN_ON_ERROR(uart_set_pin(UART_PORT, m->uart_tx, m->uart_rx, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE),
                        TAG, "pins");
    return ESP_OK;
}

void uart_tools_rollback(void)
{
    uart_flush_input(UART_PORT);
}

static int hex_nibble(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

/* ---- uart_send ---- */

static const char *const encoding_values[] = {"text", "hex", NULL};

static const arg_spec_t send_args[] = {
    {.name = "data", .type = ARG_STR, .required = true, .min = 1, .max = SEND_MAX_BYTES * 2,
     .doc = "Payload, up to 256 bytes after decoding"},
    {.name = "encoding", .type = ARG_ENUM, .enum_values = encoding_values, .def = 0},
};

static int send_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    const char *data = a->v[0].s;
    size_t len = a->v[0].len;
    uint8_t buf[SEND_MAX_BYTES];
    size_t n = 0;

    if (a->v[1].i == 1) {
        if (len % 2 != 0) {
            snprintf(err, err_len, "hex data must have an even length");
            return RPC_ERR_INVALID_PARAMS;
        }
        for (size_t i = 0; i < len; i += 2) {
            int hi = hex_nibble(data[i]), lo = hex_nibble(data[i + 1]);
            if (hi < 0 || lo < 0) {
                snprintf(err, err_len, "data is not valid hex");
                return RPC_ERR_INVALID_PARAMS;
            }
            buf[n++] = (uint8_t)(hi << 4 | lo);
        }
    } else {
        if (len > SEND_MAX_BYTES) {
            snprintf(err, err_len, "text data is longer than %d bytes", SEND_MAX_BYTES);
            return RPC_ERR_INVALID_PARAMS;
        }
        memcpy(buf, data, len);
        n = len;
    }

    int written = uart_write_bytes(UART_PORT, buf, n);
    if (written != (int)n ||
        uart_wait_tx_done(UART_PORT, pdMS_TO_TICKS(tool_ms_left(ctx))) != ESP_OK) {
        snprintf(err, err_len, "UART write failed");
        return RPC_ERR_HARDWARE;
    }
    cJSON_AddNumberToObject(res, "bytes", (double)n);
    return RPC_OK;
}

const tool_def_t tool_uart_send = {
    .name = "uart_send",
    .description = "Send bytes to the device under test over UART",
    .args = send_args,
    .nargs = 2,
    .fn = send_fn,
    .needs_session = true,
};

/* ---- uart_read ---- */

static const arg_spec_t read_args[] = {
    {.name = "max_bytes", .type = ARG_INT, .min = 1, .max = READ_MAX_BYTES, .def = 256},
    {.name = "timeout_ms", .type = ARG_INT, .min = 0, .max = READ_MAX_MS, .def = 500,
     .doc = "How long to wait for data; capped by the command timeout"},
};

static int read_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int max_bytes = a->v[0].i;
    int timeout_ms = a->v[1].i;
    int left = tool_ms_left(ctx) - 50; /* keep a margin to build the reply */
    if (timeout_ms > left) {
        timeout_ms = left > 0 ? left : 0;
    }

    uint8_t *buf = malloc(max_bytes);
    char *hex = malloc(max_bytes * 2 + 1);
    if (!buf || !hex) {
        free(buf);
        free(hex);
        snprintf(err, err_len, "out of memory");
        return RPC_ERR_INTERNAL;
    }

    int n = uart_read_bytes(UART_PORT, buf, max_bytes, pdMS_TO_TICKS(timeout_ms));
    if (n < 0) {
        free(buf);
        free(hex);
        snprintf(err, err_len, "UART read failed");
        return RPC_ERR_HARDWARE;
    }

    bool printable = true;
    for (int i = 0; i < n; i++) {
        snprintf(hex + i * 2, 3, "%02x", buf[i]);
        if (!(isprint(buf[i]) || buf[i] == '\r' || buf[i] == '\n' || buf[i] == '\t')) {
            printable = false;
        }
    }
    hex[n * 2] = '\0';

    cJSON_AddNumberToObject(res, "bytes", n);
    cJSON_AddStringToObject(res, "hex", hex);
    if (printable) {
        char *text = (char *)hex; /* reuse: n + 1 <= 2n + 1 */
        memcpy(text, buf, n);
        text[n] = '\0';
        cJSON_AddStringToObject(res, "text", text);
    } else {
        cJSON_AddNullToObject(res, "text");
    }
    free(buf);
    free(hex);
    return RPC_OK;
}

const tool_def_t tool_uart_read = {
    .name = "uart_read",
    .description = "Read bytes from the device under test (response or log). "
                   "Returns hex always and text when every byte is printable",
    .args = read_args,
    .nargs = 2,
    .fn = read_fn,
    .needs_session = true,
};
