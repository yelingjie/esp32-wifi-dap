#include <math.h>
#include <stdint.h>

#define REG32(address) (*(volatile uint32_t *)(address))

volatile float phase_a;
volatile float phase_b;
volatile float phase_c;

#ifdef FLASH_DEMO
void rtt_init(void);
void rtt_poll(unsigned step);
#endif

void wave_main(void)
{
    const unsigned steps = 3000;
    const float radians_per_step = 6.28318530718f / steps;
    unsigned step = 0;

#ifdef FLASH_DEMO
    rtt_init();
#endif
    /* After system reset the STM32F405 uses the 16 MHz HSI clock. */
    REG32(0xe000e010) = 0;
    REG32(0xe000e014) = 15999;
    REG32(0xe000e018) = 0;
    REG32(0xe000e010) = 5;
    for (;;)
    {
        phase_a = sinf(step * radians_per_step);
        phase_b = sinf(((step + 2000) % steps) * radians_per_step);
        phase_c = sinf(((step + 1000) % steps) * radians_per_step);
#ifdef FLASH_DEMO
        rtt_poll(step);
#endif
        while ((REG32(0xe000e010) & (1u << 16)) == 0u)
        {
        }
        step = (step + 1) % steps;
    }
}
