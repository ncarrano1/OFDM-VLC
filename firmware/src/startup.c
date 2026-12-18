/*
 * Reset handler, vector table and fault handlers for the STM32H750 (no vendor startup file, no libc).
 * Memory: .data/.bss/stack in DTCM (CPU-only, zero wait), DMA buffers in AXI SRAM (.axisram_bss), code in flash.
 */
#include <stdint.h>

#include "irq.h"
#include "leds.h"
#include "log.h"
#include "stm32h7xx.h"

extern uint32_t _sidata, _sdata, _edata, _sbss, _ebss, _saxi_bss, _eaxi_bss, _estack;
extern int main(void);


typedef void (*vector_t)(void);

#define N_IRQ 150   /* STM32H750: IRQ numbers 0..149 */

/* Every IRQ defaults to Default_Handler, then the used ones are overridden: intended. */
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Woverride-init"
__attribute__((section(".isr_vector"), used)) const vector_t g_vectors[16 + N_IRQ] = {
    [0] = (vector_t)(uintptr_t)&_estack,
    [1] = Reset_Handler,
    [2] = Default_Handler,       /* NMI */
    [3] = HardFault_Handler,
    [4] = MemManage_Handler,
    [5] = BusFault_Handler,
    [6] = UsageFault_Handler,
    [11] = Default_Handler,      /* SVCall */
    [12] = Default_Handler,      /* DebugMonitor */
    [14] = Default_Handler,      /* PendSV */
    [15] = SysTick_Handler,
    [16 ... 16 + N_IRQ - 1] = Default_Handler,
    [16 + DMA1_Stream0_IRQn] = DMA1_Stream0_IRQHandler,
    [16 + DMA2_Stream1_IRQn] = DMA2_Stream1_IRQHandler,
    [16 + DCMI_IRQn] = DCMI_IRQHandler,
    [16 + OTG_HS_IRQn] = OTG_HS_IRQHandler,
};
#pragma GCC diagnostic pop

void Reset_Handler(void)
{
    /* FPU first (CP10/CP11 full access): the compiler may use FP registers anywhere after this point. */
    SCB->CPACR |= (0xFu << 20);
    __DSB();
    __ISB();
    SCB->VTOR = (uint32_t)(uintptr_t)g_vectors;

    uint32_t *src = &_sidata, *dst = &_sdata;
    while (dst < &_edata)
        *dst++ = *src++;
    for (dst = &_sbss; dst < &_ebss;)
        *dst++ = 0u;
    for (dst = &_saxi_bss; dst < &_eaxi_bss;)   /* also initialises the AXI SRAM ECC */
        *dst++ = 0u;
    __DSB();

    (void)main();
    for (;;) {
    }
}

void Default_Handler(void)
{
    leds_fault_loop();
}

/* Fault report for the debugger and the RTT log: stacked PC/LR and the fault status registers.
 * One handler serves HardFault, MemManage, BusFault and UsageFault; IPSR says which one fired. */
volatile uint32_t g_fault_info[8];

void fault_report(uint32_t *frame) __attribute__((used, noreturn));
void fault_report(uint32_t *frame)
{
    static const char *const names[] = { "fault", "fault", "fault", "HardFault", "MemManage", "BusFault",
                                         "UsageFault" };
    uint32_t ipsr = __get_IPSR() & 0x1FFu;
    g_fault_info[0] = frame[6];          /* stacked PC */
    g_fault_info[1] = frame[5];          /* stacked LR */
    g_fault_info[2] = SCB->CFSR;
    g_fault_info[3] = SCB->HFSR;
    g_fault_info[4] = SCB->MMFAR;
    g_fault_info[5] = SCB->BFAR;
    g_fault_info[6] = ipsr;
    log_printf("\r\n*** %s: PC=0x%08lx LR=0x%08lx CFSR=0x%08lx HFSR=0x%08lx BFAR=0x%08lx\r\n",
               names[ipsr < 7u ? ipsr : 0u], (unsigned long)g_fault_info[0], (unsigned long)g_fault_info[1],
               (unsigned long)g_fault_info[2], (unsigned long)g_fault_info[3], (unsigned long)g_fault_info[5]);
    leds_fault_loop();
}

/* Pass the exception stack frame (MSP or PSP, from EXC_RETURN bit 2) to fault_report. */
__attribute__((naked)) void HardFault_Handler(void)
{
    __asm volatile("tst lr, #4\n"
                   "ite eq\n"
                   "mrseq r0, msp\n"
                   "mrsne r0, psp\n"
                   "b fault_report\n");
}

void MemManage_Handler(void) __attribute__((alias("HardFault_Handler")));
void BusFault_Handler(void) __attribute__((alias("HardFault_Handler")));
void UsageFault_Handler(void) __attribute__((alias("HardFault_Handler")));
