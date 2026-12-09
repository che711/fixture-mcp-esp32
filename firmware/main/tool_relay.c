#include <stdatomic.h>
#include <stdio.h>
#include "driver/gpio.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "pins.h"
#include "sdkconfig.h"
#include "tools.h"

static const char *TAG = "relay";

#if CONFIG_FIXTURE_RELAY_ACTIVE_HIGH
#define RELAY_ON_LEVEL 1
#else
#define RELAY_ON_LEVEL 0
#endif
#define RELAY_OFF_LEVEL (!RELAY_ON_LEVEL)

static atomic_bool s_on[PINS_MAX_RELAY];
static esp_timer_handle_t s_auto_off[PINS_MAX_RELAY];

static void relay_off(int idx)
{
    gpio_set_level(pins_get()->relay[idx], RELAY_OFF_LEVEL);
    atomic_store(&s_on[idx], false);
}

/* Runs in the esp_timer task: only a register write and an atomic store. */
static void auto_off_cb(void *arg)
{
    int idx = (int)(intptr_t)arg;
    relay_off(idx);
    ESP_LOGW(TAG, "relay %d switched off: max on-time reached", idx);
}

esp_err_t relay_tools_init(void)
{
    const pin_map_t *m = pins_get();
    for (int i = 0; i < m->relay_count; i++) {
        int pin = m->relay[i];
        /* Level first, then output: the relay must not click on at boot. */
        gpio_set_level(pin, RELAY_OFF_LEVEL);
        gpio_config_t cfg = {
            .pin_bit_mask = 1ULL << pin,
            .mode = GPIO_MODE_INPUT_OUTPUT,
            .pull_up_en = GPIO_PULLUP_DISABLE,
            .pull_down_en = GPIO_PULLDOWN_DISABLE,
            .intr_type = GPIO_INTR_DISABLE,
        };
        ESP_RETURN_ON_ERROR(gpio_config(&cfg), TAG, "GPIO%d", pin);
        relay_off(i);

        const esp_timer_create_args_t targs = {
            .callback = auto_off_cb,
            .arg = (void *)(intptr_t)i,
            .name = "relay_off",
        };
        ESP_RETURN_ON_ERROR(esp_timer_create(&targs, &s_auto_off[i]), TAG, "timer");
    }
    return ESP_OK;
}

void relay_tools_rollback(void)
{
    const pin_map_t *m = pins_get();
    for (int i = 0; i < m->relay_count; i++) {
        esp_timer_stop(s_auto_off[i]);
        relay_off(i);
    }
}

static const char *const state_values[] = {"off", "on", NULL};

static const arg_spec_t relay_args[] = {
    {.name = "relay", .type = ARG_INT, .required = true, .min = 0, .max = PINS_MAX_RELAY - 1, .doc = "Relay index"},
    {.name = "state", .type = ARG_ENUM, .required = true, .enum_values = state_values,
     .doc = "Target state; calling twice with the same state changes nothing"},
};

static int relay_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int idx = a->v[0].i;
    bool on = a->v[1].i == 1;
    if (idx >= pins_get()->relay_count) {
        snprintf(err, err_len, "relay %d does not exist (have %d)", idx, pins_get()->relay_count);
        return RPC_ERR_FORBIDDEN;
    }

    esp_timer_stop(s_auto_off[idx]);
    if (on) {
        gpio_set_level(pins_get()->relay[idx], RELAY_ON_LEVEL);
        atomic_store(&s_on[idx], true);
#if CONFIG_FIXTURE_RELAY_MAX_ON_S > 0
        esp_timer_start_once(s_auto_off[idx], (uint64_t)CONFIG_FIXTURE_RELAY_MAX_ON_S * 1000000ULL);
#endif
    } else {
        relay_off(idx);
    }

    cJSON_AddNumberToObject(res, "relay", idx);
    cJSON_AddStringToObject(res, "state", atomic_load(&s_on[idx]) ? "on" : "off");
    cJSON_AddNumberToObject(res, "auto_off_s", on ? CONFIG_FIXTURE_RELAY_MAX_ON_S : 0);
    return RPC_OK;
}

const tool_def_t tool_relay_toggle = {
    .name = "relay_toggle",
    .description = "Switch a relay (power of the device under test) on or off",
    .args = relay_args,
    .nargs = 2,
    .fn = relay_fn,
    .needs_session = true,
};
