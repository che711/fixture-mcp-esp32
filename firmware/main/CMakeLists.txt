idf_component_register(
    SRCS
        "app_main.c"
        "net_wifi.c"
        "pins.c"
        "safety.c"
        "schema.c"
        "rpc.c"
        "rpc_server.c"
        "tool_sys.c"
        "tool_gpio.c"
        "tool_relay.c"
        "tool_uart.c"
        "tool_adc.c"
        "tool_i2c.c"
    INCLUDE_DIRS "."
    REQUIRES
        esp_wifi esp_netif esp_event nvs_flash esp_timer esp_app_format app_update
        esp_driver_gpio esp_driver_uart esp_driver_i2c esp_adc lwip
)
