// Targeted Ghidra 12+ Headless C Decompiler for low-RAM hosts (-noanalysis safe).
// Disassembles & decompiles ONLY the requested RVAs (plus their immediate 1-hop
// direct callees) without triggering whole-binary auto-analysis on a large PE.
//
// Usage:
//   analyzeHeadless <proj_dir> <proj_name> -process <exe_name> -noanalysis \
//       -scriptPath <scripts_dir> -postScript DecompileRvas.java <out.c> <rva_hex_1> [rva_hex_2 ...]
//@category VIctory

import java.io.FileWriter;
import java.io.PrintWriter;
import java.util.LinkedHashSet;
import java.util.Set;

import ghidra.app.cmd.disassemble.DisassembleCommand;
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.listing.InstructionIterator;
import ghidra.program.model.symbol.FlowType;
import ghidra.program.model.symbol.Reference;

public class DecompileRvas extends GhidraScript {

    private Function ensureFunction(Address addr) {
        Function fn = getFunctionAt(addr);
        if (fn == null) {
            DisassembleCommand dis = new DisassembleCommand(addr, null, true);
            dis.applyTo(currentProgram, monitor);
            CreateFunctionCmd cf = new CreateFunctionCmd(addr);
            cf.applyTo(currentProgram, monitor);
            fn = getFunctionAt(addr);
            if (fn == null) {
                fn = getFunctionContaining(addr);
            }
        }
        return fn;
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            println("Usage: DecompileRvas.java <out_path> <rva_hex> [rva_hex...]");
            return;
        }
        String outPath = args[0];
        Address imageBase = currentProgram.getImageBase();

        Set<Address> roots = new LinkedHashSet<>();
        for (int i = 1; i < args.length; i++) {
            String s = args[i].trim();
            if (s.startsWith("0x") || s.startsWith("0X")) {
                s = s.substring(2);
            }
            long rva = Long.parseUnsignedLong(s, 16);
            roots.add(imageBase.add(rva));
        }

        // Disassemble roots and collect up to 12 immediate direct callees per root (cap 48 total)
        Set<Address> allTargets = new LinkedHashSet<>(roots);
        for (Address root : roots) {
            Function fn = ensureFunction(root);
            if (fn != null) {
                InstructionIterator it = currentProgram.getListing().getInstructions(fn.getBody(), true);
                int hopCount = 0;
                while (it.hasNext() && hopCount < 12) {
                    Instruction ins = it.next();
                    FlowType ft = ins.getFlowType();
                    if (ft.isCall() || ft.isJump()) {
                        for (Reference ref : ins.getReferencesFrom()) {
                            Address to = ref.getToAddress();
                            if (to != null && to.isMemoryAddress() && !fn.getBody().contains(to)) {
                                if (currentProgram.getMemory().contains(to) && allTargets.size() < 48) {
                                    allTargets.add(to);
                                    hopCount++;
                                }
                            }
                        }
                    }
                }
            }
        }

        DecompInterface decomp = new DecompInterface();
        DecompileOptions opts = new DecompileOptions();
        decomp.setOptions(opts);
        decomp.openProgram(currentProgram);

        try (PrintWriter out = new PrintWriter(new FileWriter(outPath))) {
            out.printf("// Targeted Ghidra Headless decompilation of %s (ImageBase=%s)%n",
                currentProgram.getName(), imageBase.toString());
            out.printf("// Targets requested: %d, total with 1-hop callees: %d%n%n",
                roots.size(), allTargets.size());

            for (Address addr : allTargets) {
                long rva = addr.subtract(imageBase);
                Function fn = ensureFunction(addr);
                out.printf("================================================================================%n");
                out.printf("RVA: 0x%08x  (VA: %s)  %s%n",
                    rva, addr.toString(), roots.contains(addr) ? "[ROOT]" : "[CALLEE]");
                if (fn == null) {
                    out.printf("// FAILED to create function at %s%n%n", addr.toString());
                    continue;
                }
                out.printf("Function: %s  Size: %d bytes%n",
                    fn.getName(), fn.getBody().getNumAddresses());
                out.printf("--------------------------------------------------------------------------------%n");
                DecompileResults res = decomp.decompileFunction(fn, 30, monitor);
                if (res != null && res.decompileCompleted() && res.getDecompiledFunction() != null) {
                    out.println(res.getDecompiledFunction().getC());
                } else {
                    out.printf("// Decompilation failed: %s%n%n",
                        res != null ? res.getErrorMessage() : "null");
                }
            }
        } finally {
            decomp.dispose();
        }
        println("Wrote decompilation to " + outPath);
    }
}
