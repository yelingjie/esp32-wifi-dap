/* Bound variable-length requests before calling the upstream CMSIS-DAP core. */
#include "dap_packet_guard.h"

bool dap_packet_is_valid(const uint8_t *data, size_t length, size_t response_size)
{
    if (length == 0u)
    {
        return false;
    }
    size_t required = 0u;
    size_t output = 3u;
    switch (data[0])
    {
        case 0x00: required = 2u; break; /* Info */
        case 0x01: required = 3u; break; /* HostStatus */
        case 0x02: required = 2u; break; /* Connect */
        case 0x03: required = 1u; break; /* Disconnect */
        case 0x04: required = 6u; break; /* TransferConfigure */
        case 0x05: /* Transfer */
            if (length < 3u)
            {
                return false;
            }
            required = 3u;
            for (unsigned int i = 0u; i < data[2]; i++)
            {
                if (required >= length)
                {
                    return false;
                }
                uint8_t request = data[required++];
                if ((request & 0x80u) != 0u)
                {
                    output += 4u;
                }
                if (((request & 0x02u) == 0u) || ((request & 0x10u) != 0u))
                {
                    required += 4u;
                }
                if (((request & 0x02u) != 0u) && ((request & 0x10u) == 0u))
                {
                    output += 4u;
                }
            }
            break;
        case 0x06: /* TransferBlock */
            if (length < 5u)
            {
                return false;
            }
            required = 5u;
            size_t count = (size_t)data[2] | ((size_t)data[3] << 8);
            if ((data[4] & 0x02u) != 0u)
            {
                output = 4u + count * 4u;
            }
            else
            {
                required += count * 4u;
            }
            break;
        case 0x07: required = 1u; break; /* TransferAbort */
        case 0x08: required = 6u; break; /* WriteABORT */
        case 0x09: required = 3u; break; /* Delay */
        case 0x0a: required = 1u; break; /* ResetTarget */
        case 0x10: required = 7u; break; /* SWJ_Pins */
        case 0x11: required = 5u; break; /* SWJ_Clock */
        case 0x12: /* SWJ_Sequence */
            if (length < 2u)
            {
                return false;
            }
            required = 2u + ((data[1] == 0u ? 256u : data[1]) + 7u) / 8u;
            break;
        case 0x13: required = 2u; break; /* SWD_Configure */
        case 0x1d: /* SWD_Sequence */
            if (length < 2u)
            {
                return false;
            }
            required = 2u;
            output = 2u;
            for (unsigned int i = 0u; i < data[1]; i++)
            {
                if (required >= length)
                {
                    return false;
                }
                uint8_t sequence = data[required++];
                size_t bits = sequence & 0x3fu;
                size_t bytes = ((bits == 0u ? 64u : bits) + 7u) / 8u;
                if ((sequence & 0x80u) != 0u)
                {
                    output += bytes;
                }
                else
                {
                    required += bytes;
                }
            }
            break;
        default:
            /* This firmware advertises SWD only; no queued or vendor commands. */
            return false;
    }
    return (required <= length) && (output <= response_size);
}
