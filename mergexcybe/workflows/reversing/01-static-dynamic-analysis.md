# Manual Reverse Engineering Workflow: Static + Dynamic Analysis

## 1. Static triage
- `mergexcybe run objdump -d <binary>` - quick disassembly
- `mergexcybe run r2 -A <binary>` - autoanalysis in radare2

## 2. Deep static analysis
- Open the binary in Ghidra for decompilation and cross-reference analysis.

## 3. Dynamic analysis
- `mergexcybe run strace <binary>` - observe syscalls
- Debug with `gdb` (+ pwndbg) for breakpoints, register inspection, and
  memory examination.

## 4. Notes
Keep a running log of function names, structures, and behaviours you
identify - this becomes the basis of your write-up.
