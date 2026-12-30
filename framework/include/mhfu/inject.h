/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* A file on the memory stick stands in for one of the game's, with no disk edit. When the game
 * loads engine file file_id (the extracted number + 1) into one of its file slots, it gets the
 * bytes at path, in the heap block it took for it.
 *
 * That holds for big and small monster PACs, stage PACs and NPC models; overlays, player and
 * sound files stay the game's. A file larger than the game's is taken only for monster and stage
 * PACs in a quest that still has the room; otherwise the game's own file is loaded and the log
 * says so. An edited file shows at its next load. The file is read on the game thread, so a stage
 * PAC the engine reads ahead while the hunter plays costs a short hitch. */
#ifndef MHFU_INJECT_H
#define MHFU_INJECT_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Serve the file at path (copied) for engine file file_id. A file already registered takes a
 * changed path at the next quest. 0, or <0 on a bad argument, a full table or a refused hook. */
int mhfu_inject_register(uint32_t file_id, const char *path);

/* What the last load of a registered file gave: the two are 0 before any load. */
int mhfu_inject_served(uint32_t file_id, const char *path);   /* 1: the file at path */
int mhfu_inject_refused(uint32_t file_id);   /* 1: the game's own file */

/* listener(file_id) after each load of a registered file, on the game thread; one listener. */
void mhfu_inject_on_load(void (*listener)(uint32_t file_id));

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* MHFU_INJECT_H */
