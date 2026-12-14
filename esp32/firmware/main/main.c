/* SPDX-License-Identifier: Apache-2.0 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sdkconfig.h"
#include "cmsis_dap_tcp.h"
#include "wifi_setup.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include "nvs_flash.h"

static const char *tag = "wifi_dap";

static void discovery_task(void *arg)
{
    const struct cmsis_dap_tcp_config *config = arg;
    struct sockaddr_in local = {
        .sin_family = AF_INET,
        .sin_port = htons(4442),
        .sin_addr.s_addr = htonl(INADDR_ANY),
    };
    uint8_t reply[24] = "DAPINFO1";
    ESP_ERROR_CHECK(esp_read_mac(reply + 16, ESP_MAC_WIFI_STA));
    reply[22] = config->port >> 8;
    reply[23] = config->port & 0xff;
    for (;;)
    {
        int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (fd >= 0 && bind(fd, (struct sockaddr *)&local, sizeof(local)) == 0)
        {
            for (;;)
            {
                struct sockaddr_in peer = {0};
                socklen_t length = sizeof(peer);
                uint8_t query[17];
                int count = recvfrom(fd, query, sizeof(query), 0, (struct sockaddr *)&peer, &length);
                if (count < 0)
                {
                    break;
                }
                if (count == 16 && memcmp(query, "DAPFIND1", 8) == 0)
                {
                    memcpy(reply + 8, query + 8, 8);
                    sendto(fd, reply, sizeof(reply), 0, (struct sockaddr *)&peer, length);
                }
            }
        }
        if (fd >= 0)
        {
            close(fd);
        }
        ESP_LOGW(tag, "Retrying discovery listener");
        vTaskDelay(pdMS_TO_TICKS(3000));
    }
}

static void wifi_start(void)
{
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_ap();
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));

    uint8_t mac[6];
    ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP));
    wifi_config_t ap = {0};
    snprintf((char *)ap.ap.ssid, sizeof(ap.ap.ssid), "ESP32-DAP-%02X%02X", mac[4], mac[5]);
    strlcpy((char *)ap.ap.password, CONFIG_DAP_AP_PASSWORD, sizeof(ap.ap.password));
    ap.ap.authmode = WIFI_AUTH_WPA2_PSK;
    ap.ap.max_connection = 2;
    ap.ap.channel = 6;
    if (strlen(CONFIG_DAP_AP_PASSWORD) < 8u)
    {
        ESP_LOGE(tag, "AP password must contain at least 8 characters");
        abort();
    }
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_APSTA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    wifi_setup_start();
    ESP_LOGI(tag, "AP: %s, CMSIS-DAP TCP: 192.168.4.1:4441", ap.ap.ssid);
}

void app_main(void)
{
    esp_err_t result = nvs_flash_init();
    if ((result == ESP_ERR_NVS_NO_FREE_PAGES) || (result == ESP_ERR_NVS_NEW_VERSION_FOUND))
    {
        ESP_ERROR_CHECK(nvs_flash_erase());
        result = nvs_flash_init();
    }
    ESP_ERROR_CHECK(result);
    wifi_start();

    static const struct cmsis_dap_tcp_config config = {
        .instance = 1,
        .port = 4441,
        .disable_keepalive = false,
        .keepalive_timeout = 10,
        .gpio = {
            .swclk_tck = CONFIG_DAP_SWCLK_GPIO,
            .swdio_tms = CONFIG_DAP_SWDIO_GPIO,
            .tdi = -1,
            .tdo = -1,
            .ntrst = -1,
            .nreset = CONFIG_DAP_NRESET_GPIO,
            .led = -1,
            .led_type = CMSIS_DAP_LED_NONE,
            .io_port_write_cycles = 12,
            .delay_slow_cycles = 4,
            .drive_strength = 2,
        },
    };
    if (cmsis_dap_tcp_start(&config, "dap_tcp", NULL) != pdPASS)
    {
        ESP_LOGE(tag, "Cannot start CMSIS-DAP server");
        abort();
    }
    if (xTaskCreate(discovery_task, "dap_find", 3072, (void *)&config, 3, NULL) != pdPASS)
    {
        ESP_LOGE(tag, "Cannot start probe discovery");
    }
    ESP_LOGI(tag, "SWDIO=%d SWCLK=%d NRST=%d", CONFIG_DAP_SWDIO_GPIO,
             CONFIG_DAP_SWCLK_GPIO, CONFIG_DAP_NRESET_GPIO);
}
