"""Write the C and Verilog testbench of one module from its port list and test vectors.

Both testbenches print the failing vectors with the expected intermediate values, a table of wrong vectors
per group, and one line "RESULT <token> <module>: <label>". The labels are listed in README.md. The testbenches are
written into the build directory only, and are never part of a prompt.
"""

MAX_SHOWN = 25  # failing vectors printed in detail
MAX_MEM_IN = 2  # failing vectors printed with the whole input memory
MAX_WORDS = 8  # wrong memory words printed per failing vector
TIMEOUT_CYCLES = 5000  # per call, unless the module has "timeout_cycles"
RESET_IDLE = 200  # cycles without a call after a reset, unless the module has "reset_idle"


def _groups(vecs):
    return sorted({v["group"] for v in vecs})


def _expect(o, val):
    return 0 if val is None else val & ((1 << o["width"]) - 1)


def _mem(spec):
    """Memories that the module reads and writes in place: an array in C, a dual-port RAM in Verilog."""
    return spec.get("memories", [])


def _pack(words, width):
    return sum(w << (i * width) for i, w in enumerate(words))


def _esc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")


def c_testbench(name, spec, vecs, token):
    ins, outs, groups, mems = spec["inputs"], spec["outputs"], _groups(vecs), _mem(spec)
    n_in, n_out = max(1, len(ins)), max(1, len(outs))  # C++ has no arrays of length 0
    L = [
        "// Testbench of %s, written by llmhls/testbench.py." % name,
        '#include "%s.h"' % name,
        "#include <cstdio>",
        "#include <cstdint>",
        "#include <cstring>",
    ]
    if any(p["c"].startswith("ap_uint") for p in ins):
        L.append("#include <ap_int.h>")
    L += [
        "",
        "struct Vec { uint64_t in[%d][2]; uint64_t out[%d]; bool care[%d]; int group; const char *note; };"
        % (n_in, n_out, n_out),
    ]
    L.append("static const Vec vecs[] = {")
    for v in vecs:
        i = ", ".join(
            "{0x%xULL, 0x%xULL}" % (v["in"][p["name"]] >> 64, v["in"][p["name"]] & (2**64 - 1)) for p in ins
        )
        o = ", ".join("0x%xULL" % _expect(p, v["out"][p["name"]]) for p in outs)
        c = ", ".join("false" if v["out"][p["name"]] is None else "true" for p in outs)
        i, o, c = i or "{0, 0}", o or "0", c or "false"
        L.append(
            '    {{%s}, {%s}, {%s}, %d, "%s"},'
            % (i, o, c, groups.index(v["group"]), _esc(v["note"]).replace("%%", "%"))
        )
    L += ["};", "static const int N = sizeof(vecs) / sizeof(vecs[0]);"]
    L.append("static const char *groups[] = {%s};" % ", ".join('"%s"' % g for g in groups))
    L += [
        "static uint64_t got[2][%d][%d];" % (len(vecs), n_out),
    ]
    for p in mems:
        q, d = p["name"], p["depth"]
        for tag, k in (("in", 0), ("out", 1)):
            L.append("static const %s m%s_%s[%d][%d] = {" % (p["c"], tag, q, len(vecs), d))
            L += ["    {%s}," % ", ".join(map(str, v["mem"][q][k])) for v in vecs]
            L.append("};")
        L.append("static %s mgot_%s[2][%d][%d];" % (p["c"], q, len(vecs), d))
    L += [
        "static double bits2d(uint64_t b) { double d; std::memcpy(&d, &b, sizeof d); return d; }",
        "",
        "static void call(int n, int pass) {",
        "    const Vec &v = vecs[n]; uint64_t *out = got[pass][n];",
    ]
    args = []
    for p in mems:
        q = p["name"]
        L.append("    std::memcpy(mgot_%s[pass][n], min_%s[n], sizeof mgot_%s[pass][n]);" % (q, q, q))
        args.append("mgot_%s[pass][n]" % q)
    for k, p in enumerate(ins):
        if p["c"] == "double":
            args.append("bits2d(v.in[%d][1])" % k)
        elif p["c"].startswith("ap_uint"):
            L.append(
                "    %s a%d = v.in[%d][0]; a%d = (a%d << 64) | %s(v.in[%d][1]);"
                % (p["c"], k, k, k, k, p["c"], k)
            )
            args.append("a%d" % k)
        else:
            args.append("(%s)v.in[%d][1]" % (p["c"], k))
    ret = None
    for k, p in enumerate(outs):
        if p["c"] == "return":
            ret = k
        else:
            t = p["c"].rstrip("* ")
            L.append("    %s o%d = (%s)0x5a5a5a5a;" % (t, k, t))
            args.append("&o%d" % k)
    # The return value is kept in full, so that for example 2 or -1 instead of 1 is wrong.
    # The same holds for unsigned outputs. Only the sign extension of signed ones is removed.
    L.append(
        "    %s%s(%s);" % ("" if ret is None else "out[%d] = (uint64_t)" % ret, name, ", ".join(args))
    )
    for k, p in enumerate(outs):
        if k != ret:
            mask = " & 0x%xULL" % ((1 << p["width"]) - 1) if p.get("signed") else ""
            L.append("    out[%d] = (uint64_t)o%d%s;" % (k, k, mask))
    L += ["}", "", "static bool ok(int n, int pass) {"]
    L.append("    const Vec &v = vecs[n]; const uint64_t *g = got[pass][n];")
    for p in mems:
        q = p["name"]
        L.append(
            "    if (std::memcmp(mgot_%s[pass][n], mout_%s[n], sizeof mout_%s[n])) return false;" % (q, q, q)
        )
    for k, p in enumerate(outs):
        if p.get("tolerance"):
            L.append(
                "    { uint64_t d = g[%d] > v.out[%d] ? g[%d] - v.out[%d] : v.out[%d] - g[%d]; if (v.care[%d] && d > %dULL) return false; }"
                % (k, k, k, k, k, k, k, p["tolerance"])
            )
        else:
            L.append("    if (v.care[%d] && g[%d] != v.out[%d]) return false;" % (k, k, k))
    L += [
        "    return true;",
        "}",
        "",
        "int main() {",
        "    // Every vector runs twice, in opposite orders. A design that keeps state between calls gives",
        "    // different answers.",
        "    for (int i = 0; i < N; i++) call(i, 0);",
        "    for (int i = N - 1; i >= 0; i--) call(i, 1);",
        "    int wrong = 0, state = 0, shown = 0, n[%d] = {0}, w[%d] = {0};" % (len(groups), len(groups)),
        '    std::printf("\\n===== %s: C simulation, %%d vectors =====\\n", N);' % name,
        "    for (int i = 0; i < N; i++) {",
        "        const Vec &v = vecs[i];",
        "        bool a = ok(i, 0), b = ok(i, 1);",
        "        n[v.group]++;",
        "        if (a && b) continue;",
        "        w[v.group]++;",
        "        wrong++; if (a != b) state++;",
        "        if (shown++ >= %d) continue;" % MAX_SHOWN,
        '        std::printf("[WRONG] vector %d (%s)\\n", i, groups[v.group]);',
    ]
    for k, p in enumerate(ins):
        L.append('        std::printf("    %s = 0x");' % p["name"])
        if p["width"] > 64:
            L.append(
                '        std::printf("%%0%dllx%%016llx\\n", (unsigned long long)v.in[%d][0], (unsigned long long)v.in[%d][1]);'
                % ((p["width"] - 61) // 4, k, k)
            )
        else:
            L.append(
                '        std::printf("%%0%dllx\\n", (unsigned long long)v.in[%d][1]);'
                % ((p["width"] + 3) // 4, k)
            )
    for k, p in enumerate(outs):
        cast, f = (
            ("(long long)(int32_t)", "%lld")
            if p.get("signed")
            else ("(unsigned long long)", "0x%llx" if p["width"] > 8 else "%llu")
        )
        L.append(
            '        if (v.care[%d]) std::printf("    %s: expected %s, got %s\\n", %sv.out[%d], %sgot[a ? 1 : 0][i][%d]);'
            % (k, p["name"], f, f, cast, k, cast, k)
        )
    for p in mems:
        q, d = p["name"], p["depth"]
        L += [
            "        if (shown <= %d) {" % MAX_MEM_IN,
            '            std::printf("    input %s[0..%d] =");' % (q, d - 1),
            '            for (int j = 0; j < %d; j++) std::printf(" %%u", (unsigned)min_%s[i][j]);' % (d, q),
            '            std::printf("\\n");',
            "        }",
            "        { int m = 0;",
            "          for (int j = 0; j < %d; j++) {" % d,
            "            unsigned e = mout_%s[i][j], g = mgot_%s[a ? 1 : 0][i][j];" % (q, q),
            '            if (e != g && m++ < %d) std::printf("    %s[%%d]: expected %%u, got %%u\\n", j, e, g);'
            % (MAX_WORDS, q),
            "          }",
            '          std::printf("    %s: %%d of %d words are wrong\\n", m); }' % (q, d),
        ]
    L += [
        '        if (v.note[0]) std::printf("    %s\\n", v.note);',
        '        if (a != b) std::printf("    The same inputs gave another result in another order: the design keeps state between calls.\\n");',
        "    }",
        '    if (shown > %d) std::printf("(%%d more wrong vectors not shown)\\n", shown - %d);'
        % (MAX_SHOWN, MAX_SHOWN),
        '    std::printf("--- wrong vectors per group ---\\n");',
        '    for (int g = 0; g < %d; g++) std::printf("%%-16s %%d of %%d\\n", groups[g], w[g], n[g]);'
        % len(groups),
        '    std::printf("RESULT %s %s: %%s (%%d of %%d vectors correct)\\n", state ? "state_between_calls" : wrong ? "wrong_output" : "pass", N - wrong, N);'
        % (token, name),
        "    std::fflush(stdout);",
        "    return wrong ? 1 : 0;",
        "}",
    ]
    return "\n".join(L) + "\n"


def rtl_testbench(name, spec, vecs, token):
    ins, outs, groups, n, mems = spec["inputs"], spec["outputs"], _groups(vecs), len(vecs), _mem(spec)
    timeout, reset_idle = spec.get("timeout_cycles", TIMEOUT_CYCLES), spec.get("reset_idle", RESET_IDLE)
    slack = spec.get("latency_slack", 0)
    rng = lambda w: "[%d:0] " % (w - 1)
    L = [
        "// Testbench of %s, written by llmhls/testbench.py." % name,
        "`timescale 1ns/1ps",
        "module %s_tb;" % name,
    ]
    L.append("    localparam N = %d, G = %d, TIMEOUT = %d;" % (n, len(groups), timeout))
    L.append("    reg clk = 0, rst_n = 0, start = 0;")
    L += ["    reg %s%s;" % (rng(p["width"]), p["name"]) for p in ins]
    L += ["    wire %s%s;" % (rng(p["width"]), p["name"]) for p in outs]
    L.append("    wire done;")
    for p in ins:
        L.append("    reg %sv_%s [0:N-1];" % (rng(p["width"]), p["name"]))
    for p in outs:
        L.append(
            "    reg %se_%s [0:N-1]; reg c_%s [0:N-1]; reg %sg_%s;"
            % (rng(p["width"]), p["name"], p["name"], rng(p["width"]), p["name"])
        )
    L.append("    integer grp [0:N-1]; integer cnt [0:G-1]; integer bad [0:G-1];")
    ports = [".clk(clk)", ".rst_n(rst_n)", ".start(start)", ".done(done)"] + [
        ".%s(%s)" % (p["name"], p["name"]) for p in ins + outs
    ]
    for p in mems:
        q, w, d = p["name"], p["width"], p["depth"]
        aw = (d - 1).bit_length()
        L.append("    // Dual-port RAM of %s: read latency of one cycle." % q)
        L.append("    reg %sm_%s [0:%d];" % (rng(w), q, d - 1))
        L.append("    reg [%d:0] mi_%s [0:N-1]; reg [%d:0] mo_%s [0:N-1];" % (w * d - 1, q, w * d - 1, q))
        for s in "ab":
            L.append(
                "    wire %s%s_addr_%s; wire %s_we_%s; wire %s%s_wdata_%s; reg %s%s_rdata_%s;"
                % (rng(aw), q, s, q, s, rng(w), q, s, rng(w), q, s)
            )
            ports += [".%s_%s_%s(%s_%s_%s)" % (q, x, s, q, x, s) for x in ("addr", "we", "wdata", "rdata")]
        L.append("    always @(posedge clk) begin")
        for s, o in ("ab", "ba"):
            L.append(
                "        %s_rdata_%s <= (%s_we_%s === 1'b1 && %s_addr_%s === %s_addr_%s) ? {%d{1'bx}} : m_%s[%s_addr_%s];"
                % (q, s, q, o, q, o, q, s, w, q, q, s)
            )
        for s in "ab":
            L.append(
                "        if (%s_we_%s === 1'b1) m_%s[%s_addr_%s] <= %s_wdata_%s;" % (q, s, q, q, s, q, s)
            )
        L.append(
            "        if (%s_we_a === 1'b1 && %s_we_b === 1'b1 && %s_addr_a === %s_addr_b) m_%s[%s_addr_a] <= {%d{1'bx}};"
            % (q, q, q, q, q, q, w)
        )
        L.append("    end")
    L += ["", "    %s dut(%s);" % (name, ", ".join(ports)), "", "    always #5 clk = ~clk;", ""]
    L.append("    initial begin")
    for i, v in enumerate(vecs):
        s = " ".join("v_%s[%d] = %d'h%x;" % (p["name"], i, p["width"], v["in"][p["name"]]) for p in ins)
        s += " " + " ".join(
            "e_%s[%d] = %d'h%x; c_%s[%d] = %d;"
            % (
                p["name"],
                i,
                p["width"],
                _expect(p, v["out"][p["name"]]),
                p["name"],
                i,
                v["out"][p["name"]] is not None,
            )
            for p in outs
        )
        for p in mems:
            q, w = p["name"], p["width"]
            for tag, k in (("i", 0), ("o", 1)):
                s += " m%s_%s[%d] = %d'h%x;" % (tag, q, i, w * p["depth"], _pack(v["mem"][q][k], w))
        L.append("        %s grp[%d] = %d;" % (s, i, groups.index(v["group"])))
    L += ["    end", "", "    task note(input integer i);", "        case (i)"]
    L += [
        '            %d: $display("    %s");' % (i, _esc(v["note"])) for i, v in enumerate(vecs) if v["note"]
    ]
    L += [
        "            default: ;",
        "        endcase",
        "    endtask",
        "",
        "    task gname(input integer g);",
        "        case (g)",
    ]
    L += ['            %d: $write("%-16s");' % (i, g) for i, g in enumerate(groups)]
    L += ["        endcase", "    endtask", ""]
    garbage = " ".join("%s = {%d{1'b1, 1'b0}};" % (p["name"], (p["width"] + 1) // 2) for p in ins)
    apply_v = " ".join("%s = v_%s[i];" % (p["name"], p["name"]) for p in ins)
    for p in mems:
        apply_v += " for (k = 0; k < %d; k = k + 1) m_%s[k] = mi_%s[i][k*%d +: %d];" % (
            p["depth"], p["name"], p["name"], p["width"], p["width"],
        )  # fmt: skip
    writing = " || ".join("%s_we_%s !== 1'b0" % (p["name"], s) for p in mems for s in "ab")
    late = lambda text: [
        "                if (%s) begin" % writing,
        "                    proto = proto + 1;",
        '                    if (proto <= 5) $display("[PROTOCOL] %s", $time);' % text,
        "                end",
    ] if mems else []  # fmt: skip
    L += [
        "    integer i, k, cyc, gap, passed, wrong, timeouts, xs, proto, lat_min, lat_max, shown;",
        "    reg hit, isx;",
        "    integer mw;" if mems else "",
        "",
        "    // Between calls the inputs carry other values, and done must stay low.",
        "    task idle(input integer c);",
        "        integer j;",
        "        begin",
        "            for (j = 0; j < c; j = j + 1) begin",
        "                %s" % garbage,
        "                @(negedge clk);",
        "                if (done !== 1'b0) begin",
        "                    proto = proto + 1;",
        '                    if (proto <= 5) $display("[PROTOCOL] done is %b at %0t ns while no call is running.", done, $time);',
        "                end",
        *late("a write enable of the RAM is not low at %0t ns while no call is running."),
        "            end",
        "        end",
        "    endtask",
        "",
        "    initial begin",
        "        passed = 0; wrong = 0; timeouts = 0; xs = 0; proto = 0; lat_min = 0; lat_max = 0; shown = 0;",
        "        for (k = 0; k < G; k = k + 1) begin cnt[k] = 0; bad[k] = 0; end",
        "        %s" % garbage,
        "        repeat (10) @(negedge clk); rst_n = 1; @(negedge clk);",
        '        $display("===== %s: RTL simulation, %%0d vectors =====", N);' % name,
        "        idle(5);",
        "        // Reset during a call: the call is dropped, and no done may follow.",
        "        i = 0; %s start = 1; @(negedge clk); start = 0; @(negedge clk);" % apply_v,
        "        rst_n = 0; repeat (10) @(negedge clk); rst_n = 1;",
        "        idle(%d);" % reset_idle,
        '        if (proto > 0) $display("[PROTOCOL] done was not low after a reset.");',
        "",
        "        for (i = 0; i < N; i = i + 1) begin",
        "            %s" % apply_v,
        "            start = 1; @(negedge clk); start = 0;",
        "            cyc = 1;",
        "            while (done !== 1'b1 && cyc < TIMEOUT) begin @(negedge clk); cyc = cyc + 1; end",
        "            cnt[grp[i]] = cnt[grp[i]] + 1;",
        "            if (done !== 1'b1) begin",
        "                timeouts = timeouts + 1; bad[grp[i]] = bad[grp[i]] + 1;",
        '                if (timeouts <= 3) begin $display("[TIMEOUT] vector %0d: no done within %0d cycles. The FSM may be stuck.", i, TIMEOUT); note(i); end',
        "                rst_n = 0; repeat (10) @(negedge clk); rst_n = 1; @(negedge clk);",
        '                if (timeouts == 5) begin $display("Stopped after 5 timeouts."); i = N; end',
        "            end else begin",
        "                " + " ".join("g_%s = %s;" % (p["name"], p["name"]) for p in outs),
        "                if (lat_max == 0) begin lat_min = cyc; lat_max = cyc; end",
        "                if (cyc < lat_min) lat_min = cyc;",
        "                if (cyc > lat_max) lat_max = cyc;",
        "                hit = 1; isx = 0;",
        *late("a write enable of the RAM is not low while done is high (%0t ns). All results must be in the RAM before."),
    ]
    for p in mems:
        q, d, w = p["name"], p["depth"], p["width"]
        L.append(
            "                for (k = 0; k < %d; k = k + 1) if (^m_%s[k] === 1'bx) begin isx = 1; hit = 0; end else if (m_%s[k] !== mo_%s[i][k*%d +: %d]) hit = 0;"
            % (d, q, q, q, w, w)
        )
    for p in outs:
        q = p["name"]
        L.append("                if (c_%s[i] && ^g_%s === 1'bx) begin isx = 1; hit = 0; end" % (q, q))
        if p.get("tolerance"):
            L.append(
                "                else if (c_%s[i] && ((g_%s > e_%s[i]) ? g_%s - e_%s[i] : e_%s[i] - g_%s) > %d) hit = 0;"
                % (q, q, q, q, q, q, q, p["tolerance"])
            )
        else:
            L.append("                else if (c_%s[i] && g_%s !== e_%s[i]) hit = 0;" % (q, q, q))
    L += [
        "                if (hit) passed = passed + 1;",
        "                else begin",
        "                    bad[grp[i]] = bad[grp[i]] + 1;",
        "                    if (isx) xs = xs + 1; else wrong = wrong + 1;",
        "                    shown = shown + 1;",
        "                    if (shown <= %d) begin" % MAX_SHOWN,
        '                        $write("[WRONG] vector %0d (", i); gname(grp[i]); $display(")");',
    ]
    for p in ins:
        L.append('                        $display("    %s = 0x%%h", v_%s[i]);' % (p["name"], p["name"]))
    for p in outs:
        q = p["name"]
        a, f = ("$signed(%s)", "%0d") if p.get("signed") else ("%s", "0x%h" if p["width"] > 8 else "%0d")
        L.append(
            '                        if (c_%s[i]) $display("    %s: expected %s, got %s", %s, %s);'
            % (q, q, f, f, a % ("e_%s[i]" % q), a % ("g_" + q))
        )
    for p in mems:
        q, d, w = p["name"], p["depth"], p["width"]
        L += [
            "                        if (shown <= %d) begin" % MAX_MEM_IN,
            '                            $write("    input %s[0..%d] =");' % (q, d - 1),
            '                            for (k = 0; k < %d; k = k + 1) $write(" %%0d", mi_%s[i][k*%d +: %d]);'
            % (d, q, w, w),
            '                            $write("\\n");',
            "                        end",
            "                        mw = 0;",
            "                        for (k = 0; k < %d; k = k + 1) if (m_%s[k] !== mo_%s[i][k*%d +: %d]) begin"
            % (d, q, q, w, w),
            "                            mw = mw + 1;",
            '                            if (mw <= %d) $display("    %s[%%0d]: expected %%0d, got %%0d", k, mo_%s[i][k*%d +: %d], m_%s[k]);'
            % (MAX_WORDS, q, q, w, w, q),
            "                        end",
            '                        $display("    %s: %%0d of %d words are wrong", mw);' % (q, d),
        ]
    gaps = "(i %% 16 == 15) ? 40 : (i %% 4 == 3) ? (i / 4) %% 8 : 0"
    L += [
        "                        note(i);",
        "                    end",
        "                end",
        "                // done must be high for one cycle only. The next start comes in the very next cycle for",
        "                // most vectors, and after a pause for the others.",
        "                @(negedge clk);",
        "                if (done !== 1'b0) begin",
        "                    proto = proto + 1;",
        '                    if (proto <= 5) $display("[PROTOCOL] vector %0d: done is still %b one cycle after done.", i, done);',
        "                end",
        "                idle(%s);" % gaps.replace("%%", "%"),
        "            end",
        "        end",
        "        idle(50);",
        "",
        '        if (shown > %d) $display("(%%0d more wrong vectors not shown)", shown - %d);'
        % (MAX_SHOWN, MAX_SHOWN),
        '        $display("--- wrong vectors per group ---");',
        '        for (k = 0; k < G; k = k + 1) begin gname(k); $display(" %0d of %0d", bad[k], cnt[k]); end',
        '        $display("Latency (start to done) of %s: min %%0d, max %%0d cycles (a difference of up to %d is allowed).", lat_min, lat_max);'
        % (name, slack),
        '        $write("RESULT %s %s: ");' % (token, name),
        '        if (timeouts > 0)                       $write("timeout");',
        '        else if (xs > 0)                        $write("x_output");',
        '        else if (wrong > 0)                     $write("wrong_output");',
        '        else if (proto > 0)                     $write("protocol_error");',
        '        else if (lat_max - lat_min > %d)         $write("latency_not_constant");' % slack,
        '        else                                    $write("pass");',
        '        $display(" (%0d of %0d vectors correct)", passed, N);',
        "        $finish;",
        "    end",
        "endmodule",
    ]
    return "\n".join(L) + "\n"


def write(name, spec, vecs, flow, token):
    """File name and text of the testbench. The token marks the genuine RESULT line, so that text printed by
    the design under test cannot be taken for a result."""
    if flow == "hls":
        return name + "_tb.cpp", c_testbench(name, spec, vecs, token)
    return name + "_tb.v", rtl_testbench(name, spec, vecs, token)
