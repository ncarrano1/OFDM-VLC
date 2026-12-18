# Toolchain file: bare-metal Arm (arm-none-eabi-gcc on PATH, e.g. Homebrew's arm-none-eabi-gcc).
set(CMAKE_SYSTEM_NAME Generic)
set(CMAKE_SYSTEM_PROCESSOR arm)
set(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)   # no newlib: test-compile a library, never link

find_program(ARM_NONE_EABI_GCC arm-none-eabi-gcc REQUIRED)
get_filename_component(_tc_dir "${ARM_NONE_EABI_GCC}" DIRECTORY)

set(CMAKE_C_COMPILER   "${_tc_dir}/arm-none-eabi-gcc")
set(CMAKE_ASM_COMPILER "${_tc_dir}/arm-none-eabi-gcc")
set(CMAKE_OBJCOPY      "${_tc_dir}/arm-none-eabi-objcopy" CACHE FILEPATH "objcopy")
set(CMAKE_SIZE         "${_tc_dir}/arm-none-eabi-size" CACHE FILEPATH "size")

set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
