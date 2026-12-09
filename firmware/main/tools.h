#pragma once

#include "esp_err.h"
#include "rpc.h"

/* System */
extern const tool_def_t tool_session_open;
extern const tool_def_t tool_session_close;
extern const tool_def_t tool_ping;
extern const tool_def_t tool_describe;
extern const tool_def_t tool_sys_info;
extern const tool_def_t tool_reset_state;

/* Core tools */
extern const tool_def_t tool_gpio_set;
extern const tool_def_t tool_gpio_read;
extern const tool_def_t tool_relay_toggle;
extern const tool_def_t tool_uart_send;
extern const tool_def_t tool_uart_read;
extern const tool_def_t tool_adc_sample;
extern const tool_def_t tool_i2c_scan;

/* Hardware init / rollback hooks, called by safety.c */
esp_err_t gpio_tools_init(void);
void gpio_tools_rollback(void);

esp_err_t relay_tools_init(void);
void relay_tools_rollback(void);

esp_err_t uart_tools_init(void);
void uart_tools_rollback(void);

esp_err_t adc_tools_init(void);

esp_err_t i2c_tools_init(void);
