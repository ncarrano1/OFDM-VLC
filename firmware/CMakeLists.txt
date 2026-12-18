cmake_minimum_required(VERSION 3.20)

# Cross toolchain by default: `cmake -B build && cmake --build build`
if(NOT CMAKE_TOOLCHAIN_FILE)
  set(CMAKE_TOOLCHAIN_FILE "${CMAKE_CURRENT_SOURCE_DIR}/cmake/arm-none-eabi.cmake")
endif()

project(ofdm_vlc_fw VERSION 1.0 LANGUAGES C ASM)

option(OFDM_STANDALONE_TEST "Start a DAC ramp and RX capture at boot, without a host" OFF)
option(OFDM_USB_FORCE_FS    "Run USB at full speed only (bring-up fallback)" OFF)
option(OFDM_USB_DWC2_DMA    "Use the OTG_HS internal DMA instead of CPU FIFO copies" OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

set(TP   "${CMAKE_CURRENT_SOURCE_DIR}/third_party")
set(TUSB "${TP}/tinyusb/src")

set(APP_SOURCES
  src/main.c src/startup.c src/system.c src/board.c src/log.c src/leds.c src/sense.c src/stream.c
  src/ulpi_phy.c src/usb_app.c src/usb_desc.c src/libc_min.c)
set(TUSB_SOURCES
  ${TUSB}/tusb.c ${TUSB}/common/tusb_fifo.c ${TUSB}/device/usbd.c
  ${TUSB}/portable/synopsys/dwc2/dcd_dwc2.c ${TUSB}/portable/synopsys/dwc2/dwc2_common.c)

add_executable(ofdm_vlc_fw ${APP_SOURCES} ${TUSB_SOURCES})
set_target_properties(ofdm_vlc_fw PROPERTIES SUFFIX ".elf")

target_include_directories(ofdm_vlc_fw PRIVATE src)
target_include_directories(ofdm_vlc_fw SYSTEM PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src/libc"
  "${TP}/cmsis_core/Include" "${TP}/cmsis_device_h7/Include" "${TUSB}")

target_compile_definitions(ofdm_vlc_fw PRIVATE
  STM32H750xx
  $<$<BOOL:${OFDM_STANDALONE_TEST}>:OFDM_STANDALONE_TEST>
  $<$<BOOL:${OFDM_USB_FORCE_FS}>:OFDM_USB_FORCE_FS>
  $<$<BOOL:${OFDM_USB_DWC2_DMA}>:OFDM_USB_DWC2_DMA>)

set(CPU_FLAGS -mcpu=cortex-m7 -mthumb -mfpu=fpv5-d16 -mfloat-abi=hard)
target_compile_options(ofdm_vlc_fw PRIVATE
  ${CPU_FLAGS} -std=gnu11 -O2 -g3 -ffunction-sections -fdata-sections -ffreestanding -fno-common
  -Wall -Wextra -Wshadow -Wformat=2 -Wstrict-prototypes -Wmissing-prototypes -Wdouble-promotion)
# Third-party sources: the same warnings, minus the prototype checks their style does not follow and
# -Wtype-limits (usbd.c compares against BUILTIN_DRIVER_COUNT, which is 0 here because no built-in class is used).
set_source_files_properties(${TUSB_SOURCES} PROPERTIES COMPILE_OPTIONS
  "-Wno-missing-prototypes;-Wno-strict-prototypes;-Wno-type-limits")

target_link_options(ofdm_vlc_fw PRIVATE
  ${CPU_FLAGS} -T${CMAKE_CURRENT_SOURCE_DIR}/linker/stm32h750vb.ld -nostdlib -nostartfiles
  -Wl,--gc-sections -Wl,-Map=${CMAKE_CURRENT_BINARY_DIR}/ofdm_vlc_fw.map -Wl,--print-memory-usage
  -Wl,--no-warn-rwx-segments)
target_link_libraries(ofdm_vlc_fw PRIVATE gcc)

add_custom_command(TARGET ofdm_vlc_fw POST_BUILD
  COMMAND ${CMAKE_OBJCOPY} -O binary $<TARGET_FILE:ofdm_vlc_fw> ${CMAKE_CURRENT_BINARY_DIR}/ofdm_vlc_fw.bin
  COMMAND ${CMAKE_OBJCOPY} -O ihex $<TARGET_FILE:ofdm_vlc_fw> ${CMAKE_CURRENT_BINARY_DIR}/ofdm_vlc_fw.hex
  COMMAND ${CMAKE_SIZE} $<TARGET_FILE:ofdm_vlc_fw>
  VERBATIM)

# `cmake --build build --target flash`: program over SWD with an ST-Link (custom cable, see README)
add_custom_target(flash
  COMMAND openocd -f interface/stlink.cfg -f target/stm32h7x.cfg
          -c "program $<TARGET_FILE:ofdm_vlc_fw> verify reset exit"
  DEPENDS ofdm_vlc_fw USES_TERMINAL VERBATIM)

# `cmake --build build --target rtt`: serve the RTT log on localhost:19021 (then `nc localhost 19021`)
add_custom_target(rtt
  COMMAND openocd -f interface/stlink.cfg -f target/stm32h7x.cfg -c "init"
          -c "rtt setup 0x20000000 0x20000 \"SEGGER RTT\"" -c "rtt start" -c "rtt server start 19021 0"
  USES_TERMINAL VERBATIM)
