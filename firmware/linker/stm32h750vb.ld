/*
 * STM32H750VB (128 KB flash) memory map, RM0433 section 2.3.2.
 * Code and constants in flash; .data/.bss/stack in DTCM (CPU only, zero wait state);
 * DMA buffers (DAC/ADC sample rings, USB buffers) in AXI SRAM, which DMA1/DMA2 and the OTG_HS DMA can reach.
 */
ENTRY(Reset_Handler)

MEMORY
{
  FLASH   (rx)  : ORIGIN = 0x08000000, LENGTH = 128K
  DTCM    (rw)  : ORIGIN = 0x20000000, LENGTH = 128K
  AXISRAM (rw)  : ORIGIN = 0x24000000, LENGTH = 512K
  SRAM123 (rw)  : ORIGIN = 0x30000000, LENGTH = 288K
  SRAM4   (rw)  : ORIGIN = 0x38000000, LENGTH = 64K
}

_estack = ORIGIN(DTCM) + LENGTH(DTCM);
_min_stack_size = 0x4000;   /* 16 KB */

SECTIONS
{
  .isr_vector :
  {
    . = ALIGN(4);
    KEEP(*(.isr_vector))
    . = ALIGN(4);
  } > FLASH

  .text :
  {
    . = ALIGN(4);
    *(.text .text.*)
    *(.rodata .rodata.*)
    . = ALIGN(4);
  } > FLASH

  .ARM.exidx :
  {
    *(.ARM.exidx* .gnu.linkonce.armexidx.*)
  } > FLASH

  _sidata = LOADADDR(.data);
  .data :
  {
    . = ALIGN(4);
    _sdata = .;
    *(.data .data.*)
    . = ALIGN(4);
    _edata = .;
  } > DTCM AT > FLASH

  .bss (NOLOAD) :
  {
    . = ALIGN(4);
    _sbss = .;
    *(.bss .bss.*)
    *(COMMON)
    . = ALIGN(4);
    _ebss = .;
  } > DTCM

  .stack (NOLOAD) :
  {
    . = ALIGN(8);
    . = . + _min_stack_size;
  } > DTCM

  .axisram_bss (NOLOAD) :
  {
    . = ALIGN(32);
    _saxi_bss = .;
    *(.axisram_bss .axisram_bss.*)
    . = ALIGN(32);
    _eaxi_bss = .;
  } > AXISRAM

  _flash_used = LOADADDR(.data) + SIZEOF(.data) - ORIGIN(FLASH);
  ASSERT(_flash_used <= LENGTH(FLASH), "image does not fit in the STM32H750VB's 128 KB of flash")
}
