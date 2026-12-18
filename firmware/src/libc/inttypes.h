/* <inttypes.h> for this freestanding build (no newlib). TinyUSB only needs the PRI* macros, for debug prints. */
#ifndef OFDM_VLC_INTTYPES_H
#define OFDM_VLC_INTTYPES_H

#include <stdint.h>

#define PRId8  "d"
#define PRIu8  "u"
#define PRIx8  "x"
#define PRId16 "d"
#define PRIu16 "u"
#define PRIx16 "x"
#define PRIX16 "X"
#define PRId32 "ld"
#define PRIi32 "li"
#define PRIu32 "lu"
#define PRIx32 "lx"
#define PRIX32 "lX"

#endif
