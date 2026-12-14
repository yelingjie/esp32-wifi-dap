#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define PROBE_SCOPE_COMMAND 0x80
uint8_t probe_scope_begin(const uint8_t *request, size_t length);
void probe_scope_run(bool acknowledged);
bool probe_scope_stop(void);
size_t probe_scope_pending(void);
size_t probe_scope_pack(uint8_t *out, size_t capacity, size_t *remaining);
