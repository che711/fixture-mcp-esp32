#pragma once

#include "esp_err.h"

/* Connects to the Wi-Fi network from Kconfig and keeps reconnecting.
 * Blocks until the first IP address is received. */
esp_err_t net_wifi_start(void);
