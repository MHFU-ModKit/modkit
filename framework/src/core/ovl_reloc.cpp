/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* SPDX-FileCopyrightText: 2022 Decompollaborate */
/*
 * MWo3 overlay relocator, mhfu.reloc in C (tests/test_reloc.py holds the two to the same bytes).
 * An overlay has no relocation table, so its references are found as mhfu.mips finds them:
 * lui/lo pairs by spimdisasm's per-function RegistersTracker walk, ported from rabbitizer.
 */
#include "mhfu/ovl_reloc.h"
#include <stddef.h>
#include <string.h>

#define TEXT    ((uint32_t)sizeof(mhfu_ovl_header_t))   /* text follows the header */
#define NONE    0xFFFFFFFFu
static_assert(sizeof(mhfu_ovl_header_t) == 0x40, "MWo3 header");

static inline uint32_t rd32(const uint8_t *bytes) {
    return (uint32_t)bytes[0] | ((uint32_t)bytes[1] << 8) | ((uint32_t)bytes[2] << 16) | ((uint32_t)bytes[3] << 24);
}
static inline void wr32(uint8_t *bytes, uint32_t value) {
    bytes[0] = value & 0xFF; bytes[1] = (value >> 8) & 0xFF; bytes[2] = (value >> 16) & 0xFF; bytes[3] = (value >> 24) & 0xFF;
}
#define RS(w) (((w) >> 21) & 0x1F)
#define RT(w) (((w) >> 16) & 0x1F)
#define RD(w) (((w) >> 11) & 0x1F)

/* --- what the walk reads of an instruction, as rabbitizer's Allegrex table has it for a valid
 * encoding (reserved fields go unchecked: overlay code has none) --- */
enum {
    I_BRANCH = 1 << 0,   /* isBranch: b, bal and the bc/bv branches included, j not */
    I_LIKELY = 1 << 1,
    I_UNCOND = 1 << 2,   /* b and j */
    I_JUMP   = 1 << 3,   /* j jal jr jalr */
    I_JADDR  = 1 << 4,   /* j jal */
    I_LINK   = 1 << 5,
    I_RETURN = 1 << 6,   /* jr ra */
    I_HI     = 1 << 7,   /* lui */
    I_LO     = 1 << 8,   /* takes a %lo */
    I_CONST  = 1 << 9,   /* ori: the %lo of a constant, not an address */
    I_WRT    = 1 << 10,  /* writes GPR rt */
    I_WRD    = 1 << 11,  /* writes GPR rd */
    I_MOVE   = 1 << 12,  /* addu, or: may copy a register's state */
    I_DEREF  = 1 << 13,  /* load or store */
    I_RRS    = 1 << 14,  /* a branch comparing rs */
    I_RRT    = 1 << 15,  /* a branch comparing rt */
    I_TOFPU  = 1 << 16,  /* mtc1 dmtc1 ctc1: rabbitizer drops the GPR's state */
};

static uint32_t special(uint32_t insn)
{
    switch (insn & 0x3F) {
        case 0x08: return I_JUMP | (RS(insn) == 31 ? I_RETURN : 0);
        case 0x09: return I_JUMP | I_LINK | I_WRD;
        case 0x21: case 0x25: return I_WRD | I_MOVE;
        case 0x00: case 0x02: case 0x03: case 0x04: case 0x06: case 0x07: case 0x0A: case 0x0B:
        case 0x10: case 0x12: case 0x14: case 0x16: case 0x17: case 0x20: case 0x22: case 0x23:
        case 0x24: case 0x26: case 0x27: case 0x2A: case 0x2B: case 0x2C: case 0x2D: case 0x38:
        case 0x3A: case 0x3B: case 0x3C: case 0x3E: case 0x3F:
            return I_WRD;
    }
    return 0;
}

static uint32_t regimm(uint32_t insn)
{
    uint32_t rt = RT(insn), flags = I_BRANCH | I_RRS;
    if (rt & 0x0C) return 0;                           /* traps */
    if (rt & 0x10) {
        if (rt == 0x11 && RS(insn) == 0) return I_BRANCH | I_LINK;   /* bal */
        flags |= I_LINK;
    }
    return flags | (rt & 2 ? I_LIKELY : 0);
}

/* COP0/1/2: moves to and from GPRs and the condition branches. */
static uint32_t cop(uint32_t insn, uint32_t opcode)
{
    uint32_t rs = RS(insn);
    if (rs == 8 && (opcode == 0x12 || RT(insn) < 4))
        return I_BRANCH | (RT(insn) & 2 ? I_LIKELY : 0);
    if (rs == 0 || rs == 2 || (rs == 1 && opcode != 0x12)) return I_WRT;   /* mfc cfc dmfc */
    if (opcode == 0x12) return rs == 3 ? I_WRT : 0;        /* mfv mfvc */
    return (opcode == 0x11 && rs >= 4 && rs <= 6) ? I_TOFPU : 0;
}

static uint32_t cls(uint32_t insn)
{
    uint32_t opcode = insn >> 26;
    switch (opcode) {
        case 0x00: return insn ? special(insn) : 0;                              /* nop */
        case 0x01: return regimm(insn);
        case 0x02: return I_UNCOND | I_JUMP | I_JADDR;
        case 0x03: return I_JUMP | I_JADDR | I_LINK;
        case 0x04:
            if (RT(insn) == 0) return RS(insn) == 0 ? I_BRANCH | I_UNCOND : I_BRANCH | I_RRS;
            return I_BRANCH | I_RRS | I_RRT;
        case 0x05: return I_BRANCH | I_RRS | (RT(insn) ? I_RRT : 0);
        case 0x06: case 0x07: return I_BRANCH | I_RRS;
        case 0x14: case 0x15: return I_BRANCH | I_LIKELY | I_RRS | I_RRT;
        case 0x16: case 0x17: return I_BRANCH | I_LIKELY | I_RRS;
        case 0x08: case 0x09: return I_LO | I_WRT;
        case 0x0A: case 0x0B: case 0x0C: case 0x0E: return I_WRT;
        case 0x0D: return I_LO | I_CONST | I_WRT;
        case 0x0F: return RS(insn) ? 0 : I_HI | I_WRT;
        case 0x10: case 0x11: case 0x12: return cop(insn, opcode);
        case 0x1C: return (insn & 0x3F) == 0x24 ? I_WRT : 0;                 /* mfie */
        case 0x1F: {
            uint32_t function_field = insn & 0x3F;
            if (function_field == 0x00 || function_field == 0x04) return I_WRT;                      /* ext ins */
            return function_field == 0x20 ? I_WRD : 0;                                  /* seb seh wsbh ... */
        }
        case 0x1A: case 0x20: case 0x21: case 0x22: case 0x23: case 0x24: case 0x25: case 0x26:
        case 0x27: case 0x30:
            return I_LO | I_WRT | I_DEREF;                                 /* GPR loads */
        case 0x28: case 0x29: case 0x2A: case 0x2B: case 0x2C: case 0x2D: case 0x2E: case 0x31:
        case 0x38: case 0x39:
            return I_LO | I_DEREF;                                    /* stores, lwc1 swc1 sc */
    }
    return 0;
}

static inline int ends_flow(uint32_t flags)
{
    return (flags & I_UNCOND) || ((flags & I_JUMP) && !(flags & I_LINK));
}

/* getBranchVramGeneric: a branch's or a j/jal's target. */
static inline uint32_t target(uint32_t insn, uint32_t address, uint32_t flags)
{
    if (flags & I_JADDR) return (address & 0xF0000000u) | ((insn & 0x03FFFFFFu) << 2);
    return address + 4 + ((uint32_t)(int32_t)(int16_t)(insn & 0xFFFF) << 2);
}

/* --- RegistersTracker, the part that decides which lo pairs with which lui --- */
enum { R_LUI = 1, R_BL = 2, R_LO = 4, R_DEREF = 8, R_BR = 16 };

typedef struct {
    uint32_t value;
    uint32_t lui_at, lo_at, deref_at;   /* where each was set */
    uint32_t flags;                     /* R_*; R_BL: the lui sat in a likely branch's slot,
                                         * R_BR: a branch compared it, so it pairs no lo */
} reg_t;
typedef struct { reg_t regs[32]; } regs_t;

static inline void clear_hi(reg_t *reg) { reg->flags &= ~(R_LUI | R_BL); reg->lui_at = 0; }
static inline void clear_lo(reg_t *reg)
{
    reg->flags &= ~(R_LO | R_DEREF | R_BR); reg->lo_at = reg->deref_at = 0;
}
static inline void set_lo(reg_t *reg, uint32_t value, uint32_t address)
{
    reg->value = value; reg->flags = (reg->flags & ~(R_DEREF | R_BR)) | R_LO; reg->lo_at = address; reg->deref_at = 0;
}
/* a move copies all but the branch mark */
static inline void copy(reg_t *dest, const reg_t *source) { *dest = *source; dest->flags &= ~R_BR; }
static inline int any(const reg_t *reg) { return (reg->flags & (R_LUI | R_LO)) != 0; }

/* per instruction */
enum { M_BT = 1, M_START = 2, M_KNOWN = 4, M_TAKEN = 8 /* x2: likely */, M_IN = 32, M_OUT = 64 };

typedef struct {
    regs_t   tracker;
    uint32_t address;
    uint8_t  likely, resumed;
} frame_t;

typedef struct {
    const uint8_t *text;
    uint32_t va0, end;          /* text [va0, end) */
    uint32_t foot_lo, foot_hi;
    uint8_t *mark;
    frame_t *stack;
    uint32_t depth, cap;
    int      full;              /* the frames ran out */
    uint32_t fn_lo, fn_hi;
} ctx_t;

static inline uint32_t word(const ctx_t *ctx, uint32_t address) { return rd32(ctx->text + (address - ctx->va0)); }
static inline uint8_t *mark_at(const ctx_t *ctx, uint32_t address) { return &ctx->mark[(address - ctx->va0) >> 2]; }
static inline int in_text(const ctx_t *ctx, uint32_t address) { return address >= ctx->va0 && address < ctx->end; }

static void unset_after_call(regs_t *tracker, uint32_t prev_flags)
{
    if (!(prev_flags & I_LINK)) return;
    for (int index = 1; index < 32; index++)
        if (index <= 15 || index == 24 || index == 25 || index == 31) memset(&tracker->regs[index], 0, sizeof(reg_t));
}

/* moveRegisters: 1 when rd took a source's state */
static int move(regs_t *tracker, uint32_t insn)
{
    uint32_t rd = RD(insn), rs = RS(insn), rt = RT(insn), src;
    reg_t *regs = tracker->regs;
    if (!rs && !rt) return 0;
    if (rs && rt) {
        int rs_live = any(&regs[rs]), rt_live = any(&regs[rt]);
        if (rs_live && !rt_live)       src = rs;
        else if (rt_live && !rs_live)  src = rt;
        else if (rd == rs) src = (regs[rs].flags & R_LUI) ? rs : rt;
        else if (rd == rt) src = (regs[rt].flags & R_LUI) ? rt : rs;
        else return 0;
        copy(&regs[rd], &regs[src]);
        return 1;
    }
    src = rs ? rs : rt;
    if (any(&regs[src])) { copy(&regs[rd], &regs[src]); return 1; }
    memset(&regs[rd], 0, sizeof(reg_t));
    return 0;
}

static void overwrite(regs_t *tracker, uint32_t address, uint32_t insn, uint32_t flags)
{
    if ((flags & I_MOVE) && move(tracker, insn)) return;
    int reg_index = -1;
    if (flags & I_TOFPU) reg_index = (int)RT(insn);
    if ((flags & I_WRT) && !(flags & I_HI)) reg_index = (int)RT(insn);
    if (flags & I_WRD) reg_index = (int)RD(insn);
    if (reg_index < 0) return;
    reg_t *target_reg = &tracker->regs[reg_index];
    if (target_reg->flags & R_LUI) clear_hi(target_reg);
    if (target_reg->lo_at != address && target_reg->deref_at != address) clear_lo(target_reg);
}

static inline void pair(ctx_t *ctx, uint32_t lui_address, uint32_t value)
{
    *mark_at(ctx, lui_address) |= (value >= ctx->foot_lo && value < ctx->foot_hi) ? M_IN : M_OUT;
}

/* _Walk.process; prev_flags NONE when the walk passes no previous instruction */
static void process(ctx_t *ctx, regs_t *tracker, uint32_t address, uint32_t insn, uint32_t flags, uint32_t prev_flags)
{
    reg_t *regs = tracker->regs;
    if (flags & (I_BRANCH | I_UNCOND)) {
        if (flags & I_RRS) regs[RS(insn)].flags |= R_BR;
        if (flags & I_RRT) regs[RT(insn)].flags |= R_BR;
    } else if (flags & I_HI) {
        reg_t *dest = &regs[RT(insn)];
        memset(dest, 0, sizeof(*dest));
        dest->flags = R_LUI; dest->lui_at = address; dest->value = (insn & 0xFFFF) << 16;
        if (prev_flags != NONE && (prev_flags & (I_LIKELY | I_UNCOND))) dest->flags |= R_BL;
    } else if ((flags & I_LO) && (flags & I_CONST)) {
        const reg_t *source = &regs[RS(insn)];
        if (source->flags & R_LUI) {
            uint32_t value = (word(ctx, source->lui_at) << 16) | (insn & 0xFFFF);
            pair(ctx, source->lui_at, value);
            set_lo(&regs[RT(insn)], value, address);
        }
    } else if ((flags & I_LO) && !(regs[RS(insn)].flags & R_BR)) {
        const reg_t *source = &regs[RS(insn)];
        if ((source->flags & (R_LUI | R_BL)) == R_LUI) {
            uint32_t value = source->value + (uint32_t)(int32_t)(int16_t)(insn & 0xFFFF);
            pair(ctx, source->lui_at, value);
            if (flags & I_WRT) {
                reg_t *dest = &regs[RT(insn)];
                set_lo(dest, value, address);
                if (flags & I_DEREF) { dest->flags |= R_DEREF; dest->deref_at = address; }
            }
        } else if (RS(insn) != 28 && (flags & I_WRT) && (flags & I_DEREF) &&     /* not gp-relative */
                   (source->flags & R_LO) && !(source->flags & R_DEREF)) {
            reg_t *dest = &regs[RT(insn)];
            copy(dest, source);
            dest->flags |= R_DEREF; dest->deref_at = address;
        }
    }
    overwrite(tracker, address, insn, flags);
}

/* outer is a frame index, or -1 for the walk's own. */
static void enter(ctx_t *ctx, regs_t *own, int outer, uint32_t address, uint32_t insn, uint32_t flags,
                  uint32_t prev_address, uint32_t prev_insn, uint32_t prev_flags, int likely)
{
    if (!(prev_flags & (I_BRANCH | I_UNCOND))) return;
    uint32_t destination = target(prev_insn, prev_address, prev_flags);
    if (destination < ctx->fn_lo) return;
    if (ctx->depth == ctx->cap) { ctx->full = 1; return; }
    frame_t *frame = &ctx->stack[ctx->depth];
    frame->tracker = outer < 0 ? *own : ctx->stack[outer].tracker;
    process(ctx, &frame->tracker, address, insn, flags, NONE);
    uint8_t bit = (uint8_t)(M_TAKEN << (likely ? 1 : 0));
    if (*mark_at(ctx, address) & bit) return;
    *mark_at(ctx, address) |= bit;
    frame->address = destination; frame->likely = (uint8_t)likely; frame->resumed = 0;
    ctx->depth++;
}

/* look_ahead: depth first into every branch target, registers as they were at the branch */
static void look_ahead(ctx_t *ctx, regs_t *own, uint32_t address, uint32_t insn, uint32_t flags,
                       uint32_t prev_insn, uint32_t prev_flags)
{
    enter(ctx, own, -1, address, insn, flags, address - 4, prev_insn, prev_flags, (prev_flags & I_LIKELY) != 0);
    while (ctx->depth && !ctx->full) {
        frame_t *frame = &ctx->stack[ctx->depth - 1];
        if (frame->resumed) {
            uint32_t came = cls(word(ctx, frame->address - 4));
            if (ends_flow(came)) { ctx->depth--; continue; }
            unset_after_call(&frame->tracker, came);
            frame->address += 4;
            frame->resumed = 0;
        }
        if (frame->address >= ctx->fn_hi) { ctx->depth--; continue; }
        uint32_t frame_address = frame->address, target_insn = word(ctx, frame_address), target_flags = cls(target_insn);
        if (frame_address < ctx->va0 + 4) { process(ctx, &frame->tracker, frame_address, target_insn, target_flags, NONE); frame->address += 4; continue; }
        uint32_t before_insn = word(ctx, frame_address - 4), before_flags = cls(before_insn);
        process(ctx, &frame->tracker, frame_address, target_insn, target_flags, before_flags);
        frame->resumed = 1;
        enter(ctx, own, (int)ctx->depth - 1, frame_address, target_insn, target_flags, frame_address - 4, before_insn, before_flags, frame->likely || (before_flags & I_LIKELY));
    }
}

/* _Walk.run over [fn_lo, fn_hi) */
static void walk(ctx_t *ctx)
{
    regs_t tracker;
    memset(&tracker, 0, sizeof(tracker));
    uint32_t prev_insn = 0, prev_flags = NONE;
    for (uint32_t address = ctx->fn_lo; address < ctx->fn_hi && !ctx->full; address += 4) {
        uint32_t insn = word(ctx, address), flags = cls(insn);
        if (prev_flags == NONE || !(prev_flags & (I_LIKELY | I_UNCOND))) process(ctx, &tracker, address, insn, flags, prev_flags);
        if (prev_flags != NONE) {
            look_ahead(ctx, &tracker, address, insn, flags, prev_insn, prev_flags);
            if ((prev_flags & I_JADDR) && !(prev_flags & I_LINK)) {
                uint32_t destination = target(prev_insn, address - 4, prev_flags);
                if (destination < ctx->fn_lo || destination >= ctx->fn_hi) memset(&tracker, 0, sizeof(tracker));
            }
            unset_after_call(&tracker, prev_flags);
            if (ends_flow(prev_flags) || (prev_flags & I_RETURN)) memset(&tracker, 0, sizeof(tracker));
        }
        prev_insn = insn; prev_flags = flags;
    }
}

/* Code._run_start: where the straight run holding address starts, or NONE if a branch enters it */
static uint32_t run_start(const ctx_t *ctx, uint32_t address)
{
    uint32_t cursor = address;
    while (cursor >= ctx->va0 + 4 && !(cursor >= ctx->va0 + 8 && ends_flow(cls(word(ctx, cursor - 8))))) {
        if (*mark_at(ctx, cursor) & M_BT) return NONE;
        cursor -= 4;
    }
    while (cursor < address && word(ctx, cursor) == 0) cursor += 4;
    return (*mark_at(ctx, cursor) & M_BT) ? NONE : cursor;
}

/* Code.entries: jal targets, prologue runs, and tail-call targets */
static void entries(ctx_t *ctx)
{
    uint32_t address;
    for (address = ctx->va0; address < ctx->end; address += 4) {
        uint32_t insn = word(ctx, address), flags = cls(insn);
        if (flags & I_BRANCH) {
            uint32_t destination = target(insn, address, flags);
            if (in_text(ctx, destination)) *mark_at(ctx, destination) |= M_BT;
        }
    }
    *mark_at(ctx, ctx->va0) |= M_START;
    for (address = ctx->va0; address < ctx->end; address += 4) {
        uint32_t insn = word(ctx, address), destination = target(insn, address, I_JADDR);
        if ((insn >> 26) == 3 && in_text(ctx, destination)) *mark_at(ctx, destination) |= M_START;
    }
    for (address = ctx->va0; address < ctx->end; address += 4) {
        uint32_t insn = word(ctx, address);                    /* addiu sp, sp, -N */
        if ((insn & 0xFFFF8000u) == 0x27BD8000u) {
            uint32_t start = run_start(ctx, address);
            if (start != NONE) *mark_at(ctx, start) |= M_START;
        }
    }
    for (address = ctx->va0; address < ctx->end; address += 4)
        if (*mark_at(ctx, address) & M_START) *mark_at(ctx, address) |= M_KNOWN;
    for (address = ctx->va0; address < ctx->end; address += 4) {
        uint32_t insn = word(ctx, address), destination = target(insn, address, I_JADDR);
        if ((insn >> 26) != 2 || !in_text(ctx, destination) || (*mark_at(ctx, destination) & M_START) || run_start(ctx, destination) != destination)
            continue;
        uint32_t low = address, high = address + 4;              /* the known entries around the j */
        while (!(*mark_at(ctx, low) & M_KNOWN)) low -= 4;
        while (high < ctx->end && !(*mark_at(ctx, high) & M_KNOWN)) high += 4;
        int take = destination < low || destination >= high;
        if (!take) {
            uint32_t cursor = address + 8 > ctx->va0 ? address + 8 : ctx->va0, stop = destination < ctx->end ? destination : ctx->end;
            while (cursor < stop && word(ctx, cursor) == 0) cursor += 4;
            take = cursor >= stop;
        }
        if (take) *mark_at(ctx, destination) |= M_START;
    }
}

static uint32_t mark_bytes(uint32_t text_size) { return text_size / 4 + 1; }

extern "C" uint32_t mhfu_ovl_scratch_size(uint32_t text_size)
{
    return 64 * (uint32_t)sizeof(frame_t) + mark_bytes(text_size);
}

extern "C" mhfu_ovl_reloc_stats_t
mhfu_ovl_relocate(void *image, uint32_t image_size, int32_t delta, void *scratch, uint32_t scratch_size)
{
    mhfu_ovl_reloc_stats_t stats;
    memset(&stats, 0, sizeof(stats));
    uint8_t *bytes = (uint8_t *)image;
    if (image_size < TEXT || memcmp(bytes, "MWo3", 4) != 0 || (delta & 0xFFFF)) return stats;

    mhfu_ovl_header_t image_header;
    memcpy(&image_header, bytes, sizeof(image_header));
    uint32_t load = image_header.load_address, text = image_header.text_size, data = image_header.data_size;
    uint64_t stop = (uint64_t)load + TEXT + text + data + image_header.bss_size;
    if (((text | data) & 3) || (uint64_t)TEXT + text + data > image_size || stop > 0xFFFFFFFFu)
        return stats;

    ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.text = bytes + TEXT; ctx.va0 = load + TEXT; ctx.end = ctx.va0 + text;
    ctx.foot_lo = load; ctx.foot_hi = (uint32_t)stop;
    if (!scratch || scratch_size < mark_bytes(text)) return stats;
    ctx.stack = (frame_t *)scratch;
    ctx.cap = (scratch_size - mark_bytes(text)) / (uint32_t)sizeof(frame_t);
    ctx.mark = (uint8_t *)(ctx.stack + ctx.cap);
    memset(ctx.mark, 0, mark_bytes(text));

    entries(&ctx);
    for (ctx.fn_lo = ctx.va0; ctx.fn_lo < ctx.end && !ctx.full; ctx.fn_lo = ctx.fn_hi) {
        ctx.fn_hi = ctx.fn_lo + 4;
        while (ctx.fn_hi < ctx.end && !(*mark_at(&ctx, ctx.fn_hi) & M_START)) ctx.fn_hi += 4;
        walk(&ctx);
    }

    /* a lui that forms addresses in and out of the footprint cannot move; a jump must reach */
    int ok = !ctx.full;
    uint32_t address;
    for (address = ctx.va0; ok && address < ctx.end; address += 4) {
        uint32_t insn = word(&ctx, address), flags = cls(insn), destination = target(insn, address, flags);
        if ((*mark_at(&ctx, address) & (M_IN | M_OUT)) == (M_IN | M_OUT)) ok = 0;
        if ((flags & I_JADDR) && destination >= ctx.foot_lo && destination < ctx.foot_hi &&
            ((destination + (uint32_t)delta) & 0xF0000000u) != (address & 0xF0000000u)) ok = 0;
    }
    if (!ok) return stats;

    for (address = ctx.va0; address < ctx.end; address += 4) {
        uint8_t *insn_bytes = bytes + (address - load);
        uint32_t insn = rd32(insn_bytes), flags = cls(insn), destination = target(insn, address, flags);
        if ((flags & I_JADDR) && destination >= ctx.foot_lo && destination < ctx.foot_hi) {
            wr32(insn_bytes, (insn & 0xFC000000u) | (((destination + (uint32_t)delta) >> 2) & 0x03FFFFFFu));
            stats.n_jump++;
        } else if (*mark_at(&ctx, address) & M_IN) {
            wr32(insn_bytes, (insn & 0xFFFF0000u) | ((insn + ((uint32_t)delta >> 16)) & 0xFFFF));
            stats.n_hi++;
        }
    }
    for (uint32_t offset = TEXT + text; offset < TEXT + text + data; offset += 4) {
        uint32_t value = rd32(bytes + offset);
        if (value >= ctx.foot_lo && value < ctx.foot_hi) { wr32(bytes + offset, value + (uint32_t)delta); stats.n_data++; }
    }
    static const uint8_t header[] = {
        offsetof(mhfu_ovl_header_t, load_address),
        offsetof(mhfu_ovl_header_t, static_init_start),
        offsetof(mhfu_ovl_header_t, static_init_end),
    };
    for (unsigned index = 0; index < sizeof(header); index++) {       /* an end may sit at the very end */
        uint32_t value = rd32(bytes + header[index]);
        if (value >= ctx.foot_lo && value <= ctx.foot_hi) wr32(bytes + header[index], value + (uint32_t)delta);
    }
    stats.new_base = load + (uint32_t)delta;
    stats.ok = 1;
    return stats;
}
