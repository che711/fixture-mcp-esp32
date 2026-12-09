#include <limits.h>
#include <stdio.h>
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_check.h"
#include "esp_log.h"
#include "pins.h"
#include "tools.h"

static const char *TAG = "adc";

/* 12 dB attenuation: about 0..3100 mV on ESP32-S3. */
#define ADC_ATTEN       ADC_ATTEN_DB_12
#define ADC_FULL_SCALE  4095

static adc_oneshot_unit_handle_t s_unit;
static adc_cali_handle_t s_cali[PINS_MAX_ADC];

esp_err_t adc_tools_init(void)
{
    const pin_map_t *m = pins_get();
    if (m->adc_count == 0) {
        return ESP_OK;
    }
    const adc_oneshot_unit_init_cfg_t unit_cfg = {.unit_id = ADC_UNIT_1};
    ESP_RETURN_ON_ERROR(adc_oneshot_new_unit(&unit_cfg, &s_unit), TAG, "unit");

    const adc_oneshot_chan_cfg_t ch_cfg = {.atten = ADC_ATTEN, .bitwidth = ADC_BITWIDTH_DEFAULT};
    for (int i = 0; i < m->adc_count; i++) {
        adc_unit_t unit;
        adc_channel_t ch;
        ESP_RETURN_ON_ERROR(adc_oneshot_io_to_channel(m->adc[i], &unit, &ch), TAG, "GPIO%d", m->adc[i]);
        ESP_RETURN_ON_ERROR(adc_oneshot_config_channel(s_unit, ch, &ch_cfg), TAG, "channel");

        const adc_cali_curve_fitting_config_t cali_cfg = {
            .unit_id = ADC_UNIT_1,
            .chan = ch,
            .atten = ADC_ATTEN,
            .bitwidth = ADC_BITWIDTH_DEFAULT,
        };
        if (adc_cali_create_scheme_curve_fitting(&cali_cfg, &s_cali[i]) != ESP_OK) {
            /* No eFuse calibration on this chip: report raw values only. */
            s_cali[i] = NULL;
            ESP_LOGW(TAG, "GPIO%d: no calibration, mV values unavailable", m->adc[i]);
        }
    }
    return ESP_OK;
}

static const arg_spec_t adc_args[] = {
    {.name = "pin", .type = ARG_INT, .required = true, .min = 0, .max = 48, .doc = "ADC1 pin from the allowlist"},
    {.name = "samples", .type = ARG_INT, .min = 1, .max = 64, .def = 8, .doc = "Number of readings to average"},
};

static int adc_fn(const tool_args_t *a, tool_ctx_t *ctx, cJSON *res, char *err, size_t err_len)
{
    int pin = a->v[0].i;
    int samples = a->v[1].i;
    const pin_map_t *m = pins_get();

    int idx = -1;
    for (int i = 0; i < m->adc_count; i++) {
        if (m->adc[i] == pin) {
            idx = i;
        }
    }
    if (idx < 0) {
        snprintf(err, err_len, "GPIO%d is not an allowlisted ADC pin", pin);
        return RPC_ERR_FORBIDDEN;
    }

    adc_unit_t unit;
    adc_channel_t ch;
    adc_oneshot_io_to_channel(pin, &unit, &ch);

    int64_t sum = 0;
    int raw_min = INT_MAX, raw_max = INT_MIN;
    for (int i = 0; i < samples; i++) {
        int raw;
        if (adc_oneshot_read(s_unit, ch, &raw) != ESP_OK) {
            snprintf(err, err_len, "ADC read failed");
            return RPC_ERR_HARDWARE;
        }
        sum += raw;
        raw_min = raw < raw_min ? raw : raw_min;
        raw_max = raw > raw_max ? raw : raw_max;
    }
    int raw_avg = (int)(sum / samples);

    cJSON_AddNumberToObject(res, "pin", pin);
    cJSON_AddNumberToObject(res, "samples", samples);
    cJSON_AddNumberToObject(res, "raw_avg", raw_avg);
    cJSON_AddNumberToObject(res, "raw_min", raw_min);
    cJSON_AddNumberToObject(res, "raw_max", raw_max);
    /* At full scale the real voltage may be higher than measured. */
    cJSON_AddBoolToObject(res, "saturated", raw_max >= ADC_FULL_SCALE);

    int mv_avg, mv_min, mv_max;
    if (s_cali[idx] &&
        adc_cali_raw_to_voltage(s_cali[idx], raw_avg, &mv_avg) == ESP_OK &&
        adc_cali_raw_to_voltage(s_cali[idx], raw_min, &mv_min) == ESP_OK &&
        adc_cali_raw_to_voltage(s_cali[idx], raw_max, &mv_max) == ESP_OK) {
        cJSON_AddNumberToObject(res, "mv_avg", mv_avg);
        cJSON_AddNumberToObject(res, "mv_min", mv_min);
        cJSON_AddNumberToObject(res, "mv_max", mv_max);
    } else {
        cJSON_AddNullToObject(res, "mv_avg");
        cJSON_AddNullToObject(res, "mv_min");
        cJSON_AddNullToObject(res, "mv_max");
    }
    return RPC_OK;
}

const tool_def_t tool_adc_sample = {
    .name = "adc_sample",
    .description = "Measure the voltage on an ADC input (calibrated mV and raw values)",
    .args = adc_args,
    .nargs = 2,
    .fn = adc_fn,
    .needs_session = true,
};
