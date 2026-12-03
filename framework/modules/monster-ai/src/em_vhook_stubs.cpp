/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* The builders of em_vhook's rows (hooks.toml em_vhook.<slot>), which hooks.cpp calls: each
 * assembles its stub at target->at around original, from the addresses in target->inputs
 * (emv_inputs_t), and returns where it is. */
#include "mhfu/hooks.h"
#include "mhfu/log.h"
#include "em_vhook_stubs.h"
#ifndef MHFU_HOST
#include "hooks.gen.h"   /* the prototypes the table calls */
#endif

static const emv_inputs_t *inputs_of(const mhfu_hook_target_t *target)
{
    return (const emv_inputs_t *)target->inputs;
}

/* The stub at target->at once insn_count words are written, NOP-padded to the cap. One that
 * outgrew the cap becomes `j original; nop` when trampoline is set, else is refused (0). */
static uint32_t placed(const mhfu_hook_target_t *target, const char *slot, int insn_count,
                       int overflow, uint32_t original, int trampoline)
{
    uint32_t *out = target->at;
    if (overflow) {
        mhfu_log("[%s] %s stub is %d insns > %d%s", EMV_OWNER, slot, insn_count, target->cap,
                 trampoline ? " - installing a plain trampoline instead" : " - refused");
        if (!trampoline || target->cap < 2) return 0;
        out[0] = mips_j(original);
        out[1] = MIPS_NOP;
        return (uint32_t)(uintptr_t)out;
    }
    for (int index = insn_count; index < target->cap; index++) out[index] = MIPS_NOP;
    mhfu_log("[%s] %s stub: %d insns", EMV_OWNER, slot, insn_count);
    return (uint32_t)(uintptr_t)out;
}

extern "C" uint32_t mhfu_em_build_ai(uint32_t original, const mhfu_hook_target_t *target)
{
    const emv_inputs_t *inputs = inputs_of(target);
    int overflow = 0;
    int insn_count = emv_build_ai_stub(target->at, target->cap, inputs->config, original,
                                       inputs->return_stub, inputs->brain, &overflow);
    return placed(target, "ai", insn_count, overflow, original, 1);
}

extern "C" uint32_t mhfu_em_build_act(uint32_t original, const mhfu_hook_target_t *target)
{
    const emv_inputs_t *inputs = inputs_of(target);
    int overflow = 0;
    int insn_count = emv_build_act_stub(target->at, target->cap, inputs->config, original,
                                        inputs->moves, &overflow);
    return placed(target, "act", insn_count, overflow, original, 1);
}

extern "C" uint32_t mhfu_em_build_events(uint32_t original, const mhfu_hook_target_t *target)
{
    const emv_inputs_t *inputs = inputs_of(target);
    int overflow = 0;
    int insn_count = emv_build_events_stub(target->at, target->cap, inputs->config, original,
                                           inputs->return_stub, &overflow);
    return placed(target, "events", insn_count, overflow, original, 1);
}

/* no trampoline: the query is not needed for the rest, so mhfu_em_charge refuses instead */
extern "C" uint32_t mhfu_em_build_query(uint32_t original, const mhfu_hook_target_t *target)
{
    const emv_inputs_t *inputs = inputs_of(target);
    int overflow = 0;
    int insn_count = emv_build_query_stub(target->at, target->cap, inputs->charge, original,
                                          inputs->return_stub, &overflow);
    return placed(target, "query", insn_count, overflow, original, 0);
}
