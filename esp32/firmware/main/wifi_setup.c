#include "wifi_setup.h"
#include "reverse.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_event.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "lwip/sockets.h"
#include "nvs.h"

typedef struct
{
    uint8_t ssid[32];
    uint8_t password[64];
} credentials_t;

#define NETWORK_LIMIT 3

typedef struct
{
    credentials_t entries[NETWORK_LIMIT];
} network_list_t;

static network_list_t saved;
static SemaphoreHandle_t saved_lock;
static QueueHandle_t requests;
static SemaphoreHandle_t radio_lock;
static EventGroupHandle_t state;
static const EventBits_t online = BIT0;
static const EventBits_t joining = BIT1;
static const EventBits_t failed = BIT2;
static const EventBits_t save_failed = BIT3;
static const char *tag = "wifi_setup";
static nvs_handle_t storage;
extern const char setup_html[] asm("_binary_setup_html_start");

static void network_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == IP_EVENT)
    {
        ip_event_got_ip_t *event = data;
        ESP_LOGI(tag, "Router connection ready: " IPSTR ":4441", IP2STR(&event->ip_info.ip));
        xEventGroupSetBits(state, online);
    }
    else
    {
        xEventGroupClearBits(state, online);
    }
}

static esp_err_t apply_station(const credentials_t *credentials)
{
    wifi_config_t config = {0};
    memcpy(config.sta.ssid, credentials->ssid, sizeof(config.sta.ssid));
    memcpy(config.sta.password, credentials->password, sizeof(config.sta.password));
    config.sta.failure_retry_cnt = 2;
    config.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    return esp_wifi_set_config(WIFI_IF_STA, &config);
}

static bool connect_station(const credentials_t *credentials, bool manual)
{
    xSemaphoreTake(radio_lock, portMAX_DELAY);
    if (!manual && (xEventGroupGetBits(state) & (joining | online)))
    {
        xSemaphoreGive(radio_lock);
        return false;
    }
    esp_wifi_disconnect();
    xEventGroupClearBits(state, online);
    bool started = apply_station(credentials) == ESP_OK && esp_wifi_connect() == ESP_OK;
    xSemaphoreGive(radio_lock);
    // A manual request interrupts an automatic attempt, even during DHCP.
    EventBits_t wake = manual ? online : (online | joining);
    if (!started || !(xEventGroupWaitBits(state, wake, pdFALSE, pdFALSE, pdMS_TO_TICKS(18000)) & online))
    {
        return false;
    }
    wifi_ap_record_t ap;
    return esp_wifi_sta_get_ap_info(&ap) == ESP_OK &&
           strncmp((char *)ap.ssid, (char *)credentials->ssid, sizeof(credentials->ssid)) == 0;
}

static void load_networks(void)
{
    size_t size = sizeof(saved);
    // A legacy single-router record occupies exactly the first slot.
    if (nvs_get_blob(storage, "router", &saved, &size) != ESP_OK ||
        (size != sizeof(saved) && size != sizeof(credentials_t)))
    {
        memset(&saved, 0, sizeof(saved));
    }
}

static bool remember_network(const credentials_t *credentials)
{
    // Only the station worker writes the list. Readers hold saved_lock.
    network_list_t next = {0};
    next.entries[0] = *credentials;
    unsigned count = 1;
    for (unsigned i = 0; i < NETWORK_LIMIT && count < NETWORK_LIMIT; ++i)
    {
        const credentials_t *entry = &saved.entries[i];
        if (entry->ssid[0] && memcmp(entry->ssid, credentials->ssid, sizeof(entry->ssid)) != 0)
        {
            next.entries[count++] = *entry;
        }
    }
    if (memcmp(&next, &saved, sizeof(next)) == 0)
    {
        return true;
    }
    if (nvs_set_blob(storage, "router", &next, sizeof(next)) != ESP_OK || nvs_commit(storage) != ESP_OK)
    {
        return false;
    }
    xSemaphoreTake(saved_lock, portMAX_DELAY);
    saved = next;
    xSemaphoreGive(saved_lock);
    return true;
}

static void station_worker(void *arg)
{
    static const credentials_t preset = {.ssid = CONFIG_DAP_STA_SSID, .password = CONFIG_DAP_STA_PASSWORD};
    unsigned index = 0;
    TickType_t wait = 0;
    for (;;)
    {
        credentials_t candidate;
        if (xQueueReceive(requests, &candidate, wait))
        {
            if (!connect_station(&candidate, true))
            {
                esp_wifi_disconnect();
                xEventGroupClearBits(state, online);
                xEventGroupSetBits(state, failed);
            }
            else if (!remember_network(&candidate))
            {
                xEventGroupSetBits(state, save_failed);
            }
            xEventGroupClearBits(state, joining);
            index = 0;
            wait = 0;
            continue;
        }
        wait = pdMS_TO_TICKS(3000);
        if (xEventGroupGetBits(state) & (online | joining))
        {
            index = 0;
            continue;
        }
        bool use_preset = !saved.entries[0].ssid[0];
        const credentials_t *entry = use_preset ? &preset : &saved.entries[index];
        if (!entry->ssid[0])
        {
            continue;
        }
        if (connect_station(entry, false))
        {
            if (use_preset && !remember_network(entry))
            {
                xEventGroupSetBits(state, save_failed);
            }
            index = 0;
        }
        else if (++index == NETWORK_LIMIT || !saved.entries[index].ssid[0])
        {
            index = 0;
        }
        else
        {
            wait = 0;
        }
    }
}

static esp_err_t start_scan(void)
{
    xSemaphoreTake(radio_lock, portMAX_DELAY);
    esp_err_t result = esp_wifi_scan_start(NULL, true);
    if (result == ESP_ERR_WIFI_STATE)
    {
        wifi_ap_record_t current;
        if (!(xEventGroupGetBits(state) & online) && esp_wifi_sta_get_ap_info(&current) == ESP_ERR_WIFI_NOT_CONNECT)
        {
            esp_wifi_disconnect();
        }
        for (unsigned attempt = 0; attempt < 5 && result == ESP_ERR_WIFI_STATE; ++attempt)
        {
            vTaskDelay(pdMS_TO_TICKS(100));
            result = esp_wifi_scan_start(NULL, true);
        }
    }
    xSemaphoreGive(radio_lock);
    return result;
}

static esp_err_t scan_error(httpd_req_t *request, esp_err_t error)
{
    ESP_LOGW(tag, "Scan failed: %s", esp_err_to_name(error));
    httpd_resp_set_status(request, "503 Service Unavailable");
    httpd_resp_set_type(request, "text/plain");
    return httpd_resp_sendstr(request, esp_err_to_name(error));
}

static esp_err_t scan_networks(httpd_req_t *request)
{
    if (xEventGroupGetBits(state) & joining)
    {
        httpd_resp_set_status(request, "503 Service Unavailable");
        return httpd_resp_sendstr(request, "JOINING");
    }
    esp_err_t result = start_scan();
    if (result != ESP_OK)
    {
        return scan_error(request, result);
    }
    wifi_ap_record_t *records = calloc(24, sizeof(*records));
    uint16_t count = 24;
    result = records ? esp_wifi_scan_get_ap_records(&count, records) : ESP_ERR_NO_MEM;
    if (result != ESP_OK)
    {
        free(records);
        esp_wifi_clear_ap_list();
        return scan_error(request, result);
    }
    uint8_t names[24 * 33];
    size_t used = 0;
    for (unsigned index = 0; index < count; ++index)
    {
        size_t length = strnlen((char *)records[index].ssid, 32);
        memcpy(names + used, records[index].ssid, length);
        used += length;
        names[used++] = 0;
    }
    free(records);
    httpd_resp_set_type(request, "application/octet-stream");
    return httpd_resp_send(request, (char *)names, used);
}

static esp_err_t submit_network(httpd_req_t *request)
{
    char header[8];
    if (httpd_req_get_hdr_value_str(request, "X-DAP-Setup", header, sizeof(header)) != ESP_OK ||
        strcmp(header, "1") != 0 || request->content_len < 2 || request->content_len > 96)
    {
        return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid request");
    }
    if (xEventGroupGetBits(state) & joining)
    {
        httpd_resp_set_status(request, "503 Service Unavailable");
        return httpd_resp_sendstr(request, "Wi-Fi busy");
    }
    char buffer[96];
    size_t used = 0;
    while (used < request->content_len)
    {
        int received = httpd_req_recv(request, buffer + used, request->content_len - used);
        if (received <= 0)
        {
            return ESP_FAIL;
        }
        used += received;
    }
    credentials_t input = {0};
    if (!buffer[0])
    {
        // NUL + SSID requests a saved network without exposing its password.
        if (used > 33 || memchr(buffer + 1, 0, used - 1))
        {
            return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid network");
        }
        uint8_t name[32] = {0};
        memcpy(name, buffer + 1, used - 1);
        xSemaphoreTake(saved_lock, portMAX_DELAY);
        for (unsigned i = 0; i < NETWORK_LIMIT; ++i)
        {
            if (memcmp(name, saved.entries[i].ssid, sizeof(name)) == 0)
            {
                input = saved.entries[i];
                break;
            }
        }
        xSemaphoreGive(saved_lock);
        if (!input.ssid[0])
        {
            return httpd_resp_send_err(request, HTTPD_404_NOT_FOUND, "Unknown network");
        }
    }
    else
    {
        char *separator = memchr(buffer, 0, used);
        if (!separator || separator - buffer > 32)
        {
            return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid SSID");
        }
        size_t length = used - (separator - buffer) - 1;
        if (length > 63 || (length && length < 8) || memchr(separator + 1, 0, length))
        {
            return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid password");
        }
        memcpy(input.ssid, buffer, separator - buffer);
        memcpy(input.password, separator + 1, length);
    }
    xEventGroupClearBits(state, failed | save_failed);
    xEventGroupSetBits(state, joining);
    if (!xQueueSend(requests, &input, 0))
    {
        xEventGroupClearBits(state, joining);
        return httpd_resp_send_500(request);
    }
    return httpd_resp_sendstr(request, "joining");
}

static bool is_hotspot_request(httpd_req_t *request)
{
    struct sockaddr_storage address = {0};
    socklen_t length = sizeof(address);
    int socket_fd = httpd_req_to_sockfd(request);
    char host[32];
    if (httpd_req_get_hdr_value_str(request, "Host", host, sizeof(host)) != ESP_OK ||
        (strcmp(host, "192.168.4.1") && strcmp(host, "192.168.4.1:80")) ||
        getsockname(socket_fd, (struct sockaddr *)&address, &length) != 0)
    {
        return false;
    }
    if (address.ss_family == AF_INET)
    {
        return ((struct sockaddr_in *)&address)->sin_addr.s_addr == inet_addr("192.168.4.1");
    }
#if CONFIG_LWIP_IPV6
    if (address.ss_family == AF_INET6)
    {
        struct in6_addr mapped;
        inet_pton(AF_INET6, "::ffff:c0a8:401", &mapped);
        return memcmp(&((struct sockaddr_in6 *)&address)->sin6_addr, &mapped, sizeof(mapped)) == 0;
    }
#endif
    return false;
}

static void encode_ssid(char *output, const uint8_t *ssid)
{
    static const char hex[] = "0123456789abcdef";
    unsigned i = 0;
    while (i < 32 && ssid[i])
    {
        output[2 * i] = hex[ssid[i] >> 4];
        output[2 * i + 1] = hex[ssid[i] & 15];
        ++i;
    }
    output[2 * i] = 0;
}

static esp_err_t handle_request(httpd_req_t *request)
{
    if (!is_hotspot_request(request))
    {
        return httpd_resp_send_err(request, HTTPD_403_FORBIDDEN, "Use probe hotspot");
    }
    httpd_resp_set_hdr(request, "Cache-Control", "no-store");
    if (strcmp(request->uri, "/server") == 0)
    {
        return request->method == HTTP_POST ? reverse_configure(request) : reverse_status(request);
    }
    if (strcmp(request->uri, "/servers") == 0)
    {
        return reverse_discover(request);
    }
    if (request->method == HTTP_POST)
    {
        return submit_network(request);
    }
    if (strcmp(request->uri, "/scan") == 0)
    {
        return scan_networks(request);
    }
    if (strcmp(request->uri, "/status") == 0)
    {
        EventBits_t bits = xEventGroupGetBits(state);
        esp_netif_ip_info_t info = {0};
        esp_netif_get_ip_info(esp_netif_get_handle_from_ifkey("WIFI_STA_DEF"), &info);
        char names[NETWORK_LIMIT][65];
        xSemaphoreTake(saved_lock, portMAX_DELAY);
        for (unsigned i = 0; i < NETWORK_LIMIT; ++i)
        {
            encode_ssid(names[i], saved.entries[i].ssid);
        }
        xSemaphoreGive(saved_lock);
        char current[65] = {0};
        wifi_ap_record_t ap;
        if ((bits & online) && esp_wifi_sta_get_ap_info(&ap) == ESP_OK)
        {
            encode_ssid(current, ap.ssid);
        }
        char result[384];
        snprintf(result, sizeof(result), "{\"state\":%u,\"ip\":\"" IPSTR "\","
                 "\"current\":\"%s\",\"saved\":[\"%s\",\"%s\",\"%s\"]}",
                 (unsigned)bits, IP2STR(&info.ip), current, names[0], names[1], names[2]);
        httpd_resp_set_type(request, "application/json");
        return httpd_resp_sendstr(request, result);
    }
    httpd_resp_set_type(request, "text/html; charset=utf-8");
    return httpd_resp_sendstr(request, setup_html);
}

void wifi_setup_start(void)
{
    reverse_start();
    ESP_ERROR_CHECK(nvs_open("dap_wifi", NVS_READWRITE, &storage));
    load_networks();
    saved_lock = xSemaphoreCreateMutex();
    state = xEventGroupCreate();
    radio_lock = xSemaphoreCreateMutex();
    requests = xQueueCreate(1, sizeof(credentials_t));
    ESP_ERROR_CHECK(state && requests && radio_lock && saved_lock ? ESP_OK : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, network_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, network_event, NULL));
    ESP_ERROR_CHECK(xTaskCreate(station_worker, "dap_sta", 6144, NULL, 4, NULL) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.max_open_sockets = 3;
    config.lru_purge_enable = true;
    config.stack_size = 6144;
    httpd_handle_t server;
    ESP_ERROR_CHECK(httpd_start(&server, &config));
    const httpd_uri_t routes[] = {
        {.uri = "/", .method = HTTP_GET, .handler = handle_request},
        {.uri = "/status", .method = HTTP_GET, .handler = handle_request},
        {.uri = "/scan", .method = HTTP_GET, .handler = handle_request},
        {.uri = "/connect", .method = HTTP_POST, .handler = handle_request},
        {.uri = "/server", .method = HTTP_GET, .handler = handle_request},
        {.uri = "/server", .method = HTTP_POST, .handler = handle_request},
        {.uri = "/servers", .method = HTTP_GET, .handler = handle_request},
    };
    for (unsigned index = 0; index < sizeof(routes) / sizeof(routes[0]); ++index)
    {
        ESP_ERROR_CHECK(httpd_register_uri_handler(server, &routes[index]));
    }
}
