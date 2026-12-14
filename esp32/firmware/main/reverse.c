#include "reverse.h"
#include "probe_scope.h"
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include "esp_mac.h"
#include "esp_netif.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/netdb.h"
#include "lwip/sockets.h"
#include "nvs.h"
#include "psa/crypto.h"

typedef struct
{
    char host[254];
    uint16_t port;
} endpoint_t;

typedef struct
{
    int fd;
    psa_key_id_t key;
    uint64_t tx;
    uint64_t rx;
    uint8_t record[2 + 1025 + 16];
    uint8_t data[1025];
} tunnel_t;

static endpoint_t endpoint;
static uint8_t uid[6];
static nvs_handle_t store;
static SemaphoreHandle_t lock;
static TaskHandle_t worker;
static unsigned generation;
static const char *status = "disabled";
static int active_fd = -1;

static bool set_status(unsigned version, const char *value)
{
    xSemaphoreTake(lock, portMAX_DELAY);
    bool current = version == generation;
    if (current)
    {
        status = value;
    }
    xSemaphoreGive(lock);
    return current;
}

static bool transfer(int fd, uint8_t *data, size_t length, bool sending)
{
    while (length)
    {
        int count = sending ? send(fd, data, length, 0) : recv(fd, data, length, 0);
        if (count <= 0)
        {
            return false;
        }
        length -= count;
        data += count;
    }
    return true;
}

static int open_socket(uint32_t address, uint16_t port)
{
    int fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (fd < 0)
    {
        return -1;
    }
    struct sockaddr_in peer = {.sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = address};
    fcntl(fd, F_SETFL, O_NONBLOCK);
    int result = connect(fd, (struct sockaddr *)&peer, sizeof(peer));
    if (result < 0 && errno == EINPROGRESS)
    {
        struct timeval wait = {.tv_sec = 5};
        fd_set writable;
        FD_ZERO(&writable);
        FD_SET(fd, &writable);
        int error = 0;
        socklen_t length = sizeof(error);
        if (select(fd + 1, NULL, &writable, NULL, &wait) > 0 &&
            getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &length) == 0 && !error)
        {
            result = 0;
        }
    }
    if (result)
    {
        close(fd);
        return -1;
    }
    fcntl(fd, F_SETFL, 0);
    int enabled = 1;
    struct timeval timeout = {.tv_sec = 12};
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &enabled, sizeof(enabled));
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
    return fd;
}

static bool derive_key(tunnel_t *link)
{
    uint8_t hello[8 + 32 + 32 + 32];
    if (!transfer(link->fd, hello, 40, false) || memcmp(hello, "DAPLINK2", 8))
    {
        return false;
    }
    psa_key_attributes_t attributes = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_usage_flags(&attributes, PSA_KEY_USAGE_DERIVE);
    psa_set_key_algorithm(&attributes, PSA_ALG_ECDH);
    psa_set_key_type(&attributes, PSA_KEY_TYPE_ECC_KEY_PAIR(PSA_ECC_FAMILY_MONTGOMERY));
    psa_set_key_bits(&attributes, 255);
    psa_key_id_t ephemeral;
    if (psa_generate_key(&attributes, &ephemeral) != PSA_SUCCESS)
    {
        return false;
    }
    size_t length;
    bool ok = psa_export_public_key(ephemeral, hello + 40, 32, &length) == PSA_SUCCESS &&
              length == 32 &&
              psa_raw_key_agreement(PSA_ALG_ECDH, ephemeral, hello + 8, 32,
                                    hello + 72, 32, &length) == PSA_SUCCESS && length == 32;
    psa_destroy_key(ephemeral);
    uint8_t material[32];
    if (!ok || psa_hash_compute(PSA_ALG_SHA_256, hello, sizeof(hello), material,
                                sizeof(material), &length) != PSA_SUCCESS ||
        !transfer(link->fd, hello + 40, 32, true))
    {
        return false;
    }
    psa_reset_key_attributes(&attributes);
    psa_set_key_usage_flags(&attributes, PSA_KEY_USAGE_ENCRYPT | PSA_KEY_USAGE_DECRYPT);
    psa_set_key_algorithm(&attributes, PSA_ALG_GCM);
    psa_set_key_type(&attributes, PSA_KEY_TYPE_AES);
    return psa_import_key(&attributes, material, length, &link->key) == PSA_SUCCESS;
}

static void encode_counter(uint8_t *nonce, uint64_t counter)
{
    for (int index = 11; index >= 4; --index)
    {
        nonce[index] = counter & 255;
        counter >>= 8;
    }
}

static bool send_record(tunnel_t *link, size_t size)
{
    uint8_t nonce[12] = "NODE";
    encode_counter(nonce, link->tx++);
    link->record[0] = size >> 8;
    link->record[1] = size & 255;
    size_t written;
    return psa_aead_encrypt(link->key, PSA_ALG_GCM, nonce, sizeof(nonce), link->record, 2,
                            link->data, size, link->record + 2, sizeof(link->record) - 2,
                            &written) == PSA_SUCCESS && transfer(link->fd, link->record, written + 2, true);
}

static size_t receive_record(tunnel_t *link)
{
    if (!transfer(link->fd, link->record, 2, false))
    {
        return 0;
    }
    size_t size = link->record[0] * 256 + link->record[1];
    if (!size || size > sizeof(link->data) || !transfer(link->fd, link->record + 2, size + 16, false))
    {
        return 0;
    }
    uint8_t nonce[12] = "SERV";
    encode_counter(nonce, link->rx++);
    size_t written;
    if (psa_aead_decrypt(link->key, PSA_ALG_GCM, nonce, sizeof(nonce), link->record, 2,
                         link->record + 2, size + 16, link->data, sizeof(link->data), &written) != PSA_SUCCESS)
    {
        return 0;
    }
    return written;
}

static size_t forward_dap(int fd, uint8_t *payload, size_t size)
{
    uint8_t header[8] = {'D', 'A', 'P', 0, size & 255, size >> 8, 1, 0};
    if (!transfer(fd, header, 8, true) || !transfer(fd, payload, size, true) ||
        !transfer(fd, header, 8, false) || memcmp(header, "DAP", 4) || header[6] != 2 || header[7])
    {
        return 0;
    }
    size_t length = header[4] + 256 * header[5];
    return length <= 1024 && transfer(fd, payload, length, false) ? length : 0;
}

static bool upload_samples(tunnel_t *link)
{
    size_t remaining = probe_scope_pending();
    do
    {
        size_t length = probe_scope_pack(link->data, sizeof(link->data), &remaining);
        if ((length == 6 && remaining) || !send_record(link, length))
        {
            return false;
        }
    }
    while (remaining);
    return true;
}

static const char *serve(tunnel_t *link, unsigned version)
{
    if (!derive_key(link))
    {
        return "protocol";
    }
    memcpy(link->data, uid, sizeof(uid));
    if (!send_record(link, sizeof(uid)) || receive_record(link) != 2 || memcmp(link->data, "OK", 2))
    {
        return "registration";
    }
    int dap = -1;
    const char *reason = "lost";
    if (set_status(version, "online"))
    {
        bool recording = false;
        int64_t upload_at = 0;
        int64_t last_request = esp_timer_get_time();
        for (;;)
        {
            if (recording)
            {
                int64_t now = esp_timer_get_time();
                if (now - last_request > 12000000)
                {
                    break;
                }
                if (now >= upload_at)
                {
                    if (!upload_samples(link))
                    {
                        break;
                    }
                    upload_at += 100000;
                    if (upload_at <= now)
                    {
                        upload_at = now + 100000;
                    }
                }
                fd_set pending;
                FD_ZERO(&pending);
                FD_SET(link->fd, &pending);
                int64_t delay = upload_at - esp_timer_get_time();
                struct timeval wait = {.tv_usec = delay > 0 ? delay : 0};
                int ready = select(link->fd + 1, &pending, NULL, NULL, &wait);
                if (ready < 0)
                {
                    break;
                }
                if (!ready)
                {
                    continue;
                }
            }
            size_t size = receive_record(link);
            if (!size)
            {
                break;
            }
            last_request = esp_timer_get_time();
            if (link->data[0] == 0 && size == 1)
            {
                link->data[1] = 1; // Capability: buffered sampling v1.
                size = 2;
            }
            else if (link->data[0] == 3 && size >= 2)
            {
                uint8_t result = 1;
                if (recording && !link->data[1] && size == 2)
                {
                    probe_scope_stop();
                    recording = false;
                    // A loopback request is a barrier for restoration of CSW/TAR.
                    uint8_t barrier[1024] = {0, 0xfe};
                    if (dap >= 0 && forward_dap(dap, barrier, 2) == 3)
                    {
                        result = probe_scope_stop() ? 0 : 3;
                        if (result == 0 && probe_scope_pending() && !upload_samples(link))
                        {
                            break;
                        }
                    }
                }
                else if (!recording && dap >= 0 && link->data[1] > 0 && link->data[1] <= 10 &&
                         size == 2 + 5u * link->data[1])
                {
                    link->data[0] = PROBE_SCOPE_COMMAND;
                    if (forward_dap(dap, link->data, size) != 1)
                    {
                        break;
                    }
                    result = link->data[0];
                    recording = result == 0;
                    upload_at = esp_timer_get_time() + 100000;
                }
                link->data[0] = 3;
                link->data[1] = result;
                size = 2;
            }
            else if (link->data[0] == 1 && size > 1 && !recording &&
                     link->data[1] != PROBE_SCOPE_COMMAND)
            {
                if (dap < 0)
                {
                    dap = open_socket(htonl(INADDR_LOOPBACK), 4441);
                }
                size_t reply = dap < 0 ? 0 : forward_dap(dap, link->data + 1, size - 1);
                if (!reply)
                {
                    reason = "busy";
                    break;
                }
                size = reply + 1;
            }
            else if (link->data[0] == 2 && size == 1)
            {
                probe_scope_stop();
                recording = false;
                if (dap >= 0)
                {
                    close(dap);
                    dap = -1;
                }
            }
            else
            {
                break;
            }
            if (!send_record(link, size))
            {
                break;
            }
        }
    }
    probe_scope_stop();
    if (dap >= 0)
    {
        close(dap);
    }
    return reason;
}

static const char *dial(const endpoint_t *config, unsigned version)
{
    esp_netif_ip_info_t info;
    if (esp_netif_get_ip_info(esp_netif_get_handle_from_ifkey("WIFI_STA_DEF"), &info) != ESP_OK ||
        !info.ip.addr)
    {
        return "wifi";
    }
    set_status(version, "connecting");
    struct addrinfo hints = {.ai_family = AF_INET, .ai_socktype = SOCK_STREAM};
    struct addrinfo *addresses;
    if (getaddrinfo(config->host, NULL, &hints, &addresses))
    {
        return "dns";
    }
    tunnel_t link = {.fd = -1};
    for (struct addrinfo *item = addresses; item && link.fd < 0; item = item->ai_next)
    {
        link.fd = open_socket(((struct sockaddr_in *)item->ai_addr)->sin_addr.s_addr, config->port);
    }
    freeaddrinfo(addresses);
    if (link.fd < 0)
    {
        return "refused";
    }
    xSemaphoreTake(lock, portMAX_DELAY);
    bool current = generation == version;
    active_fd = link.fd;
    xSemaphoreGive(lock);
    const char *result = current ? serve(&link, version) : "connecting";
    xSemaphoreTake(lock, portMAX_DELAY);
    active_fd = -1;
    xSemaphoreGive(lock);
    close(link.fd);
    if (link.key)
    {
        psa_destroy_key(link.key);
    }
    return result;
}

static void reverse_worker(void *arg)
{
    for (;;)
    {
        xSemaphoreTake(lock, portMAX_DELAY);
        endpoint_t config = endpoint;
        unsigned version = generation;
        xSemaphoreGive(lock);
        if (config.host[0])
        {
            set_status(version, dial(&config, version));
        }
        ulTaskNotifyTake(pdTRUE, config.host[0] ? pdMS_TO_TICKS(5000) : portMAX_DELAY);
    }
}

void reverse_start(void)
{
    ESP_ERROR_CHECK(esp_read_mac(uid, ESP_MAC_WIFI_STA));
    ESP_ERROR_CHECK(nvs_open("dap_server", NVS_READWRITE, &store));
    // Older firmware appended a 16-byte pairing secret to the endpoint.
    uint8_t stored[sizeof(endpoint) + 16];
    size_t size = sizeof(stored);
    if (nvs_get_blob(store, "endpoint", stored, &size) == ESP_OK &&
        (size == sizeof(endpoint) || size == sizeof(stored)))
    {
        memcpy(&endpoint, stored, sizeof(endpoint));
        if (size == sizeof(stored) && nvs_set_blob(store, "endpoint", &endpoint, sizeof(endpoint)) == ESP_OK)
        {
            nvs_commit(store);
        }
    }
    lock = xSemaphoreCreateMutex();
    ESP_ERROR_CHECK(lock && psa_crypto_init() == PSA_SUCCESS ? ESP_OK : ESP_FAIL);
    ESP_ERROR_CHECK(xTaskCreate(reverse_worker, "dap_link", 11264, NULL, 4, &worker) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}

esp_err_t reverse_status(httpd_req_t *request)
{
    char json[430];
    xSemaphoreTake(lock, portMAX_DELAY);
    snprintf(json, sizeof(json),
             "{\"uid\":\"%02X%02X%02X%02X%02X%02X\",\"status\":\"%s\",\"host\":\"%s\",\"port\":%u}",
             uid[0], uid[1], uid[2], uid[3], uid[4], uid[5], status, endpoint.host, endpoint.port);
    xSemaphoreGive(lock);
    httpd_resp_set_type(request, "application/json");
    return httpd_resp_sendstr(request, json);
}

static bool parse_config(char *input, endpoint_t *config)
{
    if (strcmp(input, "off") == 0)
    {
        return true;
    }
    char *port = strchr(input, '\n');
    if (!port)
    {
        return false;
    }
    *port++ = 0;
    char *end;
    long value = strtol(port, &end, 10);
    if (!*input || strlen(input) >= sizeof(config->host) || value < 1 || value > 65535 ||
        *end != '\0')
    {
        return false;
    }
    for (char *cursor = input; *cursor; ++cursor)
    {
        if (!isalnum((unsigned char)*cursor) && *cursor != '-' && *cursor != '.')
        {
            return false;
        }
    }
    config->port = value;
    strcpy(config->host, input);
    return true;
}

esp_err_t reverse_configure(httpd_req_t *request)
{
    char input[300];
    char header[8];
    if (httpd_req_get_hdr_value_str(request, "X-DAP-Setup", header, sizeof(header)) != ESP_OK ||
        strcmp(header, "1") || !request->content_len || request->content_len >= sizeof(input))
    {
        return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid request");
    }
    size_t used = 0;
    while (used < request->content_len)
    {
        int count = httpd_req_recv(request, input + used, request->content_len - used);
        if (count <= 0)
        {
            return ESP_FAIL;
        }
        used += count;
    }
    input[used] = 0;
    endpoint_t config = {0};
    if (memchr(input, 0, used) || !parse_config(input, &config))
    {
        return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid settings");
    }
    if (nvs_set_blob(store, "endpoint", &config, sizeof(config)) != ESP_OK || nvs_commit(store) != ESP_OK)
    {
        return httpd_resp_send_500(request);
    }
    xSemaphoreTake(lock, portMAX_DELAY);
    endpoint = config;
    generation++;
    status = config.host[0] ? "connecting" : "disabled";
    if (active_fd >= 0)
    {
        shutdown(active_fd, SHUT_RDWR);
    }
    xSemaphoreGive(lock);
    xTaskNotifyGive(worker);
    return httpd_resp_sendstr(request, "OK");
}

esp_err_t reverse_discover(httpd_req_t *request)
{
    esp_netif_ip_info_t info;
    if (esp_netif_get_ip_info(esp_netif_get_handle_from_ifkey("WIFI_STA_DEF"), &info) != ESP_OK ||
        !info.ip.addr || !info.netmask.addr)
    {
        return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Wi-Fi offline");
    }
    struct sockaddr_in destination = {.sin_family = AF_INET, .sin_port = htons(4443),
                                      .sin_addr.s_addr = info.ip.addr | ~info.netmask.addr};
    uint8_t query[16] = "DAPSRCH1";
    esp_fill_random(query + 8, 8);
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (fd < 0)
    {
        return httpd_resp_send_500(request);
    }
    int enabled = 1;
    struct timeval timeout = {.tv_usec = 250000};
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &enabled, sizeof(enabled));
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    char result[512] = {0};
    size_t used = 0;
    int64_t deadline = esp_timer_get_time() + 1200000;
    sendto(fd, query, sizeof(query), 0, (struct sockaddr *)&destination, sizeof(destination));
    while (used + 24 < sizeof(result) && esp_timer_get_time() < deadline)
    {
        uint8_t reply[19];
        struct sockaddr_in peer;
        socklen_t length = sizeof(peer);
        int size = recvfrom(fd, reply, sizeof(reply), 0, (struct sockaddr *)&peer, &length);
        if (size == 18 && !memcmp(reply, "DAPADDR1", 8) && !memcmp(reply + 8, query + 8, 8) &&
            (peer.sin_addr.s_addr & info.netmask.addr) == (info.ip.addr & info.netmask.addr))
        {
            char host[INET_ADDRSTRLEN];
            inet_ntop(AF_INET, &peer.sin_addr, host, sizeof(host));
            used += snprintf(result + used, sizeof(result) - used, "%s:%d\n", host, reply[16] * 256 + reply[17]);
        }
    }
    close(fd);
    httpd_resp_set_type(request, "text/plain");
    return httpd_resp_send(request, result, used);
}
