#ifndef Z50II_BOOT_READ_H
#define Z50II_BOOT_READ_H

#include <stdint.h>

typedef uint32_t (*Z50IINativeCardRead)(int32_t fd, void *buffer, uint32_t bytes, uint32_t *actual);

uint32_t z50ii_boot_read(void *context, int32_t fd, void *buffer, uint32_t bytes, uint32_t *done);

#endif
