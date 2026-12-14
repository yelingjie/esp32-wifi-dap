#include <stdint.h>

extern uint32_t _stack_top, _data_load, _data_start, _data_end, _bss_start, _bss_end;
void wave_main(void);

static void default_handler(void)
{
    for (;;)
    {
    }
}

void reset_handler(void)
{
    *(volatile uint32_t *)0xe000ed08 = 0x08000000;
    uint32_t *source = &_data_load;
    for (volatile uint32_t *p = &_data_start; p < &_data_end; ++p)
    {
        *p = *source++;
    }
    for (volatile uint32_t *p = &_bss_start; p < &_bss_end; ++p)
    {
        *p = 0;
    }
    wave_main();
    default_handler();
}

__attribute__((section(".vectors"), used))
const uintptr_t vectors[128] =
{
    (uintptr_t)&_stack_top,
    (uintptr_t)reset_handler,
    [2 ... 127] = (uintptr_t)default_handler
};

typedef struct
{
    const char *name;
    uint8_t *data;
    uint32_t size;
    volatile uint32_t write;
    volatile uint32_t read;
    uint32_t flags;
} channel_t;

typedef struct
{
    char id[16];
    uint32_t up_count;
    uint32_t down_count;
    channel_t up;
    channel_t down;
} control_t;

_Static_assert(sizeof(control_t) == 72, "Invalid RTT layout");
__attribute__((section(".rtt"))) control_t _SEGGER_RTT;
static uint8_t output[1024];
static uint8_t input[256];
volatile uint32_t uptime_s;

static void barrier(void)
{
    __asm volatile ("dmb" ::: "memory");
}

static void send_byte(uint8_t value)
{
    channel_t *up = &_SEGGER_RTT.up;
    uint32_t index = up->write;
    uint32_t next = (index + 1) % sizeof(output);
    if (next != up->read)
    {
        output[index] = value;
        barrier();
        up->write = next;
    }
}

static void send_text(const char *text)
{
    while (*text)
    {
        send_byte(*text++);
    }
}

void rtt_init(void)
{
    _SEGGER_RTT.up_count = 1;
    _SEGGER_RTT.down_count = 1;
    _SEGGER_RTT.up = (channel_t){"Terminal", output, sizeof(output), 0, 0, 0};
    _SEGGER_RTT.down = (channel_t){"Terminal", input, sizeof(input), 0, 0, 0};
    barrier();
    __builtin_memcpy(_SEGGER_RTT.id, "SEGGER RTT", 11);
    send_text("STM32F405 ready | three phase | echo enabled\n");
}

void rtt_poll(unsigned step)
{
    if ((step % 1000) == 0)
    {
        uint32_t value = uptime_s++;
        char digits[10];
        unsigned count = 0;
        do
        {
            digits[count++] = '0' + value % 10;
            value /= 10;
        }
        while (value);
        send_text("F405 running ");
        while (count)
        {
            send_byte(digits[--count]);
        }
        send_text(" s\n");
    }
    channel_t *down = &_SEGGER_RTT.down;
    uint32_t index = down->read;
    for (unsigned i = 0; i < 32 && index != down->write; ++i)
    {
        barrier();
        send_byte(input[index]);
        index = (index + 1) % sizeof(input);
        barrier();
        down->read = index;
    }
}
