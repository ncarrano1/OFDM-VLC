/*
 * ADC1, 16-bit, software-triggered single conversions, long sampling time (810.5 cycles): the inputs are slow
 * (PD_DC has 1 k + 100 nF; CC has 5.1 k Rd), so accuracy matters more than speed.
 * Kernel clock: per_ck = HSI 64 MHz (ADCSEL = per_ck), ADC prescaler /4 = 16 MHz (rev V divides by 2 again).
 * VREF+ = VDDA = 3V3_A (AMS1117 U7), so 65535 counts = 3300 mV.
 *
 * Type-C power class (5.1 k Rd, USB Type-C spec vRd ranges, CC voltage of the connected CC pin):
 *   < 0.20 V none, 0.20..0.66 V default USB, 0.66..1.23 V 1.5 A, > 1.23 V 3.0 A.
 */
#include "sense.h"

#include "board.h"
#include "protocol.h"
#include "system.h"

volatile sense_t g_sense;

static const uint8_t s_channels[3] = { ADC_CH_PD_DC, ADC_CH_CC1, ADC_CH_CC2 };
static unsigned s_rr;           /* round-robin index */
static int s_busy;
static uint32_t s_acc[3], s_cnt[3];

void sense_init(void)
{
    RCC->D3CCIPR = (RCC->D3CCIPR & ~RCC_D3CCIPR_ADCSEL) | (2u << RCC_D3CCIPR_ADCSEL_Pos);   /* per_ck (HSI) */
    RCC->AHB1ENR |= RCC_AHB1ENR_ADC12EN;
    (void)RCC->AHB1ENR;
    ADC12_COMMON->CCR = (ADC12_COMMON->CCR & ~(ADC_CCR_CKMODE | ADC_CCR_PRESC)) | (2u << ADC_CCR_PRESC_Pos);  /* /4 */

    ADC1->CR &= ~ADC_CR_DEEPPWD;                 /* leave deep power-down */
    ADC1->CR |= ADC_CR_ADVREGEN;                 /* internal regulator */
    delay_us(50u);
    ADC1->CR = (ADC1->CR & ~ADC_CR_BOOST) | ADC_CR_BOOST_0;   /* rev V: 6.25..12.5 MHz; rev Y: boost on */

    ADC1->CR &= ~ADC_CR_ADCALDIF;                /* single-ended calibration, with linearity */
    ADC1->CR |= ADC_CR_ADCALLIN;
    ADC1->CR |= ADC_CR_ADCAL;
    uint32_t t0 = millis();
    while ((ADC1->CR & ADC_CR_ADCAL) && millis() - t0 < 100u) {
    }

    ADC1->CFGR = ADC_CFGR_OVRMOD;                /* 16-bit, single conversion, software trigger, DR only */
    ADC1->SMPR2 = (7u << ADC_SMPR2_SMP14_Pos) | (7u << ADC_SMPR2_SMP16_Pos) | (7u << ADC_SMPR2_SMP17_Pos);
    ADC1->PCSEL |= (1u << ADC_CH_PD_DC) | (1u << ADC_CH_CC1) | (1u << ADC_CH_CC2);

    ADC1->ISR = ADC_ISR_ADRDY;
    ADC1->CR |= ADC_CR_ADEN;
    t0 = millis();
    while (!(ADC1->ISR & ADC_ISR_ADRDY) && millis() - t0 < 100u) {
    }
}

static void start(uint8_t ch)
{
    ADC1->SQR1 = (uint32_t)ch << ADC_SQR1_SQ1_Pos;   /* L = 0: one conversion */
    ADC1->ISR = ADC_ISR_EOC;
    ADC1->CR |= ADC_CR_ADSTART;
}

static uint16_t to_mv(uint32_t raw) { return (uint16_t)((raw * 3300u + 32767u) / 65535u); }

static uint8_t classify(uint16_t cc1, uint16_t cc2)
{
    uint16_t v = cc1 > cc2 ? cc1 : cc2;
    if (v < 200u)
        return OVLC_PWR_UNKNOWN;
    if (v < 660u)
        return OVLC_PWR_DEFAULT;
    if (v < 1230u)
        return OVLC_PWR_1A5;
    return OVLC_PWR_3A0;
}

static void publish(unsigned i, uint16_t mv)
{
    if (i == 0)
        g_sense.pd_dc_mv = mv;
    else if (i == 1)
        g_sense.cc1_mv = mv;
    else
        g_sense.cc2_mv = mv;
    if (i != 0)
        g_sense.power_class = classify(g_sense.cc1_mv, g_sense.cc2_mv);
}

void sense_measure_all(void)
{
    for (unsigned i = 0; i < 3u; i++) {
        uint32_t acc = 0;
        for (unsigned k = 0; k < 8u; k++) {
            start(s_channels[i]);
            uint32_t t0 = millis();
            while (!(ADC1->ISR & ADC_ISR_EOC) && millis() - t0 < 5u) {
            }
            acc += ADC1->DR;
        }
        publish(i, to_mv(acc / 8u));
    }
    s_busy = 0;
}

void sense_poll(void)
{
    if (!s_busy) {
        start(s_channels[s_rr]);
        s_busy = 1;
        return;
    }
    if (!(ADC1->ISR & ADC_ISR_EOC))
        return;
    s_acc[s_rr] += ADC1->DR;
    if (++s_cnt[s_rr] == 16u) {                      /* average 16 conversions per channel (~2 ms each) */
        publish(s_rr, to_mv(s_acc[s_rr] / 16u));
        s_acc[s_rr] = 0;
        s_cnt[s_rr] = 0;
        s_rr = (s_rr + 1u) % 3u;
    }
    s_busy = 0;
}
