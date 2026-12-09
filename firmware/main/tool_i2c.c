#include <stdio.h>
#include "driver/i2c_master.h"
#include "esp_check.h"
#include "pins.h"
#include "sdkconfig.h"
#include "tools.h"

static const char *TAG = "i2c";

#define PROBE_TIMEOUT_MS 20

static i2c_master_bus_handle_t s_bus;

esp_err_t i2c_tools_init(void)
{
    const pin_map_t *m = pins_get();
    const i2c_master_bus_config_t cfg = {
        .i2c_port = -1,
        .sda_io_num = m->i2c_sda,
        .scl_io_num = m->i2c_scl,
        .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
        .flags.enable_internal_pullup = true,
    };
    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&cfg, &s_bus), TAG, "bus");
    return ESP_OK;
}

static const arg_spec_t scan_args[] = {
    {.name = "first", .type = ARG_INT, .min = 0x08, .max = 0x77, .def = 0x08, .doc = "First 7-bit address"},
    {.name = "last", .type = ARG_INT, .min = 0x08, .max = 0x77, .def = 0x77, .doc = "Last 7-bit address"},
};

static int scan_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int first = a->v[0].i;
    int last = a->v[1].i;
    if (first > last) {
        snprintf(err, err_len, "'first' must not be greater than 'last'");
        return RPC_ERR_INVALID_PARAMS;
    }

    cJSON *found = cJSON_AddArrayToObject(res, "addresses");
    for (int addr = first; addr <= last; addr++) {
        if (tool_ms_left(ctx) < PROBE_TIMEOUT_MS * 2) {
            snprintf(err, err_len, "scan stopped at 0x%02x: command timeout", addr);
            return RPC_ERR_TIMEOUT;
        }
        esp_err_t r = i2c_master_probe(s_bus, addr, PROBE_TIMEOUT_MS);
        if (r == ESP_OK) {
            cJSON_AddItemToArray(found, cJSON_CreateNumber(addr));
        } else if (r == ESP_ERR_TIMEOUT) {
            /* SCL or SDA held low: usually no pull-ups or a stuck device. */
            snprintf(err, err_len, "bus timeout at 0x%02x: check pull-ups and wiring", addr);
            return RPC_ERR_HARDWARE;
        }
    }
    cJSON_AddNumberToObject(res, "first", first);
    cJSON_AddNumberToObject(res, "last", last);
    return RPC_OK;
}

const tool_def_t tool_i2c_scan = {
    .name = "i2c_scan",
    .description = "Scan the I2C bus and return the 7-bit addresses that answered",
    .args = scan_args,
    .nargs = 2,
    .fn = scan_fn,
    .needs_session = true,
};
