#include "probe_scope.h"
#include <stdatomic.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "esp_timer.h"
#include "DAP_config.h"
#include "DAP.h"

#define CHANNELS 10
#define PERIOD_US 1000
#define QUEUE_DEPTH 200

typedef struct
{
    int64_t time_us;
    uint8_t data[CHANNELS * 8];
} sample_t;

static QueueHandle_t samples;
static esp_timer_handle_t timer;
static atomic_bool running;
static atomic_uint missed;
static atomic_uchar fault;
static uint8_t plan[160];
static uint8_t reply[128];
static uint8_t offsets[CHANNELS * 8];
static size_t width;
static uint8_t restore[13];

static void tick(void *arg)
{
    xTaskNotifyGive((TaskHandle_t)arg);
}

static bool execute(const uint8_t *request, size_t expected)
{
    size_t size = DAP_ProcessCommand(request, reply) & 0xffff;
    return size == expected && reply[0] == ID_DAP_Transfer &&
           reply[1] == request[2] && reply[2] == DAP_TRANSFER_OK;
}

// Build a single DAP_Transfer. Each DRW read advances TAR by four bytes.
// Start a new run at every 1 KiB MEM-AP auto-increment boundary.
static size_t make_plan(const uint8_t *config, uint8_t count, uint32_t csw)
{
    plan[0] = ID_DAP_Transfer;
    plan[1] = 0;
    plan[2] = 1;
    plan[3] = 0x01; // AP CSW write
    csw = (csw & ~0x37u) | 0x12u;
    memcpy(plan + 4, &csw, 4);
    size_t pos = 8;
    size_t bytes = 3;
    width = 0;
    uint32_t previous = 0;
    for (unsigned i = 0; i < count; ++i, config += 5)
    {
        uint32_t address;
        memcpy(&address, config, 4);
        unsigned size = config[4];
        if ((size != 1 && size != 2 && size != 4 && size != 8) ||
            address < 0x20000000u || address > 0x40000000u - size ||
            (address & ((size > 4 ? 4 : size) - 1u)))
        {
            return 0;
        }
        for (unsigned j = 0; j < size; ++j)
        {
            uint32_t word = (address + j) & ~3u;
            if (word != previous)
            {
                if (word != previous + 4 || (word & 1023u) == 0u)
                {
                    plan[pos++] = 0x05; // AP TAR write
                    memcpy(plan + pos, &word, 4);
                    pos += 4;
                    plan[2]++;
                }
                plan[pos++] = 0x0f; // AP DRW read
                plan[2]++;
                bytes += 4;
                previous = word;
            }
            offsets[width++] = bytes - 4 + ((address + j) & 3u);
        }
    }
    return bytes;
}

static size_t expected_size;

uint8_t probe_scope_begin(const uint8_t *request, size_t length)
{
    if (length < 2 || !request[1] || request[1] > CHANNELS ||
        length != 2 + request[1] * 5u || DAP_Data->debug_port != DAP_PORT_SWD)
    {
        return 1;
    }
    if (!samples)
    {
        samples = xQueueCreate(QUEUE_DEPTH, sizeof(sample_t));
    }
    if (!timer)
    {
        esp_timer_create_args_t args = {.callback = tick, .arg = xTaskGetCurrentTaskHandle(),
                                        .name = "scope", .skip_unhandled_events = true};
        if (esp_timer_create(&args, &timer) != ESP_OK)
        {
            return 2;
        }
    }
    if (!samples)
    {
        return 2;
    }
    // The host primes MEM-AP 0, bank 0 before granting exclusive SWD ownership.
    const uint8_t snapshot[] = {5, 0, 3, 8, 0, 0, 0, 0, 3, 7};
    if (!execute(snapshot, 11))
    {
        return 3;
    }
    uint32_t csw;
    memcpy(&csw, reply + 3, 4);
    restore[0] = 5;
    restore[1] = 0;
    restore[2] = 2;
    restore[3] = 1;
    memcpy(restore + 4, reply + 3, 4);
    restore[8] = 5;
    memcpy(restore + 9, reply + 7, 4);
    expected_size = make_plan(request + 2, request[1], csw);
    if (!expected_size)
    {
        return 1;
    }
    xQueueReset(samples);
    atomic_store(&fault, 0);
    atomic_store(&missed, 0);
    atomic_store(&running, true);
    return 0;
}

// Called on the existing DAP task so GPIO and DAP thread-local state stay valid.
void probe_scope_run(bool acknowledged)
{
    ulTaskNotifyTake(pdTRUE, 0);
    int64_t next = esp_timer_get_time() + PERIOD_US;
    if (!acknowledged || esp_timer_start_periodic(timer, PERIOD_US) != ESP_OK)
    {
        atomic_store(&fault, 2);
        atomic_store(&running, false);
    }
    while (atomic_load(&running))
    {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        if (!atomic_load(&running))
        {
            break;
        }
        sample_t row = {.time_us = esp_timer_get_time()};
        if (row.time_us < next)
        {
            continue;
        }
        unsigned skipped = (row.time_us - next) / PERIOD_US;
        next += ((int64_t)skipped + 1) * PERIOD_US;
        atomic_fetch_add(&missed, skipped);
        if (!execute(plan, expected_size))
        {
            atomic_store(&fault, 3);
            break;
        }
        for (size_t i = 0; i < width; ++i)
        {
            row.data[i] = reply[offsets[i]];
        }
        if (xQueueSend(samples, &row, 0) != pdTRUE)
        {
            atomic_fetch_add(&missed, 1);
        }
        // Discard notifications accumulated during a slow SWD transaction.
        ulTaskNotifyTake(pdTRUE, 0);
    }
    esp_timer_stop(timer);
    if (!execute(restore, 3))
    {
        atomic_store(&fault, 4);
    }
    atomic_store(&running, false);
}

bool probe_scope_stop(void)
{
    atomic_store(&running, false);
    return atomic_load(&fault) == 0;
}

size_t probe_scope_pending(void)
{
    return uxQueueMessagesWaiting(samples);
}

size_t probe_scope_pack(uint8_t *out, size_t capacity, size_t *remaining)
{
    out[0] = 4;
    out[1] = atomic_load(&fault);
    uint32_t lost = atomic_load(&missed);
    memcpy(out + 2, &lost, 4);
    size_t pos = 6;
    sample_t row;
    while (*remaining && pos + 8 + width <= capacity && xQueueReceive(samples, &row, 0))
    {
        memcpy(out + pos, &row.time_us, 8);
        memcpy(out + pos + 8, row.data, width);
        pos += 8 + width;
        --*remaining;
    }
    return pos;
}
