/* Interrupt handlers referenced by the vector table in startup.c. */
#ifndef IRQ_H
#define IRQ_H

void Reset_Handler(void) __attribute__((noreturn));
void Default_Handler(void);
void HardFault_Handler(void);
void MemManage_Handler(void);
void BusFault_Handler(void);
void UsageFault_Handler(void);
void SysTick_Handler(void);
void DMA1_Stream0_IRQHandler(void);   /* stream.c: DAC samples */
void DMA2_Stream1_IRQHandler(void);   /* stream.c: ADC samples */
void DCMI_IRQHandler(void);           /* stream.c: DCMI overrun */
void OTG_HS_IRQHandler(void);         /* usb_app.c */

#endif /* IRQ_H */
