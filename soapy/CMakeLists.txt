# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
#
#     cmake -S soapy -B soapy/build && cmake --build soapy/build && sudo cmake --install soapy/build
#     SoapySDRUtil --info                # lists mt7921au among the factories
#
# Without installing it: SOAPY_SDR_PLUGIN_PATH=soapy/build
cmake_minimum_required(VERSION 3.16)
project(SoapyMT7921AU LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-Wall -Wextra)
endif()

find_package(SoapySDR CONFIG REQUIRED)
SOAPY_SDR_MODULE_UTIL(TARGET mt7921auSupport SOURCES mt7921au.cpp)
