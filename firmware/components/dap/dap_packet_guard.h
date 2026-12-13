#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
bool dap_packet_is_valid(const uint8_t *data, size_t length, size_t response_size);
