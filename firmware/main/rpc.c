#include "rpc.h"

#include <string.h>
#include "esp_log.h"
#include "esp_timer.h"
#include "safety.h"
#include "sdkconfig.h"
#include "tools.h"

static const char *TAG = "rpc";

/* The allowlist: a method that is not in this table is rejected. */
static const tool_def_t *const s_tools[] = {
    &tool_session_open,
    &tool_session_close,
    &tool_ping,
    &tool_describe,
    &tool_sys_info,
    &tool_reset_state,
    &tool_gpio_set,
    &tool_gpio_read,
    &tool_relay_toggle,
    &tool_uart_send,
    &tool_uart_read,
    &tool_adc_sample,
    &tool_i2c_scan,
};

const tool_def_t *const *rpc_tools(size_t *count)
{
    *count = sizeof(s_tools) / sizeof(s_tools[0]);
    return s_tools;
}

int32_t tool_ms_left(const tool_ctx_t *ctx)
{
    int64_t left = (ctx->deadline_us - esp_timer_get_time()) / 1000;
    return left > 0 ? (int32_t)left : 0;
}

static const tool_def_t *find_tool(const char *name)
{
    for (size_t i = 0; i < sizeof(s_tools) / sizeof(s_tools[0]); i++) {
        if (strcmp(s_tools[i]->name, name) == 0) {
            return s_tools[i];
        }
    }
    return NULL;
}

static char *finish(cJSON *resp)
{
    char *out = cJSON_PrintUnformatted(resp);
    cJSON_Delete(resp);
    return out;
}

static cJSON *new_response(const cJSON *id)
{
    cJSON *resp = cJSON_CreateObject();
    cJSON_AddStringToObject(resp, "jsonrpc", "2.0");
    cJSON_AddItemToObject(resp, "id", id ? cJSON_Duplicate(id, false) : cJSON_CreateNull());
    return resp;
}

static char *error_response(const cJSON *id, int code, const char *message)
{
    cJSON *resp = new_response(id);
    cJSON *e = cJSON_AddObjectToObject(resp, "error");
    cJSON_AddNumberToObject(e, "code", code);
    cJSON_AddStringToObject(e, "message", message);
    return finish(resp);
}

char *rpc_error_response(int code, const char *message)
{
    return error_response(NULL, code, message);
}

char *rpc_handle_line(const char *line, size_t len, rpc_session_t *session)
{
    cJSON *req = cJSON_ParseWithLength(line, len);
    if (!req) {
        return error_response(NULL, RPC_ERR_PARSE, "invalid JSON");
    }

    char *out = NULL;
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(req, "id");
    const cJSON *ver = cJSON_GetObjectItemCaseSensitive(req, "jsonrpc");
    const cJSON *method = cJSON_GetObjectItemCaseSensitive(req, "method");
    const cJSON *params = cJSON_GetObjectItemCaseSensitive(req, "params");

    if (!cJSON_IsObject(req) || !cJSON_IsString(ver) || strcmp(ver->valuestring, "2.0") != 0 ||
        !cJSON_IsString(method)) {
        out = error_response(NULL, RPC_ERR_INVALID_REQUEST, "expected a JSON-RPC 2.0 request object");
        goto done;
    }
    /* Notifications (no id) are not supported: every call must get an answer for the log. */
    if (!id || !(cJSON_IsNumber(id) || cJSON_IsString(id))) {
        out = error_response(NULL, RPC_ERR_INVALID_REQUEST, "'id' must be a number or a string");
        goto done;
    }

    const tool_def_t *tool = find_tool(method->valuestring);
    if (!tool) {
        ESP_LOGW(TAG, "rejected method '%.32s': not on the allowlist", method->valuestring);
        out = error_response(id, RPC_ERR_METHOD_NOT_FOUND, "method is not on the allowlist");
        goto done;
    }
    if (tool->needs_session && !session->open) {
        out = error_response(id, RPC_ERR_NO_SESSION, "call session_open first");
        goto done;
    }

    char err[96] = {0};
    tool_args_t args;
    if (!schema_validate(params, tool->args, tool->nargs, &args, err, sizeof(err))) {
        ESP_LOGW(TAG, "%s: invalid params: %s", tool->name, err);
        out = error_response(id, RPC_ERR_INVALID_PARAMS, err);
        goto done;
    }

    int64_t start = esp_timer_get_time();
    tool_ctx_t ctx = {
        .session = session,
        .deadline_us = start + (int64_t)CONFIG_FIXTURE_CMD_TIMEOUT_MS * 1000,
    };
    cJSON *result = cJSON_CreateObject();
    int code = tool->fn(&args, &ctx, result, err, sizeof(err));
    int64_t elapsed_us = esp_timer_get_time() - start;

    if (code == RPC_OK && elapsed_us > (int64_t)CONFIG_FIXTURE_CMD_TIMEOUT_MS * 1000) {
        /* The tool overran its budget: the hardware state is no longer trusted. */
        code = RPC_ERR_TIMEOUT;
        strlcpy(err, "command timeout, state rolled back", sizeof(err));
        safety_rollback("command timeout");
    }

    ESP_LOGI(TAG, "%s -> %d (%lld us)", tool->name, code, (long long)elapsed_us);

    if (code != RPC_OK) {
        cJSON_Delete(result);
        out = error_response(id, code, err[0] ? err : "error");
        goto done;
    }

    cJSON *resp = new_response(id);
    cJSON_AddNumberToObject(result, "elapsed_us", (double)elapsed_us);
    cJSON_AddItemToObject(resp, "result", result);
    out = finish(resp);

done:
    cJSON_Delete(req);
    return out;
}
