/* SPDX-License-Identifier: MIT */
/* SPDX-FileCopyrightText: 2026 sp00ktober */
/* marshal_host.cpp's VM lock and threads, for the host code built with it. */
#ifndef MARSHAL_HOST_H
#define MARSHAL_HOST_H

void vm_enter();
void vm_leave();
int  on_exec_thread();

#endif /* MARSHAL_HOST_H */
