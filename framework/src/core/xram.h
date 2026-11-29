/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Private to inject.cpp, xram.cpp, volatile_interposer.cpp, npc.cpp and brain.cpp: the
 * injected-file table and the extra RAM its buffers live in.
 */
#ifndef MHFU_CORE_XRAM_H
#define MHFU_CORE_XRAM_H

#include <stdint.h>
#include <pspkerneltypes.h>    /* SceOff, ScePspDateTime */

#ifdef __cplusplus
extern "C" {
#endif

#define MHFU_INJECT_MAX   8
#define MHFU_MAX_SUBS     8

typedef struct {
    uint32_t off;     /* sub offset within the PAC */
    uint32_t size;
    uint32_t magic;   /* first u32 of the sub */
} sub_ent_t;

typedef struct {
    int            used;
    uint32_t       file_id;
    char           path[160];
    int            primed;        /* st_size and st_mtime hold the file read last */
    SceOff         st_size;
    ScePspDateTime st_mtime;
    /* xram blocks: kept for the entry's next read, since a bump allocator cannot free them */
    uint32_t       edited;        /* the edited PAC, or a relocate entry's grown one */
    uint32_t       edited_capacity;
    uint32_t       original;      /* the original PAC, the species match */
    uint32_t       original_capacity;
    uint32_t       file_size;
    int            nsubs;
    sub_ent_t      subs[MHFU_MAX_SUBS];
    uint32_t       hits;          /* in-game overwrites */
    /* First word where edit != orig; set only once both are read at the same size. The
     * 256-byte header is the same in both, and the engine reloads a buffer at the same
     * address, so this word tells pristine from done. */
    int            has_diff;
    uint32_t       diff_off;
    uint32_t       diff_orig;
    uint32_t       diff_edit;
    /* Relocate: buf holds a bigger PAC and get_subresource is redirected to it,
     * the only way past the raw buffer's fixed heap block without a disk edit. */
    int            relocate;
    uint32_t       orig_size;
    uint32_t       redirects;
    /* Relocate entries keep only the original's header in user RAM; the grown PAC is staged
     * into xram on first use, so the real PSP's volatile stays free until then. */
    uint8_t        orig_hdr[256];
    int            ready;         /* buf holds the grown PAC */
    int            tried;         /* a staging attempt failed; not retried until released */
} inject_entry_t;

extern inject_entry_t mhfu_inject_tab[MHFU_INJECT_MAX];

/* A relocate entry's grown PAC now sits in [address, address + cap): the one place that marks it
 * ready and hands its skeleton to the joint fix. inject.cpp. */
void mhfu_inject_relocate_ready(inject_entry_t *entry, uint32_t address, uint32_t cap, uint32_t size);
/* The block under a relocate entry is gone (volatile unlocked): forget it. inject.cpp. */
void mhfu_inject_relocate_drop(inject_entry_t *entry);

/* Where xram is, picked once by mhfu_xram_init. */
enum { XRAM_UNDECIDED = 0, XRAM_RAW, XRAM_VOLATILE };
extern int mhfu_xram_mode;

/* 16-byte-aligned bump allocation from xram; 0 when exhausted or the lock is busy. */
uint32_t mhfu_xram_alloc(uint32_t bytes);

/* Reads path into the xram block *address_ptr, allocating one when it is missing or too small;
 * the file's size, 0 on failure. */
uint32_t mhfu_xram_read(const char *path, uint32_t *address_ptr, uint32_t *cap);

/* path read into a block of its own for good, in the RAW window only: its address and *size, 0
 * when unreadable, out of room or in any other mode, whose volatile partition is only lent for a
 * quest. */
uint32_t mhfu_xram_stage_file(const char *path, uint32_t *size);

/* path read into a block of its own in user-partition memory (partition 2, low), for good: its
 * address and *size, *taken the block's bytes (the file plus 64 for the alignment, to 256). 0 when
 * unreadable, or when the block would pass `budget` bytes; the caller keeps the running total.
 * Works in every mode and never touches volatile or the raw window. */
uint32_t mhfu_xram_stage_part(const char *path, uint32_t budget, uint32_t *size, uint32_t *taken);

/* The first min(length, size) bytes of path into dst: how many, 0 when unreadable or under 0x40 bytes.
 * Stages nothing. */
uint32_t mhfu_xram_peek(const char *path, void *dst, uint32_t length);

/* Appends a line to ms0:/PSP/mhfu_brute_debug.txt; skipped while ms0 I/O is unsafe. */
void mhfu_xram_log(const char *fmt, ...);

#ifdef __cplusplus
}
#endif

#endif /* MHFU_CORE_XRAM_H */
