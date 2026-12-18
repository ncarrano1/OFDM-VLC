/* <string.h> for this freestanding build (no newlib): the functions libc_min.c provides. */
#ifndef OFDM_VLC_STRING_H
#define OFDM_VLC_STRING_H

#include <stddef.h>

void *memcpy(void *restrict dst, const void *restrict src, size_t n);
void *memmove(void *dst, const void *src, size_t n);
void *memset(void *dst, int c, size_t n);
int memcmp(const void *a, const void *b, size_t n);
size_t strlen(const char *s);

#endif
