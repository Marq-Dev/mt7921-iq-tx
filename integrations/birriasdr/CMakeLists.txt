# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
#
# Builds iqtx_receive, a receiver for a chip on which iqtx already runs, from BirriaSDR-research's own files. They are not part of this repository:
# CMake fetches the pinned version, or -DBIRRIASDR_DIR=... names a copy.
cmake_minimum_required(VERSION 3.18)
if(POLICY CMP0135)
    cmake_policy(SET CMP0135 NEW)   # files of a fetched archive get the time of unpacking
endif()
project(iqtx_receive C)
include(CTest)
include(FetchContent)

set(BIRRIASDR_COMMIT 207af094c86b00c44e69e633b38395639b069bce)
set(BIRRIASDR_DIR "" CACHE PATH "A copy of BirriaSDR-research. Empty: fetch it")
if(NOT BIRRIASDR_DIR)
    FetchContent_Declare(birriasdr URL https://github.com/Tangy-Soup/BirriaSDR-research/archive/${BIRRIASDR_COMMIT}.tar.gz
        SOURCE_SUBDIR only-the-files)   # not its own CMakeLists.txt
    FetchContent_MakeAvailable(birriasdr)
    set(BIRRIASDR_DIR ${birriasdr_SOURCE_DIR})
endif()

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_C_STANDARD 11)
add_compile_options(-Wall -Wextra)
add_compile_definitions(_POSIX_C_SOURCE=200809L $<$<PLATFORM_ID:Darwin>:_DARWIN_C_SOURCE>)
include_directories(${BIRRIASDR_DIR} ${BIRRIASDR_DIR}/include ${BIRRIASDR_DIR}/src)

find_package(Threads REQUIRED)
find_package(PkgConfig QUIET)
if(PkgConfig_FOUND)
    pkg_check_modules(PC_LIBUSB QUIET libusb-1.0)
endif()
find_path(LIBUSB_INCLUDE_DIR libusb.h HINTS ${PC_LIBUSB_INCLUDE_DIRS} PATH_SUFFIXES libusb-1.0 REQUIRED)
find_library(LIBUSB_LIBRARY NAMES usb-1.0 HINTS ${PC_LIBUSB_LIBRARY_DIRS} REQUIRED)
include_directories(${LIBUSB_INCLUDE_DIR})

set(CHIP rf tune gain capture filter detect chain frame)      # without boot, which attach.c replaces
list(TRANSFORM CHIP PREPEND ${BIRRIASDR_DIR}/src/chips/mt7921_)
list(TRANSFORM CHIP APPEND .c)
set(CORE ${BIRRIASDR_DIR}/src/device.c ${BIRRIASDR_DIR}/src/io.c ${CHIP})

add_executable(iqtx_receive receive.c attach.c ${CORE} ${BIRRIASDR_DIR}/src/stream.c ${BIRRIASDR_DIR}/src/decimate.c
    ${BIRRIASDR_DIR}/src/usb.c ${BIRRIASDR_DIR}/src/usb_stream.c ${BIRRIASDR_DIR}/src/chips/mt7925.c)
target_link_libraries(iqtx_receive ${LIBUSB_LIBRARY} Threads::Threads)

if(BUILD_TESTING)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(SOURCES ${CMAKE_CURRENT_SOURCE_DIR}/../../src)
    # A model of the registers instead of USB: nothing in it can reach an adapter
    add_executable(test_attach test_attach.c ${CORE})
    target_link_libraries(test_attach Threads::Threads)
    add_test(NAME list_of_settings COMMAND ${Python3_EXECUTABLE} -c "from mt7921tx import turnaround; turnaround.without_values('kept.txt')")
    set_tests_properties(list_of_settings PROPERTIES ENVIRONMENT PYTHONPATH=${SOURCES} FIXTURES_SETUP kept)
    add_test(NAME attach COMMAND test_attach kept.txt)
    set_tests_properties(attach PROPERTIES FIXTURES_REQUIRED kept)
    # Without a line on standard input it ends, and has opened nothing
    add_test(NAME opens_nothing COMMAND sh -c "test \"$($<TARGET_FILE:iqtx_receive> --frequency 2424000000 --rate 40000000 --chain 0 none.cs16 4096 < /dev/null)\" = ready && test ! -e none.cs16")
endif()
