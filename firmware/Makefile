# ofdm_vlc firmware: plain GNU make build (works with macOS /usr/bin/make 3.81; no CMake needed).
#
#   make                  build build/ofdm_vlc_fw.{elf,bin,hex,map}
#   make flash            program over SWD with an ST-Link (OpenOCD)
#   make rtt              serve the RTT log on localhost:19021 (then: nc localhost 19021)
#   make clean
#
# Options (each gets its own build folder, so switching never mixes objects):
#   make STANDALONE=1     DAC ramp + RX capture at boot, no host needed
#   make FORCE_FS=1       enumerate at full speed through the USB3300
#   make DWC2_DMA=1       OTG_HS internal DMA instead of CPU FIFO copies
# CMakeLists.txt builds the same image with the same flags, for those who prefer CMake.

PREFIX  ?= arm-none-eabi-
CC      := $(PREFIX)gcc
OBJCOPY := $(PREFIX)objcopy
SIZE    := $(PREFIX)size

VARIANT := $(if $(filter 1,$(STANDALONE)),-standalone)$(if $(filter 1,$(FORCE_FS)),-fs)$(if $(filter 1,$(DWC2_DMA)),-dma)
BUILD   ?= build$(VARIANT)
TARGET  := $(BUILD)/ofdm_vlc_fw

TP   := third_party
TUSB := $(TP)/tinyusb/src

APP_SRC  := src/main.c src/startup.c src/system.c src/board.c src/log.c src/leds.c src/sense.c src/stream.c \
            src/ulpi_phy.c src/usb_app.c src/usb_desc.c src/libc_min.c
TUSB_SRC := $(TUSB)/tusb.c $(TUSB)/common/tusb_fifo.c $(TUSB)/device/usbd.c \
            $(TUSB)/portable/synopsys/dwc2/dcd_dwc2.c $(TUSB)/portable/synopsys/dwc2/dwc2_common.c

CPU  := -mcpu=cortex-m7 -mthumb -mfpu=fpv5-d16 -mfloat-abi=hard
DEFS := -DSTM32H750xx \
        $(if $(filter 1,$(STANDALONE)),-DOFDM_STANDALONE_TEST) \
        $(if $(filter 1,$(FORCE_FS)),-DOFDM_USB_FORCE_FS) \
        $(if $(filter 1,$(DWC2_DMA)),-DOFDM_USB_DWC2_DMA)
INC  := -Isrc -isystem src/libc -isystem $(TP)/cmsis_core/Include -isystem $(TP)/cmsis_device_h7/Include \
        -isystem $(TUSB)
WARN := -Wall -Wextra -Wshadow -Wformat=2 -Wstrict-prototypes -Wmissing-prototypes -Wdouble-promotion
CFLAGS := $(CPU) -std=gnu11 -O2 -g3 -ffunction-sections -fdata-sections -ffreestanding -fno-common \
          $(WARN) $(DEFS) $(INC) -MMD -MP
LDFLAGS := $(CPU) -T linker/stm32h750vb.ld -nostdlib -nostartfiles -Wl,--gc-sections -Wl,-Map=$(TARGET).map \
           -Wl,--print-memory-usage -Wl,--no-warn-rwx-segments

APP_OBJ  := $(APP_SRC:%.c=$(BUILD)/obj/%.o)
TUSB_OBJ := $(TUSB_SRC:%.c=$(BUILD)/obj/%.o)
OBJ      := $(APP_OBJ) $(TUSB_OBJ)

# Third-party sources: same warnings minus the prototype checks their style does not follow, and -Wtype-limits
# (usbd.c compares against BUILTIN_DRIVER_COUNT, 0 here because no built-in class is used).
$(TUSB_OBJ): EXTRA_CFLAGS := -Wno-missing-prototypes -Wno-strict-prototypes -Wno-type-limits

.PHONY: all clean flash rtt
all: $(TARGET).elf $(TARGET).bin $(TARGET).hex
	@$(SIZE) $(TARGET).elf

$(BUILD)/obj/%.o: %.c
	@mkdir -p $(dir $@)
	@echo "CC $<"
	@$(CC) $(CFLAGS) $(EXTRA_CFLAGS) -c $< -o $@

$(TARGET).elf: $(OBJ) linker/stm32h750vb.ld
	@echo "LD $@"
	@$(CC) $(LDFLAGS) $(OBJ) -lgcc -o $@

$(TARGET).bin: $(TARGET).elf
	@$(OBJCOPY) -O binary $< $@

$(TARGET).hex: $(TARGET).elf
	@$(OBJCOPY) -O ihex $< $@

flash: $(TARGET).elf
	openocd -f interface/stlink.cfg -f target/stm32h7x.cfg -c "program $(TARGET).elf verify reset exit"

rtt:
	openocd -f interface/stlink.cfg -f target/stm32h7x.cfg -c "init" \
	        -c "rtt setup 0x20000000 0x20000 \"SEGGER RTT\"" -c "rtt start" -c "rtt server start 19021 0"

clean:
	rm -rf build build-*

-include $(OBJ:.o=.d)
