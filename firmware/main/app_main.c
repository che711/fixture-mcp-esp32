#include "esp_log.h"
#include "esp_ota_ops.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "net_wifi.h"
#include "nvs_flash.h"
#include "pins.h"
#include "rpc_server.h"
#include "safety.h"

static const char *TAG = "app";

/* Stops here forever: an unsafe configuration must not serve requests. */
static void halt(const char *why)
{
    ESP_LOGE(TAG, "fixture halted: %s", why);
    for (;;) {
        vTaskDelay(portMAX_DELAY);
    }
}

void app_main(void)
{
    /* 1. Pin map and safe state come first, before the network is up. */
    if (pins_init() != ESP_OK) {
        halt("unsafe pin configuration, see the log above");
    }
    if (safety_init() != ESP_OK) {
        halt("hardware init failed");
    }

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    /* 2. Network and RPC server. */
    if (net_wifi_start() != ESP_OK) {
        halt("no network");
    }
    if (rpc_server_start() != ESP_OK) {
        halt("cannot start the RPC server");
    }

    /* 3. The image booted and serves requests: keep it, cancel OTA rollback. */
    esp_ota_mark_app_valid_cancel_rollback();
    ESP_LOGI(TAG, "fixture ready");
}
