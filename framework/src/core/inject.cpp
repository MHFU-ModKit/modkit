/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * Live model injection: the engine builds a big monster from our edited PAC instead of
 * the one it loaded, with no disk edits.
 *
 * Every raw sub-resource reaches the EBOOT parsers through get_subresource(pkg, type),
 * called on the raw PAC before the overlay restructures it. A detour there either
 * redirects pkg to a grown PAC (relocate) or overwrites the raw buffer in place (same
 * size). Both match by content against the original file, so no file id is needed.
 */
#include "mhfu/inject.h"
#include "mhfu/log.h"
#include "mhfu/world.h"        /* mhfu_world_ms0_io_safe */
#include "mhfu/mips.h"
#include "mhfu/ai.h"           /* mhfu_on_ai_overlay_loaded */
#include "mhfu/events.h"
#include "internal.h"
#include "xram.h"
#include "addresses.gen.h"

#include <pspiofilemgr.h>
#include <psputils.h>          /* sceKernelDcacheWritebackRange */
#include <string.h>
#include <stdio.h>             /* snprintf */

static const char k_owner[] = "mhfu_inject";

#define DESCR_MAX      0x200u        /* resource-table rows the engine scans */

/* The prologue words each detour displaces; the detour refuses an address that holds
 * anything else. */
#define GETSUB_DISP0          mips_addiu(MIPS_REG_SP, MIPS_REG_SP, -0x10)
#define GETSUB_DISP1          mips_sw(MIPS_REG_RA, 0x0C, MIPS_REG_SP)
#define MODEL_SETUP_DISP0     mips_addiu(MIPS_REG_SP, MIPS_REG_SP, -0x20)
#define MODEL_SETUP_DISP1     mips_sw(MIPS_REG_RA, 0x1C, MIPS_REG_SP)

inject_entry_t  mhfu_inject_tab[MHFU_INJECT_MAX];
static int      g_getsub_hooked;
static int      g_model_armed;          /* overlay and section events subscribed */
static uint32_t g_joint_skel;           /* the skeleton handed to the joint fix, 0 none */

static inline uint32_t rd32(uint32_t address) { return *(volatile uint32_t *)address; }
static inline int gmem_ok(uint32_t address)
{
    return address >= MHFU_MAIN_RAM && address < MHFU_USER_RAM_END;
}

static void install_model_setup_hook(void);

/* Clears what entry last loaded, keeping its registration and its xram blocks, which a bump
 * allocator cannot free and the next read reuses. */
static void reset_entry(inject_entry_t *entry)
{
    if (g_joint_skel && entry->edited && g_joint_skel - entry->edited < entry->edited_capacity) {
        mhfu_joint_fix_skeleton(0);
        g_joint_skel = 0;
    }
    entry->primed = 0; entry->file_size = 0; entry->nsubs = 0; entry->has_diff = 0;
    entry->redirects = 0; entry->ready = 0; entry->tried = 0;
}

static inject_entry_t *find_entry(uint32_t file_id)
{
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++)
        if (mhfu_inject_tab[table_index].used && mhfu_inject_tab[table_index].file_id == file_id)
            return &mhfu_inject_tab[table_index];
    return 0;
}

/* file_id's entry, or a free one claimed for it; 0 when the table is full. */
static inject_entry_t *claim_entry(uint32_t file_id)
{
    inject_entry_t *entry = find_entry(file_id);
    if (entry) return entry;
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++) {
        entry = &mhfu_inject_tab[table_index];
        if (entry->used) continue;
        reset_entry(entry);
        entry->used = 1;
        entry->file_id = file_id;
        entry->path[0] = 0;
        return entry;
    }
    mhfu_log("[inject] table full");
    return 0;
}

/* Sub table of the PAC in entry->edited: u32 count, then (off, size) pairs. */
static void parse_subs(inject_entry_t *entry)
{
    entry->nsubs = 0;
    if (!entry->edited || entry->file_size < 8) return;
    uint32_t sub_count = rd32(entry->edited);
    if (sub_count > MHFU_MAX_SUBS) sub_count = MHFU_MAX_SUBS;
    for (uint32_t sub_index = 0; sub_index < sub_count; sub_index++) {
        uint32_t off  = rd32(entry->edited + 4 + sub_index * 8);
        uint32_t size = rd32(entry->edited + 8 + sub_index * 8);
        if (off == 0 || size == 0 || off + size > entry->file_size) {
            entry->subs[sub_index].off = entry->subs[sub_index].size =
                entry->subs[sub_index].magic = 0;
            entry->nsubs = sub_index + 1;
            continue;
        }
        entry->subs[sub_index].off   = off;
        entry->subs[sub_index].size  = size;
        entry->subs[sub_index].magic = rd32(entry->edited + off);
        entry->nsubs = sub_index + 1;
    }
}

/* Same-size edit: the edit and <path>.orig, which identifies the species so a look-alike
 * monster never matches. 0 once the edit is ready to apply. */
static int read_file(inject_entry_t *entry)
{
    entry->has_diff = 0;                         /* no overwrite from a half-read buffer */
    entry->file_size = mhfu_xram_read(entry->path, &entry->edited, &entry->edited_capacity);
    if (!entry->file_size) return -1;
    parse_subs(entry);

    char orig_edit_path[176];
    snprintf(orig_edit_path, sizeof(orig_edit_path), "%s.orig", entry->path);
    uint32_t orig_bytes = mhfu_xram_read(orig_edit_path, &entry->original, &entry->original_capacity);
    if (!orig_bytes) {
        mhfu_log("[inject] no usable %s: the edit is not applied", orig_edit_path);
        return -2;
    }
    if (orig_bytes != entry->file_size) {
        mhfu_log("[inject] %s is %uB, the edit %uB: a same-size edit only (else inject_relocate)",
                 orig_edit_path, (unsigned)orig_bytes, (unsigned)entry->file_size);
        return -3;
    }

    for (uint32_t offset = 0; offset + 4 <= entry->file_size; offset += 4) {
        uint32_t edit_word = rd32(entry->edited + offset), orig_word = rd32(entry->original + offset);
        if (edit_word != orig_word) {
            entry->has_diff = 1;
            entry->diff_off = offset; entry->diff_orig = orig_word; entry->diff_edit = edit_word;
            break;
        }
    }
    if (!entry->has_diff) {
        mhfu_log("[inject] WARNING edit == orig (no geometry change?)");
        return -4;
    }
    mhfu_log("[inject] diff fingerprint @+0x%X orig=0x%08X edit=0x%08X",
             (unsigned)entry->diff_off, (unsigned)entry->diff_orig, (unsigned)entry->diff_edit);
    return 0;
}

/* Reads a same-size edit when forced or when its size or mtime changed; 0 on a new
 * read, 1 when unchanged, <0 on failure. */
static int refresh(inject_entry_t *entry, int force)
{
    SceIoStat file_stat;
    memset(&file_stat, 0, sizeof(file_stat));
    if (sceIoGetstat(entry->path, &file_stat) < 0) return -1;
    if (!force && entry->primed && entry->st_size == file_stat.st_size
        && memcmp(&entry->st_mtime, &file_stat.sce_st_mtime, sizeof(ScePspDateTime)) == 0)
        return 1;
    entry->st_size = file_stat.st_size; entry->st_mtime = file_stat.sce_st_mtime; entry->primed = 1;
    if (read_file(entry) != 0) return -2;
    mhfu_log("[inject] loaded edit file=%u (%uB, %d subs), applied on the game thread",
             (unsigned)entry->file_id, (unsigned)entry->file_size, entry->nsubs);
    install_model_setup_hook();              /* the overlay may have loaded before the file */
    return 0;
}

/* If buf is a registered file's raw PAC and still pristine (256-byte header and the
 * diff word match the original), overwrite all of it with the edit. 1 on overwrite. */
static int try_overwrite_buffer(uint32_t buffer)
{
    if (!gmem_ok(buffer)) return 0;
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++) {
        inject_entry_t *entry = &mhfu_inject_tab[table_index];
        if (!entry->used || entry->relocate || !entry->has_diff) continue;
        if (!gmem_ok(buffer + entry->file_size - 1)) continue;
        uint32_t compare_bytes = entry->file_size < 256 ? entry->file_size : 256;
        /* not our species */
        if (memcmp((const void *)buffer, (const void *)entry->original, compare_bytes) != 0) continue;
        uint32_t cur = rd32(buffer + entry->diff_off);
        if (cur == entry->diff_edit) return 0;     /* already our edit */
        if (cur != entry->diff_orig) continue;     /* mid-write or someone else's */
        memcpy((void *)buffer, (const void *)entry->edited, entry->file_size);
        sceKernelDcacheWritebackRange((void *)buffer, entry->file_size);
        entry->hits++;
        mhfu_log("[inject] OVERWROTE raw buffer file=%u @0x%08X (%uB)",
                 (unsigned)entry->file_id, (unsigned)buffer, (unsigned)entry->file_size);
        return 1;
    }
    return 0;
}

extern "C" void mhfu_inject_relocate_ready(inject_entry_t *entry, uint32_t address, uint32_t cap,
                                           uint32_t size)
{
    entry->edited = address; entry->edited_capacity = cap; entry->file_size = size;
    entry->ready = 1; entry->tried = 0;
    parse_subs(entry);
    for (int sub_index = 0; sub_index < entry->nsubs; sub_index++) {
        if (entry->subs[sub_index].magic != MHFU_SKELETON_MAGIC) continue;
        g_joint_skel = address + entry->subs[sub_index].off;
        mhfu_joint_fix_skeleton(g_joint_skel);
        break;
    }
}

/* Still registered: staged again at its next use. */
extern "C" void mhfu_inject_relocate_drop(inject_entry_t *entry)
{
    reset_entry(entry);
    entry->edited = 0; entry->edited_capacity = 0;
}

/* Stages a relocate entry's grown PAC into xram; on a real PSP this is where volatile
 * gets locked. One attempt until the entry is released. 1 once ready. */
static int stage_relocate(inject_entry_t *entry)
{
    if (entry->ready) return 1;
    if (entry->tried) return 0;
    /* keeps a new block on failure */
    uint32_t grown_bytes = mhfu_xram_read(entry->path, &entry->edited, &entry->edited_capacity);
    if (!grown_bytes) {
        entry->tried = 1;
        mhfu_xram_log("[realhw] relocate STAGE FAILED file=%u (volatile lock/read?) -> native",
                      (unsigned)entry->file_id);
        return 0;
    }
    mhfu_inject_relocate_ready(entry, entry->edited, entry->edited_capacity, grown_bytes);
    mhfu_log("[inject] RELOCATE staged file=%u grown=%uB@0x%08X",
             (unsigned)entry->file_id, (unsigned)grown_bytes, (unsigned)entry->edited);
    mhfu_xram_log("[realhw] relocate STAGED file=%u grown=%uB@0x%08X",
                  (unsigned)entry->file_id, (unsigned)grown_bytes, (unsigned)entry->edited);
    return 1;
}

/* If a0 is a relocate species' raw buffer (its first 256 bytes equal the original's),
 * point a0 at the grown PAC. 1 if redirected. */
static int try_redirect_pkg(mhfu_regs_t *regs)
{
    uint32_t a0 = regs->a0;
    if (!gmem_ok(a0) || !gmem_ok(a0 + 255)) return 0;
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++) {
        inject_entry_t *entry = &mhfu_inject_tab[table_index];
        if (!entry->used || !entry->relocate || entry->orig_size < 0x40) continue;
        if (memcmp((const void *)a0, entry->orig_hdr, 256) != 0) continue; /* not our species */
        if (!stage_relocate(entry)) continue;   /* failed: the engine uses the native PAC */
        regs->a0 = entry->edited;
        if (entry->redirects == 0) {
            mhfu_log("[inject] RELOCATE redirect file=%u a0 0x%08X -> 0x%08X (grown %uB)",
                     (unsigned)entry->file_id, (unsigned)a0, (unsigned)entry->edited,
                     (unsigned)entry->file_size);
            mhfu_xram_log("[realhw] redirect FIRED file=%u a0=0x%08X -> 0x%08X grown=%uB",
                          (unsigned)entry->file_id, (unsigned)a0, (unsigned)entry->edited,
                          (unsigned)entry->file_size);
        }
        entry->redirects++;
        return 1;
    }
    return 0;
}

/* get_subresource(pkg a0, type a1), game thread. EBOOT code, so no overlay-timing race. */
static void subresource_pre(mhfu_regs_t *regs)
{
    if (try_redirect_pkg(regs)) return;
    try_overwrite_buffer(regs->a0);
}

static void install_getsub_hook(void)
{
    if (g_getsub_hooked) return;
    mhfu_hook_rc_t status = mhfu_hook_detour_now(MHFU_GET_SUBRESOURCE, GETSUB_DISP0, GETSUB_DISP1,
                                             subresource_pre, k_owner);
    g_getsub_hooked = (status == MHFU_HOOK_OK);
    mhfu_log("[inject] get_subresource detour @0x%08X rc=%d", MHFU_GET_SUBRESOURCE, (int)status);
}

/* Overwrite any registered file's raw buffer in the resource table; count overwritten. */
static int scan_descriptor_overwrite(void)
{
    uint32_t base = rd32(MHFU_RESOURCE_TABLE);
    if (!gmem_ok(base)) return 0;
    int overwritten_count = 0;
    for (uint32_t slot = 0; slot < DESCR_MAX; slot++) {
        uint32_t ent = base + slot * MHFU_RESOURCE_SLOT_SIZE;
        if (!gmem_ok(ent)) break;
        uint32_t buffer = rd32(ent + MHFU_RESOURCE_SLOT_DATA);
        if (!gmem_ok(buffer)) continue;
        overwritten_count += try_overwrite_buffer(buffer);
    }
    return overwritten_count;
}

/* Game-thread entry detour on the model-setup function, which reads the raw buffer every
 * frame. On its first call after a section load the buffer is pristine, so the overwrite
 * lands before the body transforms it. A worker-thread copy races the GE list builder and
 * crashes. */
static void model_setup_pre(mhfu_regs_t * /*regs*/)
{
    scan_descriptor_overwrite();
}

/* Overlay code: patched only while it holds the original prologue, i.e. while the overlay
 * is loaded and JIT-cold, and only once a same-size edit is ready. */
static void install_model_setup_hook(void)
{
    int any = 0;
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++)
        if (mhfu_inject_tab[table_index].used && mhfu_inject_tab[table_index].has_diff) {
            any = 1;
            break;
        }
    if (!any) return;
    static int s_last_status = 1;               /* log each change, not every section */
    mhfu_hook_rc_t status = mhfu_hook_detour_now(MHFU_MODEL_SETUP, MODEL_SETUP_DISP0,
                                             MODEL_SETUP_DISP1, model_setup_pre, k_owner);
    if ((int)status != s_last_status)
        mhfu_log("[inject] model-setup detour @0x%08X rc=%d", MHFU_MODEL_SETUP, (int)status);
    s_last_status = (int)status;
}

/* The overlay just loaded, JIT-cold: install the detour. */
static void overlay_loaded(const mhfu_ai_overlay_loaded_ctx_t * /*ctx*/)
{
    install_model_setup_hook();
}

/* A section roam can re-translate the patch away: re-arm on each section entry. */
static void section_entered(const mhfu_map_section_ctx_t * /*ctx*/)
{
    install_model_setup_hook();
}

int mhfu_inject_register(uint32_t file_id, const char *path)
{
    if (!path || !path[0]) return -1;
    inject_entry_t *entry = claim_entry(file_id);
    if (!entry) return -2;
    /* read it afresh */
    if (entry->relocate || strcmp(entry->path, path) != 0) reset_entry(entry);
    entry->relocate = 0;
    snprintf(entry->path, sizeof(entry->path), "%s", path);

    install_getsub_hook();
    /* The detour keeps the raw buffer on our edit; it cannot fix the render alone. */
    if (!g_model_armed) {
        int loaded_status = mhfu_on_ai_overlay_loaded(overlay_loaded, 0, k_owner);
        int section_status = mhfu_on_map_section_entered(section_entered, 0, k_owner);
        if (loaded_status || section_status)
            mhfu_log("[inject] model-setup events rc=%d/%d", loaded_status, section_status);
        g_model_armed = 1;
    }
    mhfu_log("[inject] register file=%u path=%s", (unsigned)file_id, entry->path);
    return 0;
}

/* Keeps only the original's 256-byte header for the match. The emulator stages the
 * grown PAC now; the real PSP defers it so volatile stays free for savedata. */
int mhfu_inject_register_relocate(uint32_t file_id, const char *grown_path,
                                  const char *orig_path)
{
    if (!grown_path || !orig_path) return -1;
    inject_entry_t *entry = claim_entry(file_id);
    if (!entry) return -2;
    reset_entry(entry);
    snprintf(entry->path, sizeof(entry->path), "%s", grown_path);

    SceUID orig_file = sceIoOpen(orig_path, PSP_O_RDONLY, 0);
    if (orig_file < 0) {
        entry->used = 0;
        mhfu_log("[inject] reloc orig open FAILED %s", orig_path);
        return -3;
    }
    int header_bytes = sceIoRead(orig_file, entry->orig_hdr, (int)sizeof(entry->orig_hdr));
    SceOff orig_bytes = sceIoLseek(orig_file, 0, PSP_SEEK_END);
    sceIoClose(orig_file);
    if (header_bytes != (int)sizeof(entry->orig_hdr) || orig_bytes < 0x40) {
        entry->used = 0; mhfu_log("[inject] reloc orig header short %s", orig_path); return -3;
    }
    entry->relocate = 1;
    entry->orig_size = (uint32_t)orig_bytes;

    install_getsub_hook();

    if (!mhfu_xram_mode) mhfu_xram_init();
    if (mhfu_xram_mode == XRAM_VOLATILE) {
        mhfu_log("[inject] RELOCATE register (lazy/volatile) file=%u grown=%s orig=%s (%uB)",
                 (unsigned)file_id, grown_path, orig_path, (unsigned)orig_bytes);
        mhfu_xram_log("[realhw] relocate REGISTERED (lazy) file=%u grown=%s orig_size=%uB,"
                      " volatile deferred to quest", (unsigned)file_id, grown_path,
                      (unsigned)orig_bytes);
        return 0;
    }
    if (!stage_relocate(entry)) {
        entry->used = 0;
        mhfu_log("[inject] reloc eager stage FAILED");
        return -3;
    }
    mhfu_log("[inject] RELOCATE register file=%u grown=%uB@0x%08X orig=%uB",
             (unsigned)file_id, (unsigned)entry->file_size, (unsigned)entry->edited,
             (unsigned)orig_bytes);
    return 0;
}

/* Worker tick: keep each same-size edit fresh in xram, re-read when the file changes.
 * The overwrite itself runs on the game thread. */
void mhfu_inject_tick(void)
{
    if (!mhfu_world_ms0_io_safe()) return;   /* sceIoGetstat is ms0 I/O */
    for (int table_index = 0; table_index < MHFU_INJECT_MAX; table_index++) {
        inject_entry_t *entry = &mhfu_inject_tab[table_index];
        if (entry->used && !entry->relocate) refresh(entry, 0);
    }
}

uint32_t mhfu_inject_now(uint32_t file_id)
{
    inject_entry_t *entry = find_entry(file_id);
    if (!entry) return 0;
    if (entry->relocate) {
        /* restaged into its block now on the emulator, at its next use on a real PSP */
        reset_entry(entry);
        if (mhfu_xram_mode == XRAM_RAW && !stage_relocate(entry)) return 0;
        return entry->hits;
    }
    if (refresh(entry, 1) != 0) return 0;
    return entry->hits;
}

uint32_t mhfu_inject_locate(uint32_t file_id)
{
    inject_entry_t *entry = find_entry(file_id);
    return entry ? entry->hits : 0;
}
