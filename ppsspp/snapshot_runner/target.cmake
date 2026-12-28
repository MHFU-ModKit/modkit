# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 sp00ktober
# Adds snapshot_runner to PPSSPP's own build, whose CMakeLists.txt stays as released: build.sh
# passes this file as CMAKE_PROJECT_PPSSPP_INCLUDE.
set(SNAPSHOT_RUNNER_DIR "${CMAKE_CURRENT_LIST_DIR}")

# linked as PPSSPP links its unittest program, once the top directory has defined all it needs
function(add_snapshot_runner)
    add_executable(snapshot_runner "${SNAPSHOT_RUNNER_DIR}/snapshot_runner.cpp")
    target_link_libraries(snapshot_runner
        ${COCOA_LIBRARY} ${QUARTZ_CORE_LIBRARY} ${IOKIT_LIBRARY} ${LinkCommon} Common)
endfunction()
cmake_language(DEFER CALL add_snapshot_runner)
