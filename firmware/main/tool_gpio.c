#include <stdio.h>
#include "driver/gpio.h"
#include "esp_check.h"
#include "pins.h"
#include "sdkconfig.h"
#include "tools.h"

static const char *TAG = "gpio";

static esp_err_t set_floating_input(int pin)
{
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << pin,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    return gpio_config(&cfg);
}

esp_err_t gpio_tools_init(void)
{
    const pin_map_t *m = pins_get();
    for (int i = 0; i < m->gpio_count; i++) {
        ESP_RETURN_ON_ERROR(set_floating_input(m->gpio[i]), TAG, "GPIO%d", m->gpio[i]);
    }
    return ESP_OK;
}

void gpio_tools_rollback(void)
{
    const pin_map_t *m = pins_get();
    for (int i = 0; i < m->gpio_count; i++) {
        set_floating_input(m->gpio[i]);
    }
}

/* ---- gpio_set ---- */

static const arg_spec_t gpio_set_args[] = {
    {.name = "pin", .type = ARG_INT, .required = true, .min = 0, .max = 48, .doc = "GPIO number from the allowlist"},
    {.name = "level", .type = ARG_INT, .required = true, .min = 0, .max = 1},
};

static int gpio_set_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int pin = a->v[0].i;
    int level = a->v[1].i;
    if (!pins_is_gpio(pin)) {
        snprintf(err, err_len, "GPIO%d is not on the allowlist", pin);
        return RPC_ERR_FORBIDDEN;
    }
    /* Set the level before enabling the output, so the pin never glitches. */
    gpio_set_level(pin, level);
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << pin,
        .mode = GPIO_MODE_INPUT_OUTPUT, /* keeps read-back working */
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    if (gpio_config(&cfg) != ESP_OK ||
        gpio_set_drive_capability(pin, (gpio_drive_cap_t)CONFIG_FIXTURE_GPIO_DRIVE_CAP) != ESP_OK ||
        gpio_set_level(pin, level) != ESP_OK) {
        set_floating_input(pin);
        snprintf(err, err_len, "failed to drive GPIO%d", pin);
        return RPC_ERR_HARDWARE;
    }
    cJSON_AddNumberToObject(res, "pin", pin);
    cJSON_AddNumberToObject(res, "level", gpio_get_level(pin));
    return RPC_OK;
}

const tool_def_t tool_gpio_set = {
    .name = "gpio_set",
    .description = "Drive an allowlisted GPIO pin to 0 or 1",
    .args = gpio_set_args,
    .nargs = 2,
    .fn = gpio_set_fn,
    .needs_session = true,
};

/* ---- gpio_read ---- */

static const char *const pull_values[] = {"keep", "none", "up", "down", NULL};

static const arg_spec_t gpio_read_args[] = {
    {.name = "pin", .type = ARG_INT, .required = true, .min = 0, .max = 48, .doc = "GPIO number from the allowlist"},
    {.name = "pull", .type = ARG_ENUM, .enum_values = pull_values, .def = 0,
     .doc = "keep: do not touch the pin mode; otherwise switch to input with this pull"},
};

static int gpio_read_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int pin = a->v[0].i;
    int pull = a->v[1].i;
    if (!pins_is_gpio(pin)) {
        snprintf(err, err_len, "GPIO%d is not on the allowlist", pin);
        return RPC_ERR_FORBIDDEN;
    }
    if (pull != 0) {
        gpio_config_t cfg = {
            .pin_bit_mask = 1ULL << pin,
            .mode = GPIO_MODE_INPUT,
            .pull_up_en = pull == 2 ? GPIO_PULLUP_ENABLE : GPIO_PULLUP_DISABLE,
            .pull_down_en = pull == 3 ? GPIO_PULLDOWN_ENABLE : GPIO_PULLDOWN_DISABLE,
            .intr_type = GPIO_INTR_DISABLE,
        };
        if (gpio_config(&cfg) != ESP_OK) {
            snprintf(err, err_len, "failed to configure GPIO%d", pin);
            return RPC_ERR_HARDWARE;
        }
    }
    cJSON_AddNumberToObject(res, "pin", pin);
    cJSON_AddNumberToObject(res, "level", gpio_get_level(pin));
    return RPC_OK;
}

const tool_def_t tool_gpio_read = {
    .name = "gpio_read",
    .description = "Read the level of an allowlisted GPIO pin",
    .args = gpio_read_args,
    .nargs = 2,
    .fn = gpio_read_fn,
    .needs_session = true,
};
