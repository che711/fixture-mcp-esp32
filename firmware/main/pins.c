#include "pins.h"

#include <stdlib.h>
#include <string.h>
#include "driver/gpio.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"
#include "sdkconfig.h"

static const char *TAG = "pins";

static pin_map_t s_map;

/* ESP32-S3 pins the fixture must never drive:
 * 0, 3, 45, 46  strapping
 * 19, 20        USB D-/D+
 * 26..32        SPI flash
 * 33..37        octal PSRAM on N*R8 modules (reserved even if PSRAM is off)
 * 43, 44        UART0 console */
static bool is_reserved(int pin)
{
    static const int reserved[] = {0, 3, 45, 46, 19, 20, 26, 27, 28, 29, 30, 31, 32,
                                   33, 34, 35, 36, 37, 43, 44};
    for (size_t i = 0; i < sizeof(reserved) / sizeof(reserved[0]); i++) {
        if (reserved[i] == pin) {
            return true;
        }
    }
    return false;
}

static esp_err_t parse_list(const char *name, const char *text, int *out, int max, int *count)
{
    *count = 0;
    const char *p = text;
    while (*p) {
        while (*p == ' ' || *p == ',') {
            p++;
        }
        if (!*p) {
            break;
        }
        char *end = NULL;
        long v = strtol(p, &end, 10);
        if (end == p) {
            ESP_LOGE(TAG, "%s: cannot parse \"%s\"", name, text);
            return ESP_ERR_INVALID_ARG;
        }
        if (*count >= max) {
            ESP_LOGE(TAG, "%s: more than %d pins", name, max);
            return ESP_ERR_INVALID_ARG;
        }
        out[(*count)++] = (int)v;
        p = end;
    }
    return ESP_OK;
}

typedef struct {
    int pin;
    const char *role;
    bool output;
} pin_use_t;

esp_err_t pins_init(void)
{
    memset(&s_map, 0, sizeof(s_map));
    esp_err_t err = parse_list("gpio", CONFIG_FIXTURE_GPIO_PINS, s_map.gpio, PINS_MAX_GPIO, &s_map.gpio_count);
    if (err == ESP_OK) {
        err = parse_list("relay", CONFIG_FIXTURE_RELAY_PINS, s_map.relay, PINS_MAX_RELAY, &s_map.relay_count);
    }
    if (err == ESP_OK) {
        err = parse_list("adc", CONFIG_FIXTURE_ADC_PINS, s_map.adc, PINS_MAX_ADC, &s_map.adc_count);
    }
    if (err != ESP_OK) {
        return err;
    }
    s_map.uart_tx = CONFIG_FIXTURE_UART_TX_PIN;
    s_map.uart_rx = CONFIG_FIXTURE_UART_RX_PIN;
    s_map.i2c_sda = CONFIG_FIXTURE_I2C_SDA_PIN;
    s_map.i2c_scl = CONFIG_FIXTURE_I2C_SCL_PIN;

    pin_use_t uses[PINS_MAX_GPIO + PINS_MAX_RELAY + PINS_MAX_ADC + 4];
    int n = 0;
    for (int i = 0; i < s_map.gpio_count; i++) {
        uses[n++] = (pin_use_t){s_map.gpio[i], "gpio", true};
    }
    for (int i = 0; i < s_map.relay_count; i++) {
        uses[n++] = (pin_use_t){s_map.relay[i], "relay", true};
    }
    for (int i = 0; i < s_map.adc_count; i++) {
        uses[n++] = (pin_use_t){s_map.adc[i], "adc", false};
    }
    uses[n++] = (pin_use_t){s_map.uart_tx, "uart_tx", true};
    uses[n++] = (pin_use_t){s_map.uart_rx, "uart_rx", false};
    uses[n++] = (pin_use_t){s_map.i2c_sda, "i2c_sda", true};
    uses[n++] = (pin_use_t){s_map.i2c_scl, "i2c_scl", true};

    for (int i = 0; i < n; i++) {
        int pin = uses[i].pin;
        bool valid = uses[i].output ? GPIO_IS_VALID_OUTPUT_GPIO(pin) : GPIO_IS_VALID_GPIO(pin);
        if (!valid) {
            ESP_LOGE(TAG, "%s: GPIO%d is not a valid %s pin", uses[i].role, pin,
                     uses[i].output ? "output" : "input");
            return ESP_ERR_INVALID_ARG;
        }
        if (is_reserved(pin)) {
            ESP_LOGE(TAG, "%s: GPIO%d is reserved (flash/PSRAM/USB/strapping/console)", uses[i].role, pin);
            return ESP_ERR_INVALID_ARG;
        }
        for (int j = 0; j < i; j++) {
            if (uses[j].pin == pin) {
                ESP_LOGE(TAG, "GPIO%d is used twice: %s and %s", pin, uses[j].role, uses[i].role);
                return ESP_ERR_INVALID_ARG;
            }
        }
    }

    /* ADC2 cannot be read while Wi-Fi is on, so only ADC1 pins are allowed. */
    for (int i = 0; i < s_map.adc_count; i++) {
        adc_unit_t unit;
        adc_channel_t ch;
        if (adc_oneshot_io_to_channel(s_map.adc[i], &unit, &ch) != ESP_OK || unit != ADC_UNIT_1) {
            ESP_LOGE(TAG, "adc: GPIO%d is not an ADC1 pin", s_map.adc[i]);
            return ESP_ERR_INVALID_ARG;
        }
    }

    ESP_LOGI(TAG, "pin map ok: %d gpio, %d relay, %d adc", s_map.gpio_count, s_map.relay_count, s_map.adc_count);
    return ESP_OK;
}

const pin_map_t *pins_get(void)
{
    return &s_map;
}

bool pins_is_gpio(int pin)
{
    for (int i = 0; i < s_map.gpio_count; i++) {
        if (s_map.gpio[i] == pin) {
            return true;
        }
    }
    return false;
}

bool pins_is_adc(int pin)
{
    for (int i = 0; i < s_map.adc_count; i++) {
        if (s_map.adc[i] == pin) {
            return true;
        }
    }
    return false;
}
