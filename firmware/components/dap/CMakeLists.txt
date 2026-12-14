set(DAP_DIR "${CMAKE_CURRENT_LIST_DIR}/../../../vendor/cmsis_dap_core/main")
idf_component_register(
    SRCS "${DAP_DIR}/DAP.c" "${DAP_DIR}/SW_DP.c" "${DAP_DIR}/JTAG_DP.c"
         "${DAP_DIR}/DAP_vendor.c" "${DAP_DIR}/SWO.c" "${DAP_DIR}/UART.c"
         "${DAP_DIR}/DAP_gpio_config.c" "${DAP_DIR}/cmsis_dap_tcp.c" "dap_packet_guard.c" "probe_scope.c"
    INCLUDE_DIRS "${DAP_DIR}" "."
    REQUIRES esp_driver_gpio esp_driver_uart esp_timer esp_app_format esp_wifi lwip)
