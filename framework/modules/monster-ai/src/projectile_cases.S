/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* Entries of the game's jump tables by projectile kind (mhfu/projectile.h). A case is jumped to
 * in the middle of a function of the game, which holds the node in \node, and goes on where the
 * handler says; no case of the game counts on a register that a call does not keep. */
    .set noreorder
    .text
    .macro projectile_case name, node
    .globl mhfu_projectile_\name\()_case
    .type mhfu_projectile_\name\()_case, @function
mhfu_projectile_\name\()_case:
    jal     mhfu_projectile_\name
    move    $a0, \node
    jr      $v0
    nop
    .endm

    projectile_case init, $s0
    projectile_case spin, $s4
    projectile_case motion, $s4
    projectile_case land, $s4

    /* 0x10(s3) the step, 0x2D8(sp) the colour, s2 and s5 the owner's effect model and textures, s7
     * and fp those all share, s6 the mesh */
    .globl mhfu_projectile_draw_case
    .type mhfu_projectile_draw_case, @function
mhfu_projectile_draw_case:
    move    $a0, $s4
    addiu   $a1, $s3, 0x10
    move    $a3, $s2
    move    $8, $s5
    move    $9, $s7
    move    $10, $fp
    jal     mhfu_projectile_draw
    addiu   $a2, $sp, 0x2D8
    jr      $v0
    move    $s6, $v1

    /* s0 where it hits */
    .globl mhfu_projectile_impact_case
    .type mhfu_projectile_impact_case, @function
mhfu_projectile_impact_case:
    move    $a0, $s1
    jal     mhfu_projectile_impact
    move    $a1, $s0
    jr      $v0
    nop
