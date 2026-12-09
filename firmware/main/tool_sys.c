#include <stdio.h>
#include <string.h>
#include "esp_app_desc.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "pins.h"
#include "safety.h"
#include "sdkconfig.h"
#include "tools.h"

/* Comparison time does not depend on where the strings differ. */
static bool token_equal(const char *a, size_t alen, const char *b)
{
    size_t blen = strlen(b);
    unsigned diff = alen ^ blen;
    for (size_t i = 0; i < alen; i++) {
        diff |= (unsigned char)a[i] ^ (unsigned char)b[i % (blen ? blen : 1)];
    }
    return diff == 0;
}

/* ---- session_open ---- */

static const arg_spec_t open_args[] = {
    {.name = "token", .type = ARG_STR, .min = 0, .max = 64, .doc = "Required if the firmware has a token configured"},
    {.name = "client", .type = ARG_STR, .min = 0, .max = 32, .doc = "Free-form client name for the log"},
};

static int open_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    const char *expected = CONFIG_FIXTURE_AUTH_TOKEN;
    if (expected[0] != '\0') {
        if (!a->v[0].present || !token_equal(a->v[0].s, a->v[0].len, expected)) {
            snprintf(err, err_len, "invalid token");
            return RPC_ERR_AUTH;
        }
    }
    /* Every run starts from the same known state. */
    safety_rollback("session_open");

    rpc_session_t *s = ctx->session;
    s->open = true;
    s->opened_us = esp_timer_get_time();
    strlcpy(s->client, a->v[1].present ? a->v[1].s : "", sizeof(s->client));

    cJSON_AddStringToObject(res, "firmware", esp_app_get_description()->version);
    cJSON_AddNumberToObject(res, "idle_timeout_s", CONFIG_FIXTURE_IDLE_TIMEOUT_S);
    cJSON_AddNumberToObject(res, "run_timeout_s", CONFIG_FIXTURE_RUN_TIMEOUT_S);
    cJSON_AddNumberToObject(res, "cmd_timeout_ms", CONFIG_FIXTURE_CMD_TIMEOUT_MS);
    return RPC_OK;
}

const tool_def_t tool_session_open = {
    .name = "session_open",
    .description = "Start a run: checks the token and resets the fixture to its initial state",
    .args = open_args,
    .nargs = 2,
    .fn = open_fn,
    .needs_session = false,
};

/* ---- ping ---- */

static int ping_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    cJSON_AddNumberToObject(res, "uptime_ms", (double)(esp_timer_get_time() / 1000));
    cJSON_AddBoolToObject(res, "session", ctx->session->open);
    return RPC_OK;
}

const tool_def_t tool_ping = {
    .name = "ping",
    .description = "Heartbeat; keeps the session alive",
    .args = NULL,
    .nargs = 0,
    .fn = ping_fn,
    .needs_session = false,
};

/* ---- describe ---- */

static int describe_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    size_t n;
    const tool_def_t *const *tools = rpc_tools(&n);
    cJSON *arr = cJSON_AddArrayToObject(res, "tools");
    for (size_t i = 0; i < n; i++) {
        cJSON *t = cJSON_CreateObject();
        cJSON_AddStringToObject(t, "name", tools[i]->name);
        cJSON_AddStringToObject(t, "description", tools[i]->description);
        cJSON_AddBoolToObject(t, "needs_session", tools[i]->needs_session);
        cJSON_AddItemToObject(t, "params", schema_to_json(tools[i]->args, tools[i]->nargs));
        cJSON_AddItemToArray(arr, t);
    }
    return RPC_OK;
}

const tool_def_t tool_describe = {
    .name = "describe",
    .description = "List all methods with their parameter schemas (JSON Schema)",
    .args = NULL,
    .nargs = 0,
    .fn = describe_fn,
    .needs_session = false,
};

/* ---- sys_info ---- */

static cJSON *int_array(const int *v, int n)
{
    return cJSON_CreateIntArray(v, n);
}

static int info_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    const esp_app_desc_t *app = esp_app_get_description();
    const pin_map_t *m = pins_get();

    cJSON_AddStringToObject(res, "firmware", app->version);
    cJSON_AddStringToObject(res, "idf", app->idf_ver);
    cJSON_AddNumberToObject(res, "uptime_ms", (double)(esp_timer_get_time() / 1000));
    cJSON_AddNumberToObject(res, "free_heap", esp_get_free_heap_size());
    cJSON_AddNumberToObject(res, "rollbacks", safety_rollback_count());

    cJSON *pins = cJSON_AddObjectToObject(res, "pins");
    cJSON_AddItemToObject(pins, "gpio", int_array(m->gpio, m->gpio_count));
    cJSON_AddItemToObject(pins, "relay", int_array(m->relay, m->relay_count));
    cJSON_AddItemToObject(pins, "adc", int_array(m->adc, m->adc_count));
    cJSON_AddNumberToObject(pins, "uart_tx", m->uart_tx);
    cJSON_AddNumberToObject(pins, "uart_rx", m->uart_rx);
    cJSON_AddNumberToObject(pins, "i2c_sda", m->i2c_sda);
    cJSON_AddNumberToObject(pins, "i2c_scl", m->i2c_scl);

    cJSON *limits = cJSON_AddObjectToObject(res, "limits");
    cJSON_AddNumberToObject(limits, "gpio_drive_cap", CONFIG_FIXTURE_GPIO_DRIVE_CAP);
    cJSON_AddNumberToObject(limits, "relay_max_on_s", CONFIG_FIXTURE_RELAY_MAX_ON_S);
    cJSON_AddNumberToObject(limits, "cmd_timeout_ms", CONFIG_FIXTURE_CMD_TIMEOUT_MS);
    cJSON_AddNumberToObject(limits, "idle_timeout_s", CONFIG_FIXTURE_IDLE_TIMEOUT_S);
    cJSON_AddNumberToObject(limits, "run_timeout_s", CONFIG_FIXTURE_RUN_TIMEOUT_S);
    cJSON_AddNumberToObject(limits, "uart_baud", CONFIG_FIXTURE_UART_BAUD);
    return RPC_OK;
}

const tool_def_t tool_sys_info = {
    .name = "sys_info",
    .description = "Firmware version, uptime, pin map and safety limits",
    .args = NULL,
    .nargs = 0,
    .fn = info_fn,
    .needs_session = false,
};

/* ---- reset_state ---- */

static int reset_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    safety_rollback("reset_state");
    cJSON_AddNumberToObject(res, "rollbacks", safety_rollback_count());
    return RPC_OK;
}

const tool_def_t tool_reset_state = {
    .name = "reset_state",
    .description = "Return all pins and relays to the initial state",
    .args = NULL,
    .nargs = 0,
    .fn = reset_fn,
    .needs_session = true,
};

/* ---- session_close ---- */

static int close_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    safety_rollback("session_close");
    ctx->session->open = false;
    cJSON_AddNumberToObject(res, "duration_ms",
                            (double)((esp_timer_get_time() - ctx->session->opened_us) / 1000));
    return RPC_OK;
}

const tool_def_t tool_session_close = {
    .name = "session_close",
    .description = "End the run: rolls the fixture back to its initial state",
    .args = NULL,
    .nargs = 0,
    .fn = close_fn,
    .needs_session = true,
};
