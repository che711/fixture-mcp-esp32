#include "safety.h"

#include "esp_check.h"
#include "esp_log.h"
#include "tools.h"

static const char *TAG = "safety";

static uint32_t s_rollbacks;

esp_err_t safety_init(void)
{
    /* Relays first: the device under test must be unpowered as early as possible. */
    ESP_RETURN_ON_ERROR(relay_tools_init(), TAG, "relay init");
    ESP_RETURN_ON_ERROR(gpio_tools_init(), TAG, "gpio init");
    ESP_RETURN_ON_ERROR(uart_tools_init(), TAG, "uart init");
    ESP_RETURN_ON_ERROR(adc_tools_init(), TAG, "adc init");
    ESP_RETURN_ON_ERROR(i2c_tools_init(), TAG, "i2c init");
    return ESP_OK;
}

void safety_rollback(const char *reason)
{
    relay_tools_rollback();
    gpio_tools_rollback();
    uart_tools_rollback();
    s_rollbacks++;
    ESP_LOGW(TAG, "state rolled back: %s", reason);
}

uint32_t safety_rollback_count(void)
{
    return s_rollbacks;
}
