cmake_minimum_required(VERSION 3.16)
project(uni_edu_arm_motion_ruckig LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

set(BUILD_CLOUD_CLIENT OFF CACHE BOOL "" FORCE)
set(BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
set(BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(BUILD_PYTHON_MODULE OFF CACHE BOOL "" FORCE)
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)

add_subdirectory(${CMAKE_CURRENT_LIST_DIR}/../../vendor/ruckig
                 ${CMAKE_CURRENT_BINARY_DIR}/ruckig)

add_executable(arm_motion_ruckig arm_motion_ruckig.cpp)
target_link_libraries(arm_motion_ruckig PRIVATE ruckig)
target_include_directories(arm_motion_ruckig PRIVATE
    ${CMAKE_CURRENT_LIST_DIR}/../../vendor/ruckig/third_party
)

install(TARGETS arm_motion_ruckig RUNTIME DESTINATION bin)
