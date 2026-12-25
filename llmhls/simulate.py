"""Simulate generated files, one module at a time, and give every module a verdict.

Backends:
  xilinx  Vitis HLS (C simulation, then C synthesis) or Vivado (behavioral simulation with the real IP cores)
  quick   a C++ compiler with the user's ap_int headers, or Icarus Verilog with simple models of the IP cores.
          No synthesis, no HLS latency. For a first look and for the self-test.

Verdicts: pass, or one of
  compile_error, elab_error, crash (no result: it stopped or exited early), timeout, x_output, wrong_output,
  state_between_calls, protocol_error, latency_not_constant, synth_error, cosim_error, tool_timeout, tool_error
"""

import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import time

from . import testbench
from .design import read


class Options:
    backend = "xilinx"  # or "quick"
    setup = ""  # shell command that makes the tools available, e.g. "module load xilinx/2023.2"
    timeout = 1800  # seconds per tool run
    threads = 1
    cosim = False
    hls_include = ""  # quick backend: folder with ap_int.h
    cxx = "c++"
    seed = 1
    keep = False  # keep the tool projects and testbenches


def run_cmd(cmd, cwd, opt):
    """Run a tool in its own process group, so that a timeout kills the tool and all its children."""
    t0 = time.time()
    full = "%s >/dev/null 2>&1; %s" % (opt.setup, cmd) if opt.setup else cmd
    p = subprocess.Popen(
        ["bash", "-lc" if opt.setup else "-c", full],
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    try:
        out, _ = p.communicate(timeout=opt.timeout)
        return p.returncode, out, time.time() - t0, False
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                break
            time.sleep(1)
        out, _ = p.communicate()
        return -1, out or "", time.time() - t0, True


def closure(design, module):
    """The module and everything below it, lowest level first."""
    out = []
    for u in design.modules[module]["uses"]:
        out += [m for m in closure(design, u) if m not in out]
    return out + [module]


def result_line(log, token, module):
    m = re.search(r"RESULT %s %s: (\w+)" % (token, module), log)
    return m.group(1) if m else None


def spread(design, module, lo, hi):
    return hi - lo > design.modules[module].get("latency_slack", 0)


# ------------------------------------------------------------------ HLS
def hls_quick(design, module, build, token, opt):
    src = [m + ".cpp" for m in closure(design, module)]
    inc = "-I'%s'" % opt.hls_include if opt.hls_include else ""
    flags = "-std=c++14 -O1 -w -ffp-contract=off -I. %s" % inc
    exe = module + "_csim"
    rc, out, dt, to = run_cmd(
        "%s %s %s_tb.cpp %s -o %s" % (opt.cxx, flags, module, " ".join(src), exe), build, opt
    )
    log = "=== compile ===\n" + out
    if to or rc:
        return ("tool_timeout" if to else "compile_error"), log, dt, ""
    rc, out, d2, to = run_cmd("./" + exe, build, opt)
    log = "=== C simulation ===\n" + out
    label = "tool_timeout" if to else result_line(out, token, module) or "crash"
    return label, log, dt + d2, ""


def hls_xilinx(design, module, build, token, opt):
    src = [m + ".cpp" for m in closure(design, module)]
    proj = "proj_" + module
    tcl = [
        "open_project -reset " + proj,
        "set_top " + module,
        "add_files {%s}" % " ".join(src),
        "add_files -tb %s_tb.cpp" % module,
        "open_solution -reset sol -flow_target vivado",
        "set_part %s" % design.d["part"],
        "create_clock -period %s" % design.d["clock_ns"],
        "csim_design",  # a failing testbench stops the script here
        'puts "HARNESS: C simulation finished, starting C synthesis"',
        "csynth_design",
        'puts "HARNESS: C synthesis finished"',
    ]
    if opt.cosim:
        tcl += ["cosim_design", 'puts "HARNESS: C/RTL cosimulation finished"']
    with open(os.path.join(build, "run_%s.tcl" % module), "w") as f:
        f.write("\n".join(tcl + ["exit", ""]))
    rc, log, dt, to = run_cmd("vitis_hls -f run_%s.tcl" % module, build, opt)
    label = result_line(log, token, module)
    rpt = os.path.join(build, proj, "sol", "syn", "report", module + "_csynth.rpt")
    synth = "HARNESS: C synthesis finished" in log and os.path.exists(rpt)
    latency, lat_ok = "", True
    if os.path.exists(rpt):
        r = read(rpt)
        k = r.find("+ Latency:")
        if k >= 0:
            log += "\n=== C synthesis latency (%s_csynth.rpt) ===\n%s" % (module, r[k : k + 1500])
            m = re.search(r"\|\s*(\d+|\?)\|\s*(\d+|\?)\|", r[k:])
            if m:
                latency = "%s-%s" % m.groups()
                lat_ok = "?" not in latency and not spread(design, module, int(m.group(1)), int(m.group(2)))
    if to:
        label = "tool_timeout"
    elif label is None:
        if "csim_design" not in log and "CSIM" not in log and "csim" not in log.lower():
            label = "tool_error"
        else:
            label = (
                "compile_error"
                if re.search(r"compilation error|error: |undefined reference", log)
                else "crash"
            )
    elif label == "pass" and not synth:
        label = "synth_error"
        log += "\n[harness] C simulation passed, but C synthesis failed.\n"
    elif label == "pass" and not lat_ok:
        label = "latency_not_constant"
        log += "\n[harness] All outputs are correct, but the latency of %s is not constant: %s cycles.\n" % (
            module,
            latency,
        )
    elif label == "pass" and opt.cosim and "HARNESS: C/RTL cosimulation finished" not in log:
        label = "cosim_error"
    return label, log, dt, latency


# ------------------------------------------------------------------ RTL
def rtl_label(design, module, log, token):
    label = result_line(log, token, module)
    m = re.search(r"Latency \(start to done\) of %s: min (\d+), max (\d+)" % module, log)
    return label, "%s-%s" % m.groups() if m else ""


def rtl_quick(design, module, build, token, opt):
    src = [m + ".v" for m in closure(design, module)]
    if design.d.get("ip_models"):
        shutil.copy(design.file(design.d["ip_models"]), os.path.join(build, "fp_ip_models.v"))
        src.append("fp_ip_models.v")
    exe = module + ".vvp"
    cmd = "iverilog -g2012 -o %s -s %s_tb %s_tb.v %s" % (exe, module, module, " ".join(src))
    rc, out, dt, to = run_cmd(cmd, build, opt)
    if to:
        return "tool_timeout", out, dt, ""
    if rc:
        syntax = re.search(r"syntax error|[Mm]alformed|I give up|Invalid|directive", out) is not None
        return ("compile_error" if syntax else "elab_error"), "=== iverilog ===\n" + out, dt, ""
    rc, out, d2, to = run_cmd("vvp -n " + exe, build, opt)
    label, latency = rtl_label(design, module, out, token)
    return "tool_timeout" if to else label or "crash", "=== simulation ===\n" + out, dt + d2, latency


def rtl_xilinx(design, modules, build, tokens, opt):
    """One Vivado project for all modules, because generating the IP cores takes the longest."""
    ip = []
    if design.d.get("ip_dir"):
        ipdir = os.path.join(build, "ip")
        os.makedirs(ipdir, exist_ok=True)
        for x in sorted(os.listdir(design.file(design.d["ip_dir"]))):
            if x.endswith(".xci"):
                shutil.copy(design.file(design.d["ip_dir"], x), ipdir)
        ip = [
            "foreach x [glob ./ip/*.xci] { import_ip $x }",
            "catch { upgrade_ip [get_ips] -quiet }",
            "generate_target simulation [get_ips]",
        ]
    need = [m for m in design.modules if any(m in closure(design, t) for t in modules)]
    tcl = [
        "set_param general.maxThreads %d" % opt.threads,
        "create_project -force proj ./proj -part %s" % design.d["part"],
        *ip,
        # Compile every design file. In the default mode, Vivado silently drops a file it cannot parse,
        # and the log then only says "Module not found".
        "set_property source_mgmt_mode None [current_project]",
        "add_files -norecurse {%s}" % " ".join(m + ".v" for m in need),
        "add_files -norecurse -fileset sim_1 {%s}" % " ".join(m + "_tb.v" for m in modules),
        "set_property -name {xsim.simulate.runtime} -value {all} -objects [get_filesets sim_1]",
        "set_property -name {xsim.elaborate.mt_level} -value {%s} -objects [get_filesets sim_1]"
        % ("off" if opt.threads == 1 else str(opt.threads)),
        "set sim ./proj/proj.sim/sim_1/behav/xsim",
    ]
    for m in modules:
        tcl.append("# ---- %s" % m)
        for f in need:
            tcl.append(
                "set_property is_enabled %s [get_files %s.v]" % (str(f in closure(design, m)).lower(), f)
            )
        for f in modules:
            tcl.append("set_property is_enabled %s [get_files %s_tb.v]" % (str(f == m).lower(), f))
        tcl += [
            "set_property top %s [current_fileset]" % m,
            "set_property top %s_tb [get_filesets sim_1]" % m,
            "file delete -force $sim",
            'if {[catch {launch_simulation -mode behavioral} err]} { puts "HARNESS: %s launch_simulation failed: $err" }'
            % m,
            "catch { close_sim -force -quiet }",
            "file mkdir logs/%s" % m,
            "foreach l {compile elaborate simulate} { catch { file copy -force $sim/$l.log logs/%s/$l.log } }"
            % m,
            'puts "HARNESS: %s simulation step finished"' % m,
        ]
    with open(os.path.join(build, "run_sim.tcl"), "w") as f:
        f.write("\n".join(tcl + ["exit", ""]))
    rc, out, dt, to = run_cmd("vivado -mode batch -nojournal -notrace -source run_sim.tcl", build, opt)
    with open(os.path.join(build, "vivado_stdout.log"), "w") as f:
        f.write(out)
    res = {}
    for m in modules:
        logs = {}
        for n in ("compile", "elaborate", "simulate"):
            p = os.path.join(build, "logs", m, n + ".log")
            if os.path.exists(p):
                logs[n] = read(p)
        log = "\n".join("=== %s.log ===\n%s" % kv for kv in logs.items())
        label, latency = rtl_label(design, m, log, tokens[m])
        err = lambda n: re.search(r"^\s*ERROR", logs.get(n, ""), re.M) is not None
        if label is None:
            if to and "HARNESS: %s simulation step finished" % m not in out:
                label = "tool_timeout"
            elif err("compile"):
                label = "compile_error"
            elif err("elaborate"):
                label = "elab_error"
            else:
                label = "crash" if "simulate" in logs else "tool_error"
            if label in ("tool_error", "tool_timeout") or not logs:
                log = "=== vivado ===\n" + out[-15000:] + "\n" + log
        res[m] = (label, log, dt / len(modules), latency)
    return res


# ------------------------------------------------------------------ all modules
def simulate(design, flow, files, modules, build, opt):
    """Simulate every module. Returns {module: dict(verdict, log, seconds, latency)} in the given order."""
    os.makedirs(build, exist_ok=True)
    if flow == "hls":
        need = [m for m in design.modules if any(m in closure(design, t) for t in modules)]
        files = dict(design.headers(need), **files)  # the model's own header wins
    for n, body in files.items():
        with open(os.path.join(build, n), "w") as f:
            f.write(body)
    tokens, secret = {}, set()
    for m in modules:
        tokens[m] = secrets.token_hex(6)
        n, text = testbench.write(m, design.modules[m], design.vectors(m, opt.seed), flow, tokens[m])
        with open(os.path.join(build, n), "w") as f:
            f.write(text)
        secret.update(x.strip() for x in text.splitlines() if len(x.strip()) > 8)
    if flow == "rtl" and opt.backend == "xilinx":
        res = rtl_xilinx(design, modules, build, tokens, opt)
    else:
        one = {
            ("hls", "quick"): hls_quick,
            ("hls", "xilinx"): hls_xilinx,
            ("rtl", "quick"): rtl_quick,
        }[flow, opt.backend]
        res = {m: one(design, m, build, tokens[m], opt) for m in modules}
    out = {}
    for m in modules:
        label, log, dt, latency = res[m]
        if label == "tool_timeout":
            log += "\n[harness] The tool was stopped after %d s.\n" % opt.timeout
        elif label == "crash":
            log += (
                "\n[harness] The simulation of %s ended without a result (it crashed or stopped early).\n" % m
            )
        # Compilers quote source lines in their messages. The model must not see the testbench.
        log = "\n".join("[testbench line removed]" if x.strip() in secret else x for x in log.split("\n"))
        log = log.replace(tokens[m] + " ", "").replace(os.path.abspath(build) + os.sep, "")
        out[m] = dict(verdict=label, log=log, seconds=dt, latency=latency)
    if not opt.keep:
        clean(build)
    return out


def clean(build):
    """Keep the generated files and the logs; drop tool projects, programs and testbenches."""
    for n in os.listdir(build):
        p = os.path.join(build, n)
        if os.path.isdir(p) and (n.startswith("proj") or n in ("ip", ".Xil", "logs")):
            shutil.rmtree(p, ignore_errors=True)
        elif re.search(
            r"(_tb\.(cpp|v)|_csim|\.vvp|\.jou|\.backup\.log|^fp_ip_models\.v)$", n
        ) and os.path.isfile(p):
            os.remove(p)


def feedback_log(results, limit=60000):
    """The log for the next prompt: a summary, then the log of every module that failed."""
    head = ["=== summary ==="]
    for m, r in results.items():
        head.append(
            "%s: %s%s" % (m, r["verdict"], " (latency %s cycles)" % r["latency"] if r["latency"] else "")
        )
    bad = [m for m in results if results[m]["verdict"] != "pass"]
    parts = ["\n".join(head)]
    for m in bad:
        parts.append("=== %s ===\n%s" % (m, trim(results[m]["log"].strip(), limit // len(bad))))
    return "\n\n".join(parts) + "\n"


def anonymous(text, home=None, user=None, hosts=None):
    """Remove the home folder, the user name and the computer name. The tools print them, and the model does not need them."""
    home = home or os.path.expanduser("~")
    user = user or os.path.basename(home)
    hosts = hosts or [socket.getfqdn(), socket.gethostname(), socket.gethostname().split(".")[0]]
    words = [(h, "/home/user") for h in (os.path.realpath(home), home) if h.count("/") > 1]
    words += [(h, "host") for h in sorted(hosts, key=len, reverse=True) if h != "localhost"]
    words += [(user, "user")] if user != "root" else []
    for old, new in words:
        if len(old) > 2:  # a shorter name would also match other text
            text = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(old), lambda m: new, text)
    return text


def trim(text, limit):
    if len(text) <= limit:
        return text
    a = limit // 6  # keep the end: it has the last errors and the result
    return "%s\n\n[... %d characters removed ...]\n\n%s" % (text[:a], len(text) - limit, text[-(limit - a) :])
