#include "boot_read.h"

enum { Z50II_BOOT_READ_BYTES = 65536u };
#define Z50II_READ_INVALID UINT32_C(0x80000001)

uint32_t z50ii_boot_read(void *context, int32_t fd, void *buffer, uint32_t bytes, uint32_t *done)
{
    if (!done)
        return Z50II_READ_INVALID;
    *done = 0u;
    if (!context || fd < 0 || !buffer || !bytes || bytes > Z50II_BOOT_READ_BYTES)
        return Z50II_READ_INVALID;
    Z50IINativeCardRead read = *(const Z50IINativeCardRead *)context;
    if (!read)
        return Z50II_READ_INVALID;

    /* Return to the caller's deadline and mount checks after each native read. */
    uint32_t actual = UINT32_MAX;
    uint32_t status = read(fd, buffer, bytes, &actual);
    if (status != 0u)
        return status;
    if (actual > bytes)
        return Z50II_READ_INVALID;
    *done = actual;
    return 0u;
}
