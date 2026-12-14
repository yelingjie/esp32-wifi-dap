#pragma once
#include "esp_http_server.h"

void reverse_start(void);
esp_err_t reverse_status(httpd_req_t *request);
esp_err_t reverse_configure(httpd_req_t *request);
esp_err_t reverse_discover(httpd_req_t *request);
