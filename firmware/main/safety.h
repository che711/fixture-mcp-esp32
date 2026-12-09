#pragma once

#include <stdint.h>
#include "esp_err.h"

/* Initialises all tool hardware and puts it into the safe initial state:
 * relays off, GPIO pins as floating inputs, UART buffers empty. */
esp_err_t safety_init(void);

/* Returns every pin and relay to the initial state. Called after a run,
 * on a lost connection, on idle/run timeout and on a command timeout. */
void safety_rollback(const char *reason);

/* Number of rollbacks since boot (reported in sys_info). */
uint32_t safety_rollback_count(void);
