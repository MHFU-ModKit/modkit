// SPDX-License-Identifier: GPL-2.0-or-later
// SPDX-FileCopyrightText: 2026 sp00ktober
// SPDX-FileCopyrightText: PPSSPP Project
//
// Calls a game's own functions on a memory snapshot with nothing of the game running: PPSSPP's
// interpreter, no kernel, no threads, no GPU. Every system call answers 0.
//
//   snapshot_runner SNAPSHOT COMMANDS OUTPUT
//
// SNAPSHOT is a folder: ram.bin, scratchpad.bin, vram.bin, and registers.bin with 32 GPRs, 32 FPRs
// and 128 VFPU registers (u32 each), which every call starts from. COMMANDS holds one a line, its
// numbers in hex; what the reads return is appended to OUTPUT:
//
//   call FUNCTION [A0 A1 A2 A3]             run until it returns
//   trace FUNCTION [A0 A1 A2 A3]            the same, noting the RAM it reads and writes
//   write ADDRESS BYTES
//   read ADDRESS SIZE
//   gather POINTER OFFSET STRIDE COUNT SIZE SIZE bytes at *POINTER + OFFSET, COUNT times STRIDE
//                                           apart; zeros where the pointer is no RAM
//   chain HEAD NEXT COUNT SIZE              SIZE bytes of each of the first COUNT items of the
//                                           list *HEAD starts, linked at NEXT; zeros past its end
//   keep, restore                           set the RAM aside, bring it back
//
// After a trace, OUTPUT.reads and OUTPUT.writes hold a byte per byte of RAM: read before any
// traced call wrote it, and written.

#include <chrono>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <iterator>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "ppsspp_config.h"

#include "Common/Log/LogManager.h"
#include "Common/System/NativeApp.h"
#include "Common/System/Request.h"
#include "Common/System/System.h"
#include "Common/TimeUtil.h"
#include "Core/Config.h"
#include "Core/Core.h"
#include "Core/CoreTiming.h"
#include "Core/Debugger/SymbolMap.h"
#include "Core/HLE/HLE.h"
#include "Core/MIPS/MIPSCodeUtils.h"
#include "Core/MIPS/MIPSTables.h"
#include "Core/MIPS/MIPSVFPUUtils.h"
#include "Core/MemMap.h"
#include "Core/System.h"

// What Core asks its host program for, answered as unittest/ does: there is none.
void NativeFrame(GraphicsContext *) {}
void NativeResized() {}
bool NativeSaveSecret(std::string_view, std::string_view) { return false; }
std::string NativeLoadSecret(std::string_view) { return ""; }
std::string System_GetProperty(SystemProperty) { return ""; }
std::vector<std::string> System_GetPropertyStringVec(SystemProperty) { return {}; }
int64_t System_GetPropertyInt(SystemProperty) { return -1; }
float System_GetPropertyFloat(SystemProperty) { return -1.0f; }
bool System_GetPropertyBool(SystemProperty) { return false; }
void System_Notify(SystemNotification) {}
void System_PostUIMessage(UIMessage, std::string_view) {}
void System_RunOnMainThread(std::function<void()>) {}
bool System_MakeRequest(SystemRequestType, int, const std::string &, const std::string &, int64_t, int64_t) { return false; }
void System_AskForPermission(SystemPermission) {}
PermissionStatus System_GetPermissionStatus(SystemPermission) { return PERMISSION_STATUS_GRANTED; }
void System_AudioGetDebugStats(char *text, size_t size) { if (text && size) text[0] = '\0'; }
void System_AudioClear() {}
void System_AudioPushSamples(const s32 *, int, float) {}

namespace {

constexpr u32 RAM = 0x08000000;           // noaddr: where the PSP maps it
constexpr u32 VRAM = 0x04000000;
constexpr u32 SCRATCHPAD = 0x00010000;
constexpr u32 RETURN = RAM + 0x1000;      // kernel RAM no game code runs in: where a call returns to
constexpr int SLICES = 1000;              // of SLICE_TICKS each: a call that needs more hangs
constexpr int SLICE_TICKS = 1000000;
constexpr int GPRS = 32, FPRS = 32, VFPU_REGISTERS = 128;

bool returned;
std::map<u32, int> system_calls;          // caller -> how often
std::vector<u8> ram_reads, ram_writes;    // a byte per byte of RAM, filled by a trace

void on_return() {
	returned = true;
	coreState = CORE_POWERDOWN;
}

void on_system_call() {
	system_calls[currentMIPS->r[MIPS_REG_RA]]++;
	currentMIPS->r[MIPS_REG_V0] = 0;
}

std::vector<char> read_file(const std::string &path) {
	std::ifstream file(path, std::ios::binary);
	if (!file)
		throw std::runtime_error("cannot read " + path);
	return {std::istreambuf_iterator<char>(file), {}};
}

u8 *memory_at(u32 address, u32 size) {
	if (!Memory::IsValidRange(address, size))
		throw std::runtime_error("no such memory in: ");
	return Memory::GetPointerWriteUnchecked(address);
}

void load(const std::string &path, u32 address) {
	const std::vector<char> bytes = read_file(path);
	memcpy(memory_at(address, (u32)bytes.size()), bytes.data(), bytes.size());
}

// A system call in the snapshot names its module and function by index, so every index a game can
// hold must answer.
void answer_system_calls() {
	static const HLEFunction ending[] = {{0x1234BEEF, &on_return, "on_return", 'v', ""}};
	static HLEFunction any[512];
	static std::string names[150];
	for (HLEFunction &function : any)
		function = {0, &on_system_call, "any", 'v', ""};
	for (size_t index = 0; index < std::size(names); index++) {
		names[index] = "any" + std::to_string(index);
		RegisterHLEModule(names[index], std::size(any), any);
	}
	RegisterHLEModule("runner", std::size(ending), ending);
}

void start(const std::string &snapshot) {
	TimeInit();
	g_logManager.Init(&g_Config.bEnableLogging);
	answer_system_calls();
	coreState = CORE_RUNNING_CPU;
	currentMIPS = &mipsr4k;
	g_symbolMap = new SymbolMap();
	const std::vector<char> ram = read_file(snapshot + "/ram.bin");
	Memory::g_MemorySize = (u32)ram.size();
	PSP_CoreParameter().cpuCore = CPUCore::INTERPRETER;
	PSP_CoreParameter().fastForward = true;
	Memory::Init(Memory::MemMapSetupFlags::Default);
	mipsr4k.Reset();
	CoreTiming::Init();
	InitVFPU();
	memcpy(memory_at(RAM, (u32)ram.size()), ram.data(), ram.size());
	load(snapshot + "/vram.bin", VRAM);
	load(snapshot + "/scratchpad.bin", SCRATCHPAD);
	Memory::Write_U32(MIPS_MAKE_SYSCALL("runner", "on_return"), RETURN);
	Memory::Write_U32(MIPS_MAKE_JR_RA(), RETURN + 4);
	Memory::Write_U32(0, RETURN + 8);
}

void traced_step() {
	const MIPSOpcode op = Memory::Read_Opcode_JIT(currentMIPS->pc);
	const MIPSInfo info = MIPSGetInfo(op);
	const u32 size = MIPSGetMemoryAccessSize(op);
	const s32 offset = (s16)(op & 0xFFFF) & ((info & IS_VFPU) ? ~3 : ~0);
	const u32 at = ((currentMIPS->r[(op >> 21) & 31] + offset) & 0x3FFFFFFF) - RAM;
	for (u32 byte = at; byte < at + size && byte < Memory::g_MemorySize; byte++) {
		if (info & OUT_MEM)
			ram_writes[byte] = 1;
		else if (!ram_writes[byte])
			ram_reads[byte] = 1;
	}
	currentMIPS->SingleStep();
}

void call(const std::vector<u32> &registers, u32 function, const u32 (&arguments)[4], bool traced) {
	memcpy(currentMIPS->r, registers.data(), GPRS * 4);
	memcpy(currentMIPS->f, registers.data() + GPRS, FPRS * 4);
	for (int index = 0; index < VFPU_REGISTERS; index++)
		memcpy(&currentMIPS->v[voffset[index]], &registers[GPRS + FPRS + index], 4);
	memcpy(&currentMIPS->r[MIPS_REG_A0], arguments, sizeof(arguments));
	currentMIPS->r[MIPS_REG_RA] = RETURN;
	currentMIPS->pc = function;
	returned = false;
	if (traced) {
		ram_reads.resize(Memory::g_MemorySize);
		ram_writes.resize(Memory::g_MemorySize);
	}
	for (int slice = 0; slice < SLICES && !returned; slice++) {
		coreState = CORE_RUNNING_CPU;
		if (!traced)
			mipsr4k.RunLoopUntil(CoreTiming::GetTicks() + SLICE_TICKS);
		else
			for (int step = 0; step < SLICE_TICKS && !returned; step++)
				traced_step();
	}
	if (!returned) {
		std::ostringstream text;
		text << "did not return, pc " << std::hex << currentMIPS->pc << ": ";
		throw std::runtime_error(text.str());
	}
}

u32 number(std::istream &line) {
	u32 value;
	if (!(line >> std::hex >> value))
		throw std::runtime_error("a number is missing in: ");
	return value;
}

void write_bytes(std::istream &line) {
	const u32 address = number(line);
	std::string digits;
	line >> digits;
	u8 *target = memory_at(address, (u32)digits.size() / 2);
	for (size_t byte = 0; byte < digits.size() / 2; byte++)
		target[byte] = (u8)std::stoul(digits.substr(byte * 2, 2), nullptr, 16);
}

// The memory at `at`, zeros where there is none.
bool append(std::ostream &output, u32 at, u32 size) {
	const bool there = Memory::IsRAMAddress(at) && Memory::IsValidRange(at, size);
	if (there)
		output.write((const char *)Memory::GetPointerUnchecked(at), size);
	else
		output.write(std::string(size, '\0').data(), size);
	return there;
}

u32 word_at(u32 address) {
	u32 value;
	memcpy(&value, memory_at(address, 4), 4);
	return value;
}

void gather(std::istream &line, std::ostream &output) {
	const u32 pointer = number(line), offset = number(line), stride = number(line);
	const u32 count = number(line), size = number(line), base = word_at(pointer);
	for (u32 index = 0; index < count; index++)
		append(output, Memory::IsRAMAddress(base) ? base + offset + index * stride : 0, size);
}

void chain(std::istream &line, std::ostream &output) {
	const u32 head = number(line), next = number(line), count = number(line), size = number(line);
	u32 item = word_at(head);
	for (u32 index = 0; index < count; index++)
		item = append(output, item, size) ? word_at(item + next) : 0;
}

int run(const std::string &snapshot, const std::string &commands, const std::string &output_path) {
	start(snapshot);
	const std::vector<char> raw = read_file(snapshot + "/registers.bin");
	std::vector<u32> registers(GPRS + FPRS + VFPU_REGISTERS);
	if (raw.size() != registers.size() * 4)
		throw std::runtime_error(snapshot + "/registers.bin has the wrong size");
	memcpy(registers.data(), raw.data(), raw.size());

	std::ifstream lines(commands);
	std::ofstream output(output_path, std::ios::binary);
	if (!lines || !output)
		throw std::runtime_error("cannot open " + commands + " or " + output_path);
	std::vector<u8> kept;
	std::string text;
	int calls = 0;
	const auto begin = std::chrono::steady_clock::now();
	for (int row = 1; std::getline(lines, text); row++) {
		std::istringstream line(text);
		std::string verb;
		line >> verb;
		try {
			if (verb == "call" || verb == "trace") {
				const u32 function = number(line);
				u32 arguments[4] = {};
				for (u32 &argument : arguments)
					line >> std::hex >> argument;
				call(registers, function, arguments, verb == "trace");
				calls++;
			} else if (verb == "write") {
				write_bytes(line);
			} else if (verb == "read") {
				const u32 address = number(line), size = number(line);
				output.write((const char *)memory_at(address, size), size);
			} else if (verb == "gather") {
				gather(line, output);
			} else if (verb == "chain") {
				chain(line, output);
			} else if (verb == "keep") {
				const u8 *ram = memory_at(RAM, Memory::g_MemorySize);
				kept.assign(ram, ram + Memory::g_MemorySize);
			} else if (verb == "restore" && !kept.empty()) {
				memcpy(memory_at(RAM, Memory::g_MemorySize), kept.data(), kept.size());
			} else {
				throw std::runtime_error("cannot do: ");
			}
		} catch (const std::runtime_error &error) {
			throw std::runtime_error("line " + std::to_string(row) + ": " + error.what() + text.substr(0, 80));
		}
	}
	const std::chrono::duration<double> spent = std::chrono::steady_clock::now() - begin;
	if (!ram_reads.empty()) {
		std::ofstream(output_path + ".reads", std::ios::binary).write((const char *)ram_reads.data(), ram_reads.size());
		std::ofstream(output_path + ".writes", std::ios::binary).write((const char *)ram_writes.data(), ram_writes.size());
	}
	printf("%d calls in %.3f s\n", calls, spent.count());
	for (const auto &[caller, count] : system_calls)
		printf("system call from %08x: %d\n", caller, count);
	output.close();
	return output ? 0 : 1;
}

}  // namespace

int main(int argc, const char *argv[]) {
	if (argc != 4) {
		fprintf(stderr, "usage: snapshot_runner SNAPSHOT COMMANDS OUTPUT\n");
		return 2;
	}
	int status = 1;
	try {
		status = run(argv[1], argv[2], argv[3]);
	} catch (const std::exception &error) {
		fprintf(stderr, "%s\n", error.what());
	}
	fflush(stdout);
	_exit(status);  // Core's teardown expects a started emulator
}
