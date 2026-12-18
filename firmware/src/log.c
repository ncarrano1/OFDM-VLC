/* Minimal SEGGER-RTT-compatible up channel + a small printf. See log.h. */
#include "log.h"

#include <stdint.h>

#include "stm32h7xx.h"

#define RTT_UP_SIZE   4096u
#define RTT_DOWN_SIZE 16u

typedef struct {
    const char *name;
    char *buf;
    uint32_t size;
    volatile uint32_t wr;
    volatile uint32_t rd;
    uint32_t flags;          /* 0 = non-blocking, skip when full */
} rtt_ring_t;

typedef struct {
    char id[16];             /* "SEGGER RTT": the debugger scans RAM for it */
    int32_t max_up;
    int32_t max_down;
    rtt_ring_t up[1];
    rtt_ring_t down[1];
} rtt_cb_t;

static rtt_cb_t s_rtt __attribute__((aligned(16)));
static char s_up[RTT_UP_SIZE];
static char s_down[RTT_DOWN_SIZE];

void log_init(void)
{
    s_rtt.max_up = 1;
    s_rtt.max_down = 1;
    s_rtt.up[0] = (rtt_ring_t){ "Terminal", s_up, RTT_UP_SIZE, 0, 0, 0 };
    s_rtt.down[0] = (rtt_ring_t){ "Terminal", s_down, RTT_DOWN_SIZE, 0, 0, 0 };
    /* Write the ID last, so a debugger never finds a half-initialised block. */
    static const char id[] = "SEGGER RTT";
    __DMB();
    for (unsigned i = 0; i < sizeof(s_rtt.id); i++)
        s_rtt.id[i] = i < sizeof(id) ? id[i] : 0;
    __DMB();
}

void log_write(const char *s, unsigned len)
{
    uint32_t primask = __get_PRIMASK();
    __disable_irq();
    rtt_ring_t *r = &s_rtt.up[0];
    uint32_t wr = r->wr, rd = r->rd;
    for (unsigned i = 0; i < len; i++) {
        uint32_t next = (wr + 1u) % r->size;
        if (next == rd)
            break;                      /* full: drop the rest */
        r->buf[wr] = s[i];
        wr = next;
    }
    __DMB();
    r->wr = wr;
    __set_PRIMASK(primask);
}

/* ---------------------------------------------------------------- formatter */
typedef struct {
    char *buf;
    unsigned size, len;      /* buf == NULL: stream to RTT */
    char tmp[64];
    unsigned tlen;
} out_t;

static void out_flush(out_t *o)
{
    if (!o->buf && o->tlen)
        log_write(o->tmp, o->tlen);
    o->tlen = 0;
}

static void out_ch(out_t *o, char c)
{
    if (o->buf) {
        if (o->len + 1u < o->size)
            o->buf[o->len] = c;
        o->len++;
        return;
    }
    o->tmp[o->tlen++] = c;
    if (o->tlen == sizeof(o->tmp))
        out_flush(o);
}

static void out_num(out_t *o, uint32_t v, unsigned base, int upper, int neg, unsigned width, char pad)
{
    char d[12];
    unsigned n = 0;
    const char *digits = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    do {
        d[n++] = digits[v % base];
        v /= base;
    } while (v);
    unsigned total = n + (neg ? 1u : 0u);
    if (neg && pad == '0')
        out_ch(o, '-');
    while (total < width) {
        out_ch(o, pad);
        total++;
    }
    if (neg && pad != '0')
        out_ch(o, '-');
    while (n)
        out_ch(o, d[--n]);
}

static void format(out_t *o, const char *fmt, va_list ap)
{
    for (; *fmt; fmt++) {
        if (*fmt != '%') {
            out_ch(o, *fmt);
            continue;
        }
        fmt++;
        char pad = ' ';
        unsigned width = 0;
        if (*fmt == '0') {
            pad = '0';
            fmt++;
        }
        while (*fmt >= '0' && *fmt <= '9')
            width = width * 10u + (unsigned)(*fmt++ - '0');
        int is_long = 0;
        while (*fmt == 'l') {
            is_long = 1;
            fmt++;
        }
        switch (*fmt) {
        case 'd':
        case 'i': {
            long v = is_long ? va_arg(ap, long) : (long)va_arg(ap, int);
            out_num(o, v < 0 ? (uint32_t)(-(int64_t)v) : (uint32_t)v, 10u, 0, v < 0, width, pad);
            break;
        }
        case 'u':
        case 'x':
        case 'X': {
            uint32_t v = is_long ? (uint32_t)va_arg(ap, unsigned long) : (uint32_t)va_arg(ap, unsigned int);
            out_num(o, v, *fmt == 'u' ? 10u : 16u, *fmt == 'X', 0, width, pad);
            break;
        }
        case 'c': out_ch(o, (char)va_arg(ap, int)); break;
        case 's': {
            const char *s = va_arg(ap, const char *);
            unsigned n = 0;
            while (s[n])
                n++;
            while (n < width--)
                out_ch(o, ' ');
            while (*s)
                out_ch(o, *s++);
            break;
        }
        case '%': out_ch(o, '%'); break;
        case '\0': return;
        default: out_ch(o, '%'); out_ch(o, *fmt); break;
        }
    }
}

void log_vprintf(const char *fmt, va_list ap)
{
    out_t o = { 0 };
    format(&o, fmt, ap);
    out_flush(&o);
}

void log_printf(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    log_vprintf(fmt, ap);
    va_end(ap);
}

int fmt_snprintf(char *buf, unsigned size, const char *fmt, ...)
{
    out_t o = { .buf = buf, .size = size };
    va_list ap;
    va_start(ap, fmt);
    format(&o, fmt, ap);
    va_end(ap);
    if (size)
        buf[o.len < size ? o.len : size - 1u] = '\0';
    return (int)o.len;
}
