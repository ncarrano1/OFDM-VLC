/*
 * Bring-up log over SWD: a SEGGER-RTT-compatible control block in RAM. No extra pins (the SWD header has no
 * SWO). Read it with OpenOCD (`rtt setup 0x20000000 0x20000 "SEGGER RTT"`), J-Link RTT Viewer or probe-rs.
 * Writes never block: when the debugger is not reading, old text is kept and new text is dropped.
 */
#ifndef LOG_H
#define LOG_H

#include <stdarg.h>

void log_init(void);
void log_write(const char *s, unsigned len);
/* printf subset: %d %i %u %x %X %c %s %%, optional '0' flag, width, and 'l' (long, 32-bit here) */
void log_printf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void log_vprintf(const char *fmt, va_list ap);
/* snprintf with the same subset; always NUL-terminates; returns the length written */
int fmt_snprintf(char *buf, unsigned size, const char *fmt, ...) __attribute__((format(printf, 3, 4)));

#endif /* LOG_H */
