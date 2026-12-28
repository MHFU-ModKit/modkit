/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/*
 * em_vhook's four stubs, assembled word by word. Plain C with no PSP SDK (only
 * <stdint.h>, mhfu/mips.h and addresses.gen.h), so the same builders also compile
 * on the host, where a check disassembles the words and asserts:
 *   - no branch in either stub: every decision is a MOVN/MOVZ select, so the JIT
 *     sees one basic block and armed and unarmed runs execute the same words;
 *   - the slot-29 stub never touches $sp: ra and the step's arguments are spilled
 *     to config words for its calls (the brain, the C step), and it ends in
 *     one jr: the original, or a return when the C step took the frame;
 *   - the slot-32 stub's only stack use is its 16-byte frame (emv_build_act_stub);
 *   - each fits its slot (STUB_AI_INSNS / STUB_ACT_INSNS).
 *
 * The stubs index the config block by byte offset; em_vhook.cpp's em_vhook_cfg_t
 * mirrors it field for field (static_asserts).
 */
#ifndef EM_VHOOK_STUBS_H
#define EM_VHOOK_STUBS_H

#include <stdint.h>
#include "mhfu/mips.h"
#include "mhfu/move.h"        /* MHFU_MOVE_HUB_MAIN/SUB */
#include "addresses.gen.h"

/* ---- config block layout (byte offsets from the block base) --------------- */
#define CFG_WANT_MAIN   0x00   /* u8   budget override: match this main ...    */
#define CFG_WANT_SUB    0x01   /* u8   ... and this sub (0xFE = any)            */
#define CFG_ARMED       0x02   /* u8                                             */
#define CFG_ARM29       0x03   /* u8   1 = the slot-29 one-shot owns the budget */
#define CFG_PATCH_OFF   0x04   /* u32                                            */
#define CFG_PATCH_VAL   0x08   /* u32                                            */
#define CFG_SINK        0x0C   /* u32  harmless store target when unmatched     */
#define CFG_AI_TICKS    0x10   /* u32  slot-29 dispatches                        */
#define CFG_ACT_ENTER   0x14   /* u32  slot-32 dispatches                        */
#define CFG_LAST_PAIR   0x18   /* u32  (main<<8)|sub last seen at enter-action  */
#define CFG_CANARY      0x1C   /* u32                                            */
#define CFG_PREV        0x20   /* u32  pair at the previous slot-29 tick        */
#define CFG_PREV2       0x24   /* u32  ... and the one before                   */
#define CFG_RA_SPILL    0x2C   /* u32  slot-29 stub's ra across its call         */
#define CFG_A0_SPILL    0x30   /* u32  the step's a0..a3 across the call         */
#define CFG_A1_SPILL    0x34
#define CFG_A2_SPILL    0x38
#define CFG_A3_SPILL    0x3C
#define CFG_OWN_LAST    0x40   /* u32  slot or combo id + 1 of the last own enter that filed a play; 0 none */
#define CFG_BRAIN_FIRES 0x48   /* u32  rule fires, total                        */
#define CFG_OWN_ENTERS  0x4C   /* u32  slot-32 enters of main MHFU_OWN_MOVE_MAIN or _COMBO_MAIN */
/* request slot: the C brain's (mhfu_em_request) */
#define CFG_REQ_PENDING 0x50   /* u32  1 = issue on the next frame              */
#define CFG_REQ_MAIN    0x54   /* u8 */
#define CFG_REQ_SUB     0x55   /* u8 */
#define CFG_REQ_MODE    0x56   /* u8 */
#define CFG_REQ_DONE    0x58   /* u32  requests issued                          */
#define CFG_REQ_RESULT  0x5C   /* u32  (main<<8)|sub read back after the call   */
/* substitution table: MHFU_EM_SUBS entries of 8 bytes */
#define CFG_SUB_BASE    0x60
#define SUB_STRIDE      0x08
#define SUB_MASK        0x00   /* u8   bit k = main k eligible; 0 = entry off  */
#define SUB_FROM_SUB    0x01   /* u8   exact id, or 0xFE any                    */
#define SUB_TO_MAIN     0x02   /* u8 */
#define SUB_TO_SUB      0x03   /* u8 */
#define SUB_LEFT        0x04   /* u32  substitutions left; 0 = off              */
#define CFG_SUB_HITS    0x80   /* u32  incoming calls rewritten                 */
#define CFG_SUB_LANDED  0x84   /* u32  ... whose cells read our pair afterwards */
#define CFG_SUB_LAST_IN 0x88   /* u32  (mode<<16)|(main<<8)|sub last rewritten  */
#define CFG_SUB_PENDING 0x8C   /* u32  pre part -> post part: did we rewrite    */
#define CFG_SUB_TO_PEND 0x90   /* u32  (to_main<<8)|to_sub of that rewrite      */
/* enter-action ring */
#define CFG_RING_IDX    0x94   /* u32 */
#define CFG_RING        0x98   /* u32[8]  (subst<<24)|(mode<<16)|(main<<8)|sub  */
/* the C step (mhfu_em_step) */
#define CFG_STEP_FN     0xB8   /* u32  fn(entity) called each AI step while set; 0 = none */
#define CFG_SKIP        0xBC   /* u32  1 = the step took this frame: the host step is skipped */
/* the animation events (MONSTER_VTABLE.ANIM_EVENTS) */
#define CFG_MUTE_ENT    0xC0   /* u32  entity whose events are skipped; 0 = none */
#define CFG_MUTED       0xC4   /* u32  event steps skipped */
/* the reaction replacement (mhfu_em_react): one entry the C side owns */
#define CFG_REACT_ENT     0xC8   /* u32  the entity; 0 = off                       */
#define CFG_REACT_MASK    0xCC   /* u32  bit k: sub k of REACT_MAIN is replaced    */
#define CFG_REACT_MAIN    0xD0   /* u8                                              */
#define CFG_REACT_TO_MAIN 0xD1   /* u8   entered instead                           */
#define CFG_REACT_TO_SUB  0xD2   /* u8                                              */
#define CFG_REACT_PARTS   0xD3   /* u8   bits of the gate byte that count           */
#define CFG_REACT_GATE    0xD4   /* u32  entity byte that must share a bit with PARTS, & 0x7FF */
#define CFG_REACT_HITS    0xD8   /* u32  enter-actions replaced                     */
#define CFG_REACT_LAST    0xDC   /* u32  (mode<<16)|(main<<8)|sub of the last one   */
/* the rules, which only the brain (C) reads: struct EM_CFG / EM_RULE in addresses.toml */
#define CFG_RULE_BASE   MHFU_EM_CFG_RULES
#define RULE_STRIDE     MHFU_EM_RULE_SIZE
#define CFG_SIZE        MHFU_EM_CFG_SIZE

#define SUB_ANY         0xFEu
#define PATCH_OFF_MASK  0x7FCu   /* the entity is 0x800 bytes: bound + align every store */

/* slot sizes, in instructions. The check asserts the builders fit. */
#define STUB_AI_INSNS   480
#define STUB_ACT_INSNS  272
#define STUB_EVT_INSNS  16
#define STUB_QRY_INSNS  24

/* -------------------------------------------------------------------------- */
/* register aliases used below */
#define R_ZERO MIPS_REG_ZERO
#define R_A0 MIPS_REG_A0
#define R_A1 MIPS_REG_A1
#define R_A2 MIPS_REG_A2
#define R_A3 MIPS_REG_A3
#define R_T0 MIPS_REG_T0
#define R_T1 MIPS_REG_T1
#define R_T2 MIPS_REG_T2
#define R_T3 MIPS_REG_T3
#define R_T4 MIPS_REG_T4
#define R_T5 MIPS_REG_T5
#define R_T6 MIPS_REG_T6
#define R_T7 MIPS_REG_T7
#define R_T8 MIPS_REG_T8
#define R_T9 MIPS_REG_T9
#define R_SP MIPS_REG_SP
#define R_RA MIPS_REG_RA
#define R_V0 MIPS_REG_V0
#define R_V1 MIPS_REG_V1

typedef struct {
    uint32_t *words;
    int count, cap;
    int overflow;
} emv_asm_t;

static inline void emv_emit(emv_asm_t *assembler, uint32_t word)
{
    if (assembler->count < assembler->cap) assembler->words[assembler->count] = word;
    else assembler->overflow = 1;
    assembler->count++;
}
#define E(w) emv_emit(assembler, (w))

/* t7 = config (two instructions; needed again after every call, which clobbers it) */
static inline void emv_load_cfg(emv_asm_t *assembler, uint32_t config)
{
    E(mips_lui(R_T7, (uint16_t)(config >> 16)));
    E(mips_ori(R_T7, R_T7, (uint16_t)config));
}

/* t2 = 1 iff (mask >> main) & 1 and (from_sub == sub or from_sub == ANY),
 * with main in t0, sub in t1 and the entry's bytes at off_mask/off_sub off t7.
 * Clobbers t3, t4. */
static inline void emv_pair_match(emv_asm_t *assembler, int off_mask, int off_sub)
{
    E(mips_lbu(R_T2, (int16_t)off_mask, R_T7));
    E(mips_srlv(R_T2, R_T2, R_T0));
    E(mips_andi(R_T2, R_T2, 1));                       /* main eligible */
    E(mips_lbu(R_T3, (int16_t)off_sub, R_T7));
    E(mips_xor(R_T4, R_T3, R_T1));
    E(mips_sltiu(R_T4, R_T4, 1));                      /* 1 iff sub == from_sub */
    E(mips_xori(R_T3, R_T3, SUB_ANY));
    E(mips_sltiu(R_T3, R_T3, 1));                      /* 1 iff wildcard */
    E(mips_or(R_T4, R_T4, R_T3));
    E(mips_and(R_T2, R_T2, R_T4));
}

/* --- slot 29: count, the brain (the request first), the C step, one-shot budget, tail-call. ---
 *
 * A slot-32 post-hook owns ENTITY.ACTION_BUDGET for 15 of the 27 timer-gated
 * actions; the other 12 re-seed it in their handler's phase-0 block, on the first
 * slot-29 tick, one frame after any slot-32 hook can write.
 *
 * The write is a one-shot, on the action's second tick: re-asserting the budget
 * every frame would freeze it (the handler decrements, we restore, the action
 * never ends). Tick 1 is phase 0, where the handler seeds its own value after
 * this pre-hook; tick 2 only decrements, so ours lands and counts down.
 *
 *      write  iff  matched  &&  prev == cur  &&  prev2 != cur
 *
 * The request and the brain run first, so a pair they enter gets its phase-0 tick
 * in the step that follows and the one-shot lands like an engine entry's.
 *
 * Frame-free because it runs at ~30 Hz inside the engine's stacks: its jalrs
 * spill ra and the step's arguments to config words. Not reentrant, and need not
 * be: the step is dispatched once per frame from one site.
 */
static inline int emv_build_ai_stub(uint32_t *out, int cap, uint32_t config,
                                    uint32_t original, uint32_t return_stub, uint32_t brain,
                                    int *overflow)
{
    emv_asm_t asm_state = { out, 0, cap, 0 };
    emv_asm_t *assembler = &asm_state;

    emv_load_cfg(assembler, config);
    E(mips_lw(R_T0, CFG_AI_TICKS, R_T7));
    E(mips_addiu(R_T0, R_T0, 1));
    E(mips_sw(R_T0, CFG_AI_TICKS, R_T7));

    /* spill what the calls below may clobber: the step's args and our ra */
    E(mips_sw(R_A0, CFG_A0_SPILL, R_T7));
    E(mips_sw(R_A1, CFG_A1_SPILL, R_T7));
    E(mips_sw(R_A2, CFG_A2_SPILL, R_T7));
    E(mips_sw(R_A3, CFG_A3_SPILL, R_T7));
    E(mips_sw(R_RA, CFG_RA_SPILL, R_T7));

    /* ---- the BRAIN: brain(entity) in C, every frame: the request, its dwell and distance,
     * the own moves and the rules (em_vhook.cpp); the call clobbers every caller-saved
     * register. ---- */
    E(mips_lui(R_T9, (uint16_t)(brain >> 16)));
    E(mips_ori(R_T9, R_T9, (uint16_t)brain));
    E(mips_jalr(R_T9));
    E(MIPS_NOP);
    emv_load_cfg(assembler, config);
    E(mips_lw(R_A0, CFG_A0_SPILL, R_T7));

    /* ---- the C step: fn(entity) on the game thread, its v0 = skip the host step. The
     * jalr always runs, to fn or to the return stub, which leaves v0 = 0. ---- */
    E(mips_lw(R_T6, CFG_STEP_FN, R_T7));
    E(mips_lui(R_T9, (uint16_t)(return_stub >> 16)));
    E(mips_ori(R_T9, R_T9, (uint16_t)return_stub));
    E(mips_movn(R_T9, R_T6, R_T6));
    E(mips_addu(R_V0, R_ZERO, R_ZERO));
    E(mips_jalr(R_T9));
    E(MIPS_NOP);
    emv_load_cfg(assembler, config);
    E(mips_lw(R_A0, CFG_A0_SPILL, R_T7));
    E(mips_sltu(R_V0, R_ZERO, R_V0));
    E(mips_sw(R_V0, CFG_SKIP, R_T7));

    /* ---- the one-shot budget seam, on the pair as it stands now ---- */
    E(mips_lbu(R_T0, MHFU_ENTITY_MAIN_STATE, R_A0));
    E(mips_lbu(R_T1, MHFU_ENTITY_SUB_STATE,  R_A0));
    E(mips_sll(R_T8, R_T0, 8));
    E(mips_or(R_T8, R_T8, R_T1));                      /* t8 = cur */
    E(mips_lbu(R_T2, CFG_WANT_MAIN, R_T7));
    E(mips_lbu(R_T3, CFG_WANT_SUB,  R_T7));
    E(mips_xor(R_T0, R_T0, R_T2));
    E(mips_xor(R_T1, R_T1, R_T3));
    E(mips_xori(R_T3, R_T3, SUB_ANY));
    E(mips_sltiu(R_T3, R_T3, 1));
    E(mips_movn(R_T1, R_ZERO, R_T3));
    E(mips_or(R_T0, R_T0, R_T1));
    E(mips_sltiu(R_T2, R_T0, 1));                      /* 1 iff match */
    E(mips_lbu(R_T3, CFG_ARM29, R_T7));
    E(mips_sltiu(R_T3, R_T3, 1));
    E(mips_xori(R_T3, R_T3, 1));                       /* 1 iff seam on */
    E(mips_and(R_T2, R_T2, R_T3));
    /* second tick of this action: prev == cur && prev2 != cur */
    E(mips_lw(R_T4, CFG_PREV,  R_T7));
    E(mips_lw(R_T5, CFG_PREV2, R_T7));
    E(mips_xor(R_T6, R_T4, R_T8));
    E(mips_sltiu(R_T6, R_T6, 1));
    E(mips_and(R_T2, R_T2, R_T6));
    E(mips_xor(R_T6, R_T5, R_T8));
    E(mips_sltiu(R_T6, R_T6, 1));
    E(mips_xori(R_T6, R_T6, 1));
    E(mips_and(R_T2, R_T2, R_T6));
    /* shift the history every tick */
    E(mips_sw(R_T4, CFG_PREV2, R_T7));
    E(mips_sw(R_T8, CFG_PREV,  R_T7));
    /* the bounded, branchless store */
    E(mips_lw(R_T4, CFG_PATCH_OFF, R_T7));
    E(mips_lw(R_T5, CFG_PATCH_VAL, R_T7));
    E(mips_andi(R_T4, R_T4, PATCH_OFF_MASK));
    E(mips_addu(R_T4, R_A0, R_T4));
    E(mips_addiu(R_T6, R_T7, CFG_SINK));
    E(mips_movn(R_T6, R_T4, R_T2));
    E(mips_sw(R_T5, 0, R_T6));

    /* restore the step's arguments and our caller's ra, then tail-call the original, or
     * return to the caller when the C step took the frame */
    E(mips_lw(R_A1, CFG_A1_SPILL, R_T7));
    E(mips_lw(R_A2, CFG_A2_SPILL, R_T7));
    E(mips_lw(R_A3, CFG_A3_SPILL, R_T7));
    E(mips_lw(R_RA, CFG_RA_SPILL, R_T7));
    E(mips_lw(R_T2, CFG_SKIP, R_T7));
    E(mips_lui(R_T9, (uint16_t)(original >> 16)));
    E(mips_ori(R_T9, R_T9, (uint16_t)original));
    E(mips_lui(R_T6, (uint16_t)(return_stub >> 16)));
    E(mips_ori(R_T6, R_T6, (uint16_t)return_stub));
    E(mips_movn(R_T9, R_T6, R_T2));
    E(mips_addu(R_V0, R_ZERO, R_ZERO));
    E(mips_jr(R_T9));
    E(MIPS_NOP);

    if (overflow) *overflow = asm_state.overflow;
    return asm_state.count;
}

/* The reaction replacement, after the substitution table (t8 = it took the call), with t0/t1
 * the main and id as passed and t4 the ring entry: when the entity, main and a sub in the mask
 * match, the gate byte of the entity shares a bit with PARTS and the table did not take the call,
 * a1/a2 become the replacement pair. Clobbers t5, t6, t9. */
static inline void emv_react(emv_asm_t *assembler)
{
    E(mips_lw(R_T5, CFG_REACT_ENT, R_T7));
    E(mips_xor(R_T5, R_T5, R_A0));
    E(mips_sltiu(R_T5, R_T5, 1));                      /* the entity */
    E(mips_lbu(R_T6, CFG_REACT_MAIN, R_T7));
    E(mips_xor(R_T6, R_T6, R_T0));
    E(mips_sltiu(R_T6, R_T6, 1));
    E(mips_and(R_T5, R_T5, R_T6));                     /* its main */
    E(mips_lw(R_T6, CFG_REACT_MASK, R_T7));
    E(mips_srlv(R_T6, R_T6, R_T1));
    E(mips_andi(R_T6, R_T6, 1));
    E(mips_sltiu(R_T9, R_T1, 32));
    E(mips_and(R_T6, R_T6, R_T9));
    E(mips_and(R_T5, R_T5, R_T6));                     /* a sub in the mask */
    E(mips_lw(R_T6, CFG_REACT_GATE, R_T7));
    E(mips_andi(R_T6, R_T6, 0x7FF));
    E(mips_addu(R_T6, R_A0, R_T6));
    E(mips_lbu(R_T6, 0, R_T6));
    E(mips_lbu(R_T9, CFG_REACT_PARTS, R_T7));
    E(mips_and(R_T6, R_T6, R_T9));
    E(mips_sltu(R_T6, R_ZERO, R_T6));
    E(mips_and(R_T5, R_T5, R_T6));                     /* the gate byte, in PARTS */
    E(mips_xori(R_T6, R_T8, 1));
    E(mips_and(R_T5, R_T5, R_T6));                     /* the table left it */
    E(mips_lbu(R_T6, CFG_REACT_TO_MAIN, R_T7));
    E(mips_movn(R_A1, R_T6, R_T5));
    E(mips_lbu(R_T6, CFG_REACT_TO_SUB, R_T7));
    E(mips_movn(R_A2, R_T6, R_T5));
    E(mips_lw(R_T6, CFG_REACT_HITS, R_T7));
    E(mips_addu(R_T6, R_T6, R_T5));
    E(mips_sw(R_T6, CFG_REACT_HITS, R_T7));
    E(mips_lw(R_T6, CFG_REACT_LAST, R_T7));
    E(mips_movn(R_T6, R_T4, R_T5));
    E(mips_sw(R_T6, CFG_REACT_LAST, R_T7));
}

/* x * k for a constant k in shifts and adds: rd = rs * k, tmp scratch; rd differs from rs and tmp. */
static inline void emv_mul_const(emv_asm_t *assembler, int rd, int rs, int tmp, uint32_t factor)
{
    int first = 1;
    for (int bit = 0; bit < 32; bit++) {
        if (!((factor >> bit) & 1u)) continue;
        if (first) {
            E(mips_sll(rd, rs, (uint32_t)bit));
            first = 0;
        } else {
            E(mips_sll(tmp, rs, (uint32_t)bit));
            E(mips_addu(rd, rd, tmp));
        }
    }
}

/* An own-move enter, after the substitution table and the reaction replacement, with t0/t1 the
 * main and sub as passed, t7 the config block and `moves` the registry's address (0: none). The id
 * is the sub, a registry slot, under main MHFU_OWN_MOVE_MAIN and MHFU_EM_COMBO_ID + the sub under
 * MHFU_OWN_COMBO_MAIN. The game never sees either main: a1/a2 become the slot's carrier when the slot holds a move, else em75's hub (a
 * combo's first move rides it); with a move or a combo, the play is filed as mhfu_em_play files it
 * (EM_MOVES REQ_SLOT the id, REQ_FORCE 1, REQ_ENT the entity: the brain starts it at the next AI
 * step, the AI script's wake quieted as for any move on the hub, and refuses an id with no combo),
 * and every store of a miss lands in the sink. The slot is clamped before its address is formed, so
 * an id past the slots reads slot 0 and the registry is never read past.
 * Clobbers t0, t1, t5, t6, t9, v0, v1; keeps a0, a3, t3, t4, t7, t8. */
static_assert(MHFU_OWN_COMBO_MAIN == MHFU_OWN_MOVE_MAIN + 1 && MHFU_EM_COMBO_ID == 1 << 8,
              "the combo id a stub makes of a main and a sub");
static inline void emv_own_move(emv_asm_t *assembler, uint32_t moves)
{
    E(mips_addiu(R_T5, R_T0, -MHFU_OWN_MOVE_MAIN));    /* t5 = 0 a slot's enter, 1 a combo's */
    E(mips_sll(R_T0, R_T5, 8));
    E(mips_sltiu(R_T5, R_T5, 2));                      /* t5 = an own enter */
    E(mips_addu(R_T1, R_T1, R_T0));                    /* t1 = the id, of an own enter */
    E(mips_addu(R_T0, R_ZERO, R_ZERO));                /* t0 = the slot holds a move: no */
    if (moves) {
        E(mips_sltiu(R_T6, R_T1, MHFU_EM_MOVES_MOVES_COUNT));   /* the id is a slot */
        E(mips_addu(R_V1, R_ZERO, R_ZERO));
        E(mips_movn(R_V1, R_T1, R_T6));                /* v1 = the slot, 0 past the registry */
        emv_mul_const(assembler, R_T9, R_V1, R_V0, MHFU_EM_OWN_SIZE);
        E(mips_lui(R_V0, (uint16_t)(moves >> 16)));
        E(mips_ori(R_V0, R_V0, (uint16_t)moves));      /* v0 = the registry */
        E(mips_addu(R_T9, R_T9, R_V0));                /* t9 = the slot, short of MOVES */
        E(mips_lbu(R_T0, (int16_t)(MHFU_EM_MOVES_MOVES + MHFU_EM_OWN_VALID), R_T9));
        E(mips_sltu(R_T0, R_ZERO, R_T0));
        E(mips_and(R_T0, R_T0, R_T6));
        E(mips_and(R_T0, R_T0, R_T5));                 /* t0 = an own enter of a slot with a move */
        E(mips_lbu(R_T6, (int16_t)(MHFU_EM_MOVES_MOVES + MHFU_EM_OWN_MOVE + MHFU_MOVE_CARRIER_MAIN),
                   R_T9));
        E(mips_lbu(R_T9, (int16_t)(MHFU_EM_MOVES_MOVES + MHFU_EM_OWN_MOVE + MHFU_MOVE_CARRIER_SUB),
                   R_T9));
    }
    E(mips_addiu(R_V1, R_ZERO, MHFU_MOVE_HUB_MAIN));
    E(mips_movn(R_A1, R_V1, R_T5));
    E(mips_addiu(R_V1, R_ZERO, MHFU_MOVE_HUB_SUB));
    E(mips_movn(R_A2, R_V1, R_T5));
    E(mips_lw(R_V1, CFG_OWN_ENTERS, R_T7));
    E(mips_addu(R_V1, R_V1, R_T5));
    E(mips_sw(R_V1, CFG_OWN_ENTERS, R_T7));
    if (!moves) return;
    E(mips_movn(R_A1, R_T6, R_T0));
    E(mips_movn(R_A2, R_T9, R_T0));
    E(mips_sltiu(R_T6, R_T1, MHFU_EM_MOVES_MOVES_COUNT));
    E(mips_xori(R_T6, R_T6, 1));                       /* t6 = the id is past the slots ... */
    E(mips_and(R_T6, R_T6, R_T5));                     /* ... of an own enter: a combo's */
    E(mips_or(R_T0, R_T0, R_T6));                      /* t0 = a play is filed */
    E(mips_lw(R_V1, CFG_OWN_LAST, R_T7));
    E(mips_addiu(R_T6, R_T1, 1));
    E(mips_movn(R_V1, R_T6, R_T0));
    E(mips_sw(R_V1, CFG_OWN_LAST, R_T7));
    E(mips_addiu(R_T6, R_T7, CFG_SINK));               /* t6 = the sink */
    E(mips_addiu(R_T5, R_ZERO, 1));                    /* REQ_FORCE */
    const struct { int off; int reg; } requests[] = {
        { MHFU_EM_MOVES_REQ_SLOT, R_T1 }, { MHFU_EM_MOVES_REQ_FORCE, R_T5 },
        { MHFU_EM_MOVES_REQ_ENT, R_A0 },              /* last: the brain takes it by the entity */
    };
    for (int index = 0; index < 3; index++) {
        E(mips_addiu(R_V1, R_V0, (int16_t)requests[index].off));
        E(mips_movz(R_V1, R_T6, R_T0));
        E(mips_sw((uint32_t)requests[index].reg, 0, R_V1));
    }
}

/* --- slot 32: substitution pre part, the original, the budget post part. ---
 *
 * The budget store runs after the original: stored before a tail-call, the
 * species code overwrote it (1 of 85 samples read it back). After it, the action
 * clock is ours: a forced 30 ends the action in 0.55 s.
 *
 * This stub has a 16-byte stack frame, which the frame-free rule otherwise
 * forbids: it is 16 bytes of hand-written asm, not a C frame; the wrapped
 * function allocates 0x20 itself and calls deeper; and the stubs do not live in
 * the image. Slot 32 can be re-entered from a handler (the (2,9) handler calls
 * vt+0x88), so its ra goes on the stack, not in a config word.
 *
 * The budget match keys on the pair actually entered (after substitution), off
 * the frame: act_set runs inside the original, so before the call the state
 * cells still hold the previous action.
 *
 * Branchless: both candidates are computed and MOVN picks. On a miss the
 * substitution leaves a1/a2 alone and the budget store lands in cfg.sink, so
 * armed and unarmed runs execute the same instruction stream.
 */
#define ACT_FRAME   0x10
#define ACT_SP_ENT  0x00
#define ACT_SP_MAIN 0x04
#define ACT_SP_SUB  0x08
#define ACT_SP_RA   0x0C

static inline int emv_build_act_stub(uint32_t *out, int cap, uint32_t config,
                                     uint32_t original, uint32_t moves, int *overflow)
{
    emv_asm_t asm_state = { out, 0, cap, 0 };
    emv_asm_t *assembler = &asm_state;

    E(mips_addiu(R_SP, R_SP, -ACT_FRAME));
    E(mips_sw(R_RA, ACT_SP_RA,  R_SP));
    E(mips_sw(R_A0, ACT_SP_ENT, R_SP));

    emv_load_cfg(assembler, config);
    E(mips_andi(R_T0, R_A1, 0xFF));                    /* main as passed */
    E(mips_andi(R_T1, R_A2, 0xFF));                    /* id as passed   */

    /* ring[++idx & 7] = (mode<<16)|(main<<8)|sub — the original arguments */
    E(mips_lw(R_T2, CFG_RING_IDX, R_T7));
    E(mips_addiu(R_T2, R_T2, 1));
    E(mips_andi(R_T2, R_T2, 7));
    E(mips_sw(R_T2, CFG_RING_IDX, R_T7));
    E(mips_sll(R_T3, R_T2, 2));
    E(mips_addu(R_T3, R_T3, R_T7));                    /* t3 = config + index*4 */
    E(mips_andi(R_T4, R_A3, 0xFF));
    E(mips_sll(R_T4, R_T4, 16));
    E(mips_sll(R_T5, R_T0, 8));
    E(mips_or(R_T4, R_T4, R_T5));
    E(mips_or(R_T4, R_T4, R_T1));                      /* t4 = entry */

    /* the substitution table: first matching entry wins (t8 = taken) */
    E(mips_addu(R_T8, R_ZERO, R_ZERO));
    for (int entry = 0; entry < 4; entry++) {
        const int entry_base = CFG_SUB_BASE + entry * SUB_STRIDE;
        E(mips_lbu(R_T5, entry_base + SUB_MASK, R_T7));
        E(mips_srlv(R_T5, R_T5, R_T0));
        E(mips_andi(R_T5, R_T5, 1));                   /* main eligible */
        E(mips_lbu(R_T6, entry_base + SUB_FROM_SUB, R_T7));
        E(mips_xor(R_T9, R_T6, R_T1));
        E(mips_sltiu(R_T9, R_T9, 1));                  /* id == from_sub */
        E(mips_xori(R_T6, R_T6, SUB_ANY));
        E(mips_sltiu(R_T6, R_T6, 1));                  /* wildcard */
        E(mips_or(R_T9, R_T9, R_T6));
        E(mips_and(R_T5, R_T5, R_T9));
        E(mips_lw(R_T6, entry_base + SUB_LEFT, R_T7));
        E(mips_sltu(R_T6, R_ZERO, R_T6));              /* left != 0 */
        E(mips_and(R_T5, R_T5, R_T6));
        E(mips_xori(R_T6, R_T8, 1));                   /* not taken yet */
        E(mips_and(R_T5, R_T5, R_T6));                 /* t5 = this entry fires */
        E(mips_or(R_T8, R_T8, R_T5));
        E(mips_lbu(R_T6, entry_base + SUB_TO_MAIN, R_T7));
        E(mips_movn(R_A1, R_T6, R_T5));
        E(mips_lbu(R_T6, entry_base + SUB_TO_SUB, R_T7));
        E(mips_movn(R_A2, R_T6, R_T5));
        E(mips_lw(R_T6, entry_base + SUB_LEFT, R_T7));
        E(mips_subu(R_T6, R_T6, R_T5));
        E(mips_sw(R_T6, entry_base + SUB_LEFT, R_T7));
    }
    emv_react(assembler);
    emv_own_move(assembler, moves);
    /* bookkeeping on the whole table */
    E(mips_lw(R_T6, CFG_SUB_HITS, R_T7));
    E(mips_addu(R_T6, R_T6, R_T8));
    E(mips_sw(R_T6, CFG_SUB_HITS, R_T7));
    E(mips_lw(R_T6, CFG_SUB_LAST_IN, R_T7));
    E(mips_movn(R_T6, R_T4, R_T8));
    E(mips_sw(R_T6, CFG_SUB_LAST_IN, R_T7));
    E(mips_sll(R_T6, R_T8, 24));
    E(mips_or(R_T4, R_T4, R_T6));
    E(mips_sw(R_T4, CFG_RING, R_T3));                  /* ring entry, subst bit set */
    E(mips_sw(R_T8, CFG_SUB_PENDING, R_T7));
    E(mips_andi(R_T6, R_A1, 0xFF));
    E(mips_sll(R_T6, R_T6, 8));
    E(mips_andi(R_T9, R_A2, 0xFF));
    E(mips_or(R_T6, R_T6, R_T9));
    E(mips_sw(R_T6, CFG_SUB_TO_PEND, R_T7));
    /* the pair actually entered goes to the frame for the post part */
    E(mips_sw(R_A1, ACT_SP_MAIN, R_SP));
    E(mips_sw(R_A2, ACT_SP_SUB,  R_SP));

    /* the species' own enter-action, a0..a3 as (possibly) rewritten */
    E(mips_jal(original));
    E(MIPS_NOP);

    /* post part: reload, tear the frame down; $v0/$v1 untouched */
    E(mips_lw(R_T8, ACT_SP_ENT,  R_SP));               /* entity */
    E(mips_lw(R_T0, ACT_SP_MAIN, R_SP));
    E(mips_lw(R_T1, ACT_SP_SUB,  R_SP));
    E(mips_lw(R_RA, ACT_SP_RA,   R_SP));
    E(mips_addiu(R_SP, R_SP, ACT_FRAME));
    emv_load_cfg(assembler, config);
    E(mips_andi(R_T0, R_T0, 0xFF));
    E(mips_andi(R_T1, R_T1, 0xFF));
    E(mips_lw(R_T6, CFG_ACT_ENTER, R_T7));
    E(mips_addiu(R_T6, R_T6, 1));
    E(mips_sw(R_T6, CFG_ACT_ENTER, R_T7));
    E(mips_sll(R_T6, R_T0, 8));
    E(mips_or(R_T6, R_T6, R_T1));
    E(mips_sw(R_T6, CFG_LAST_PAIR, R_T7));
    E(mips_lbu(R_T2, CFG_WANT_MAIN, R_T7));
    E(mips_lbu(R_T3, CFG_WANT_SUB,  R_T7));
    E(mips_xor(R_T0, R_T0, R_T2));
    E(mips_xor(R_T1, R_T1, R_T3));
    E(mips_xori(R_T3, R_T3, SUB_ANY));
    E(mips_sltiu(R_T3, R_T3, 1));
    E(mips_movn(R_T1, R_ZERO, R_T3));
    E(mips_or(R_T0, R_T0, R_T1));
    E(mips_sltiu(R_T2, R_T0, 1));                      /* 1 iff match */
    E(mips_lw(R_T4, CFG_PATCH_OFF, R_T7));
    E(mips_lw(R_T5, CFG_PATCH_VAL, R_T7));
    E(mips_andi(R_T4, R_T4, PATCH_OFF_MASK));
    E(mips_addu(R_T4, R_T8, R_T4));
    E(mips_addiu(R_T6, R_T7, CFG_SINK));
    E(mips_movn(R_T6, R_T4, R_T2));
    E(mips_sw(R_T5, 0, R_T6));

    /* landed? the cells after the call vs the pair we substituted in */
    E(mips_lbu(R_T2, MHFU_ENTITY_MAIN_STATE, R_T8));
    E(mips_lbu(R_T3, MHFU_ENTITY_SUB_STATE,  R_T8));
    E(mips_sll(R_T2, R_T2, 8));
    E(mips_or(R_T2, R_T2, R_T3));
    E(mips_lw(R_T4, CFG_SUB_TO_PEND, R_T7));
    E(mips_xor(R_T4, R_T4, R_T2));
    E(mips_sltiu(R_T4, R_T4, 1));
    E(mips_lw(R_T5, CFG_SUB_PENDING, R_T7));
    E(mips_and(R_T4, R_T4, R_T5));
    E(mips_lw(R_T6, CFG_SUB_LANDED, R_T7));
    E(mips_addu(R_T6, R_T6, R_T4));
    E(mips_sw(R_T6, CFG_SUB_LANDED, R_T7));
    E(mips_sw(R_ZERO, CFG_SUB_PENDING, R_T7));

    E(mips_jr(R_RA));
    E(MIPS_NOP);

    if (overflow) *overflow = asm_state.overflow;
    return asm_state.count;
}

/* --- the animation events: skipped for one entity, else the original. ---------
 * One jr, to the original or to the ret stub (which returns to the engine); frame-free. */
static inline int emv_build_events_stub(uint32_t *out, int cap, uint32_t config,
                                        uint32_t original, uint32_t return_stub, int *overflow)
{
    emv_asm_t asm_state = { out, 0, cap, 0 };
    emv_asm_t *assembler = &asm_state;

    emv_load_cfg(assembler, config);
    E(mips_lw(R_T0, CFG_MUTE_ENT, R_T7));
    E(mips_xor(R_T0, R_T0, R_A0));
    E(mips_sltiu(R_T0, R_T0, 1));                      /* 1 iff this entity is muted */
    E(mips_lw(R_T1, CFG_MUTED, R_T7));
    E(mips_addu(R_T1, R_T1, R_T0));
    E(mips_sw(R_T1, CFG_MUTED, R_T7));
    E(mips_lui(R_T9, (uint16_t)(original >> 16)));
    E(mips_ori(R_T9, R_T9, (uint16_t)original));
    E(mips_lui(R_T6, (uint16_t)(return_stub >> 16)));
    E(mips_ori(R_T6, R_T6, (uint16_t)return_stub));
    E(mips_movn(R_T9, R_T6, R_T0));
    E(mips_jr(R_T9));
    E(MIPS_NOP);

    if (overflow) *overflow = asm_state.overflow;
    return asm_state.count;
}

/* --- the species' query (MONSTER_VTABLE.QUERY), what the AI script's switch_query asks:
 * query(entity, arg). For the charge block's monster the answer is its table's entry (v0 =
 * answers[arg], 0 past the table) and the ret stub returns it; any other entity, or no monster
 * yet, runs the species' own query with a0 and a1 as they came. Frame-free and branchless: the
 * table is read whatever the entity, and one jr goes to the original or to the ret stub. ---- */
static_assert(MHFU_CHARGE_ANSWERS_COUNT == 8, "the stub masks the arg with 7");
static inline int emv_build_query_stub(uint32_t *out, int cap, uint32_t charge, uint32_t original,
                                       uint32_t return_stub, int *overflow)
{
    emv_asm_t asm_state = { out, 0, cap, 0 };
    emv_asm_t *assembler = &asm_state;

    E(mips_lui(R_T7, (uint16_t)(charge >> 16)));
    E(mips_ori(R_T7, R_T7, (uint16_t)charge));
    E(mips_lw(R_T0, MHFU_CHARGE_ENTITY, R_T7));
    E(mips_xor(R_T1, R_T0, R_A0));
    E(mips_sltiu(R_T1, R_T1, 1));                      /* the entity is the block's */
    E(mips_sltu(R_T0, R_ZERO, R_T0));                  /* the block has one */
    E(mips_and(R_T1, R_T1, R_T0));                     /* t1 = answer it */
    E(mips_sltiu(R_T2, R_A1, MHFU_CHARGE_ANSWERS_COUNT));   /* the arg is in the table */
    E(mips_andi(R_T3, R_A1, MHFU_CHARGE_ANSWERS_COUNT - 1));
    E(mips_sll(R_T3, R_T3, 2));
    E(mips_addu(R_T3, R_T3, R_T7));
    E(mips_lw(R_V0, MHFU_CHARGE_ANSWERS, R_T3));
    E(mips_movz(R_V0, R_ZERO, R_T2));                  /* an arg past the table answers 0 */
    E(mips_lw(R_T4, MHFU_CHARGE_ASKED, R_T7));
    E(mips_addu(R_T4, R_T4, R_T1));
    E(mips_sw(R_T4, MHFU_CHARGE_ASKED, R_T7));
    E(mips_lui(R_T9, (uint16_t)(original >> 16)));
    E(mips_ori(R_T9, R_T9, (uint16_t)original));
    E(mips_lui(R_T6, (uint16_t)(return_stub >> 16)));
    E(mips_ori(R_T6, R_T6, (uint16_t)return_stub));
    E(mips_movn(R_T9, R_T6, R_T1));
    E(mips_jr(R_T9));
    E(MIPS_NOP);

    if (overflow) *overflow = asm_state.overflow;
    return asm_state.count;
}

/* What em_vhook's builders read (mhfu_hook_target_t.inputs, em_vhook_stubs.cpp): the block's
 * addresses, and the brain the slot-29 stub calls. */
typedef struct {
    uint32_t config, return_stub, brain, moves, charge;
} emv_inputs_t;

#define EMV_OWNER "mhfu_em"

/* the no-op callee the conditional call lands on when it does not fire */
static inline int emv_build_ret_stub(uint32_t *out)
{
    out[0] = mips_jr(R_RA);
    out[1] = MIPS_NOP;
    return 2;
}

#undef E
#endif /* EM_VHOOK_STUBS_H */
