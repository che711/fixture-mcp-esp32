#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "cJSON.h"
#include "schema.h"

/* JSON-RPC 2.0 error codes. -320xx are fixture-specific. */
enum {
    RPC_OK = 0,
    RPC_ERR_PARSE = -32700,
    RPC_ERR_INVALID_REQUEST = -32600,
    RPC_ERR_METHOD_NOT_FOUND = -32601, /* not on the allowlist */
    RPC_ERR_INVALID_PARAMS = -32602,   /* schema check failed */
    RPC_ERR_INTERNAL = -32603,
    RPC_ERR_FORBIDDEN = -32001,        /* safety limit: pin not allowed, etc. */
    RPC_ERR_TIMEOUT = -32002,
    RPC_ERR_NO_SESSION = -32003,
    RPC_ERR_HARDWARE = -32004,
    RPC_ERR_AUTH = -32005,
};

typedef struct {
    bool open;
    int64_t opened_us;
    char client[33];
} rpc_session_t;

typedef struct {
    rpc_session_t *session;
    int64_t deadline_us; /* esp_timer_get_time() value the tool must finish by */
} tool_ctx_t;

/* A tool fills result (a JSON object) and returns RPC_OK,
 * or returns an error code and writes a message into err. */
typedef int (*tool_fn_t)(const tool_args_t *args, tool_ctx_t *ctx, cJSON *result, char *err, size_t err_len);

typedef struct {
    const char *name;
    const char *description;
    const arg_spec_t *args;
    size_t nargs;
    tool_fn_t fn;
    bool needs_session;
} tool_def_t;

/* Handles one request line. Returns a malloc'ed response line without the
 * trailing newline; the caller frees it. */
char *rpc_handle_line(const char *line, size_t len, rpc_session_t *session);

/* Builds an error response with id = null (for framing errors). */
char *rpc_error_response(int code, const char *message);

const tool_def_t *const *rpc_tools(size_t *count);

/* Milliseconds left until the deadline, never negative. */
int32_t tool_ms_left(const tool_ctx_t *ctx);
