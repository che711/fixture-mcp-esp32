#pragma once

#include "esp_err.h"

/* Starts the JSON-RPC server task: newline-delimited JSON over TCP,
 * one client at a time. On disconnect, idle timeout or run timeout an
 * open session is closed and the fixture state is rolled back. */
esp_err_t rpc_server_start(void);
