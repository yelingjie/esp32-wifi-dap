idf_component_register(SRCS "main.c" "wifi_setup.c" "reverse.c" INCLUDE_DIRS "."
                       EMBED_TXTFILES "setup.html"
                       REQUIRES dap esp_wifi esp_netif nvs_flash esp_event esp_http_server mbedtls esp_timer esp_hw_support)
