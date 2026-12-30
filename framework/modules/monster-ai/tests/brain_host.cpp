/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* brain.cpp's pure parts (src/brain_logic.h) for the host test, through ctypes. */
#include "../src/brain_logic.h"

extern "C" {
int brain_host_rows(void) { return BRAIN_ROWS; }
int brain_host_words(void) { return BRAIN_WORDS; }
int brain_host_check(const uint8_t *file, uint32_t size, uint32_t rows, brain_view_t *view)
{
    return brain_check(file, size, rows, view);
}
int brain_host_head(const uint8_t *file, uint32_t size, uint32_t rows, brain_view_t *view)
{
    return brain_head(file, size, rows, view);
}
int brain_host_same(const brain_view_t *left, const brain_view_t *right)
{
    return brain_same(left, right);
}
int brain_host_relocate(uint8_t *file, const brain_view_t *view, uint32_t load)
{
    return brain_relocate(file, view, load);
}
int brain_host_patch(const uint8_t *file, const brain_view_t *view, uint32_t load, uint8_t *row,
                     uint32_t address, uint32_t buffer, uint32_t bytes, uint32_t *mask)
{
    return brain_patch_row(file, view, load, row, address, buffer, bytes, mask);
}
int brain_host_unpatch(const uint8_t *file, const brain_view_t *view, uint32_t load, uint8_t *row)
{
    return brain_unpatch_row(file, view, load, row);
}
int brain_host_follow(int refused, const uint8_t *file, const brain_view_t *view, uint32_t load,
                      uint8_t *row, uint32_t address, uint32_t buffer, uint32_t bytes,
                      uint32_t *mask)
{
    return brain_follow_row(refused, file, view, load, row, address, buffer, bytes, mask);
}
uint32_t brain_host_in_image(const uint8_t *row, uint32_t load, uint32_t size)
{
    return brain_row_words(row, load, size);
}
const char *brain_host_error(int status) { return brain_error_text(status); }
int brain_host_stage(int raw, uint32_t taken, uint32_t *budget)
{
    const brain_stage_t plan = brain_stage_plan(raw, taken);
    *budget = plan.budget;
    return plan.route;
}
int brain_host_stage_raw(void) { return BRAIN_STAGE_RAW; }
int brain_host_stage_part(void) { return BRAIN_STAGE_PART; }
uint32_t brain_host_stage_max(void) { return BRAIN_STAGE_PART_MAX; }
const char *brain_host_stage_name(int route) { return brain_stage_name(route); }
}
