#!/usr/bin/env python3
"""LLM harness for HLS and RTL generation with a two-level prompt.

The Level-1 prompt asks for the design. The harness extracts the files from the answer, simulates every module
with strict testbenches, and sends the log back with the Level-2 prompt until all modules pass or the limit of
calls is reached. The model never sees a testbench.

  # look at the prompt; no call, no tools
  python3 run_harness.py --flow rtl --target SamplerZ --dry-run --no-ip-doc
  # test your own files; no model
  python3 run_harness.py --flow rtl --target BerExp --check path/to/files
  # run with a model (prices are USD per million tokens and are needed for the budget)
  python3 run_harness.py --flow hls --target BerExp --provider anthropic --model MODEL \\
      --price-in 0 --price-out 0 --budget-usd 2 --setup "module load xilinx/2023.2"

Writes a new folder under runs/ with every prompt, answer and log, results.csv and summary.json, and adds the
cost of every call to runs/ledger.jsonl. Needs Python 3.9 or later, and Vitis HLS / Vivado 2023.2 unless
--sim quick is used. See README.md.
"""

import argparse
import contextlib
import csv
import datetime
import fcntl
import json
import os
import re
import sys
import time

from llmhls import checks, extract, providers, simulate
from llmhls.design import Design, read

ROOT = os.path.dirname(os.path.abspath(__file__))


def say(*a):
    print(datetime.datetime.now().strftime("[%H:%M:%S]"), *a, flush=True)


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def spent_usd(ledger):
    if not os.path.exists(ledger):
        return 0.0
    with open(ledger) as f:
        return sum(json.loads(line)["usd"] for line in f if line.strip())


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_argument_group("task")
    g.add_argument("--design", default=os.path.join(ROOT, "designs", "falcon_samplerz"), help="design folder")
    g.add_argument("--flow", choices=["hls", "rtl"], required=True)
    g.add_argument(
        "--target",
        help="what to generate: a target of design.json (default: its last one, with all modules)",
    )
    g.add_argument(
        "--given",
        metavar="DIR",
        help="folder with finished submodules: they are attached to the prompt and not requested",
    )
    g.add_argument(
        "--feedback",
        choices=["level2", "log", "none"],
        default="level2",
        help="prompt after a failure: Level-2 prompt and log, log only, or no second call",
    )
    g.add_argument(
        "--extra-log",
        choices=sorted(checks.CHECKS),
        nargs="+",
        default=[],
        help="more logs about the generated code, attached after a failure as separate files (default none)",
    )
    g.add_argument("--runs", type=int, default=1, help="independent runs")
    g.add_argument(
        "--start-from",
        metavar="DIR",
        help="output folder of an earlier invocation: its first answers and their simulation are used again, so "
        "that several kinds of feedback start from the same designs",
    )
    g.add_argument("--max-iters", type=int, default=5, help="model calls per run (default 5)")
    g = ap.add_argument_group("model")
    g.add_argument("--provider", choices=sorted(providers.PROVIDERS))
    g.add_argument("--model", help="model name of the provider")
    g.add_argument("--base-url", help="openai provider: address of the service, up to and including /v1")
    g.add_argument("--key-env", help="environment variable with the API key")
    g.add_argument("--max-tokens", type=int, default=64000, help="output tokens per call (default 64000)")
    g.add_argument(
        "--max-tokens-field",
        default="max_tokens",
        help="openai provider: name of that field (some models need max_completion_tokens)",
    )
    g.add_argument("--effort", help="anthropic: effort level; gemini: thinking level")
    g.add_argument(
        "--service-tier",
        help="gemini: tier of every call, for example flex; stop if a call was not billed at it",
    )
    g.add_argument("--extra", metavar="JSON", help="more request fields, for example thinking settings")
    g.add_argument("--api-timeout", type=int, default=900, help="seconds to wait for an answer")
    g = ap.add_argument_group("limits")
    g.add_argument("--price-in", type=float, help="USD per million input tokens (0 for a free tier)")
    g.add_argument("--price-out", type=float, help="USD per million output tokens")
    g.add_argument(
        "--price-cached", type=float, help="USD per million cached input tokens (default: --price-in)"
    )
    g.add_argument(
        "--long-prompt",
        type=float,
        nargs=3,
        metavar=("TOKENS", "IN", "OUT"),
        help="price factors of calls with more input tokens than this, for example 200000 2 1.5",
    )
    g.add_argument("--retries", type=int, default=3, help="new tries after a busy or failed service (default 3)")
    g.add_argument(
        "--budget-usd",
        type=float,
        default=1.0,
        help="stop before a call that could bring the ledger total above this (default 1)",
    )
    g.add_argument("--max-calls", type=int, default=10, help="model calls in this invocation (default 10)")
    g.add_argument("--min-interval", type=float, default=10.0, help="seconds between calls (default 10)")
    g.add_argument(
        "--pause",
        action="store_true",
        help="wait after every failed call until a file named continue or stop appears in the output folder",
    )
    g.add_argument(
        "--max-credit-rate",
        type=float,
        help="stop if a call reports more credits_used per USD (at the given prices) than this",
    )
    g = ap.add_argument_group("simulation")
    g.add_argument(
        "--sim",
        choices=["xilinx", "quick"],
        default="xilinx",
        help="xilinx: Vitis HLS / Vivado; quick: C++ compiler / Icarus Verilog",
    )
    g.add_argument("--setup", default="", help="shell command that makes the tools available")
    g.add_argument("--threads", type=int, default=1, help="threads for Vivado (default 1)")
    g.add_argument("--sim-timeout", type=int, default=1800, help="seconds per tool run (default 1800)")
    g.add_argument("--sim-lock", metavar="FILE", help="lock file: one simulation at a time over several harnesses")
    g.add_argument("--cosim", action="store_true", help="HLS: also run C/RTL cosimulation")
    g.add_argument(
        "--hls-include", default=os.environ.get("HLS_INCLUDE", ""), help="quick HLS: folder with ap_int.h"
    )
    g.add_argument("--seed", type=int, default=1, help="seed of the random test vectors")
    g.add_argument("--keep", action="store_true", help="keep testbenches and tool projects")
    g = ap.add_argument_group("without a model")
    g.add_argument("--dry-run", action="store_true", help="only write the first prompt")
    g.add_argument("--check", metavar="DIR", help="simulate the files in this folder")
    g.add_argument(
        "--replay", metavar="ITEM", nargs="+", help="answer with these folders or saved answers, one per call"
    )
    ap.add_argument(
        "--no-ip-doc", action="store_true", help="RTL: do not attach the IP documentation excerpt"
    )
    ap.add_argument("--out", default=os.path.join(ROOT, "runs"), help="output folder (default runs/)")
    a = ap.parse_args(argv)
    if not (a.dry_run or a.check or a.replay):
        if not a.provider or not a.model:
            ap.error("give --provider and --model, or one of --dry-run, --check, --replay")
        if a.price_in is None or a.price_out is None:
            ap.error("give --price-in and --price-out, so that the budget can be kept")
    return a


def cost_usd(a, tokens_in, cached, tokens_out):
    """Cost of one call at the given prices."""
    fin, fout = 1.0, 1.0
    if a.long_prompt and tokens_in > a.long_prompt[0]:
        fin, fout = a.long_prompt[1:]
    price_cached = a.price_in if a.price_cached is None else a.price_cached
    return (((tokens_in - cached) * a.price_in + cached * price_cached) * fin + tokens_out * a.price_out * fout) / 1e6


@contextlib.contextmanager
def one_at_a_time(path):
    if not path:
        yield
        return
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def call_with_retries(llm, messages, retries):
    """One model call. Only rate limits, server errors and network errors are tried again."""
    for attempt in range(retries + 1):
        try:
            return llm.chat(messages), None
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, str(e)[:500])
            code = getattr(e, "code", None) or getattr(e, "status_code", None)
            timed_out = "timeout" in type(e).__name__.lower()  # possibly billed
            daily = code == 429 and re.search(r"per ?day", str(e), re.I)
            final = (
                timed_out or daily or (isinstance(code, int) and 400 <= code < 500 and code not in (408, 429))
            )
            if final or attempt == retries:
                return None, err
            wait = min(600, 60 * (attempt + 1))
            say("  call failed (%s); next try in %d s" % (err[:300], wait))
            time.sleep(wait)


def cut_off(text, stop):
    """True if the answer reached the output limit, or ends inside a code block."""
    fences = sum(bool(re.match(r"\s*(`{3,}|~{3,})", line)) for line in text.split("\n"))
    closed = re.search(r"\n\s*(`{3,}|~{3,})\s*$", text)  # ends with a closing fence whose opening one is missing
    return bool(re.search(r"max_tokens|length", str(stop), re.I)) or (fences % 2 == 1 and not closed)


def wait_for_user(top):
    """Return True when the file top/continue appears, False for top/stop. The file is removed."""
    say("PAUSED: create the file continue or stop in %s" % top)
    while True:
        for name in ("stop", "continue"):
            p = os.path.join(top, name)
            if os.path.exists(p):
                os.remove(p)
                say("found the file %s" % name)
                return name == "continue"
        time.sleep(5)


def main(argv=None):
    a = parse(argv)
    design = Design(a.design)
    a.target = a.target or list(design.targets)[-1]
    if a.target not in design.targets:
        raise SystemExit("Unknown target %s; the design has %s" % (a.target, ", ".join(design.targets)))
    modules = design.targets[a.target]
    given = {}
    if a.given:
        for m in modules[:-1]:
            have = [n for n in design.expected(a.flow, [m]) if os.path.exists(os.path.join(a.given, n))]
            if have and design.required(a.flow, [m])[0] in have:
                given[m] = {n: read(os.path.join(a.given, n)) for n in have}
    todo = [m for m in modules if m not in given]
    names, required = design.expected(a.flow, todo), design.required(a.flow, todo)
    opt = simulate.Options()
    opt.backend, opt.setup, opt.threads, opt.timeout, opt.cosim = (
        a.sim,
        a.setup,
        a.threads,
        a.sim_timeout,
        a.cosim,
    )
    opt.hls_include, opt.seed, opt.keep = a.hls_include, a.seed, a.keep

    if a.check:
        a.replay, a.runs, a.max_iters = [a.check], 1, 1
    offline = bool(a.replay)
    first = "" if a.check else design.first_prompt(a.flow, a.target, given, not a.no_ip_doc)
    label = "check" if a.check else "replay" if a.replay else a.model or "dry-run"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    base = "%s_%s_%s_%s" % (stamp, re.sub(r"[^A-Za-z0-9._-]", "-", label), a.flow, a.target)
    os.makedirs(a.out, exist_ok=True)
    top, n = os.path.join(a.out, base), 1
    while True:
        try:
            os.mkdir(top)
            break
        except FileExistsError:  # two started in the same second
            n += 1
            top = os.path.join(a.out, "%s_%d" % (base, n))
    write(os.path.join(top, "args.json"), json.dumps(vars(a), indent=1))
    say("output folder: %s" % top)
    if a.dry_run:
        write(os.path.join(top, "prompt.txt"), first)
        say("wrote prompt.txt: %d characters, about %d tokens" % (len(first), len(first) // 3))
        return 0

    llm = providers.Replay(a.replay, names) if offline else providers.PROVIDERS[a.provider](a)
    ledger = os.path.join(a.out, "ledger.jsonl")
    if not offline:
        say("spent so far: $%.4f of $%.2f" % (spent_usd(ledger), a.budget_usd))
    table = open(os.path.join(top, "results.csv"), "w", newline="")
    rows = csv.writer(table)
    head = ["run", "iter", "time", "api_seconds", "files", "missing", "passed"] + [
        "verdict_" + m for m in modules
    ]
    head += ["latency_" + m for m in modules] + [
        "sim_seconds",
        "input_tokens",
        "output_tokens",
        "stop",
        "usd",
        "cached_tokens",
    ]
    rows.writerow(head)

    earlier = {}
    if a.start_from:
        with open(os.path.join(a.start_from, "results.csv"), newline="") as f:
            earlier = {int(r["run"]): r for r in csv.DictReader(f) if r["iter"] == "1"}
        for run in range(1, a.runs + 1):
            old = os.path.join(a.start_from, "run_%02d" % run, "iter_01")
            if run not in earlier or read(os.path.join(old, "prompt.txt")) != first:
                raise SystemExit("--start-from: run %d is missing, or its first prompt differs" % run)

    calls, last, summary, stopped, t0 = 0, 0.0, [], None, time.time()
    for run in range(1, a.runs + 1):
        messages = [{"role": "user", "text": first}]
        files = {n: t for g in given.values() for n, t in g.items()}
        rec = dict(
            run=run,
            passed=False,
            iterations=[],
            input_tokens=0,
            output_tokens=0,
            api_seconds=0.0,
            sim_seconds=0.0,
            usd=0.0,
        )
        for it in range(1, (1 if a.feedback == "none" else a.max_iters) + 1):
            saved = earlier.get(run) if it == 1 else None
            if not saved and calls >= a.max_calls:
                stopped = "max_calls"
                break
            # Worst case of the next call: 2.5 characters per input token, nothing cached, all output tokens used.
            size = sum(len(m["text"]) for m in messages) / 2.5
            worst = 0.0 if offline or saved else cost_usd(a, size, 0, a.max_tokens)
            if worst and spent_usd(ledger) + worst > a.budget_usd:
                stopped = "budget"
                say("the next call could cost up to $%.4f, which would pass the budget" % worst)
                break
            if not offline and last and not saved:
                time.sleep(max(0.0, a.min_interval - (time.time() - last)))
            here = os.path.join(top, "run_%02d" % run, "iter_%02d" % it)
            os.makedirs(here)
            write(os.path.join(here, "prompt.txt"), messages[-1]["text"])
            say("run %d, iteration %d: %s" % (run, it, label))
            t1, when = time.time(), datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            old = os.path.join(a.start_from, "run_%02d" % run, "iter_01") if saved else ""
            if saved:
                say("  first answer and simulation from %s" % old)
                r, err = providers.saved_answer(read(os.path.join(old, "response.txt")), saved["stop"]), None
            else:
                r, err = call_with_retries(llm, messages, a.retries)
            last = time.time()
            if r is None:
                write(os.path.join(here, "api_error.txt"), err + "\n")
                say("  call failed: %s" % err[:300])
                stopped = "api_error"
                break
            calls += not saved
            paid = not offline and not saved
            usd = cost_usd(a, r["input_tokens"], r["cached_tokens"], r["output_tokens"]) if paid else 0.0
            if paid:
                entry = dict(time=stamp, model=label, flow=a.flow, target=a.target, run=run, iter=it)
                entry.update({k: r[k] for k in ("input_tokens", "cached_tokens", "output_tokens")}, usd=usd)
                with open(ledger, "a") as f:
                    f.write(json.dumps(entry) + "\n")
                write(os.path.join(here, "usage.json"), json.dumps(r["usage"], indent=1))
                say(
                    "  %.0f s, %d tokens in (%d cached), %d out, $%.4f, stop: %s"
                    % (last - t1, r["input_tokens"], r["cached_tokens"], r["output_tokens"], usd, r["stop"])
                )
            write(os.path.join(here, "response.txt"), r["text"])

            got, notes = extract.convert_doubles(extract.extract_files(r["text"], names))
            files.update(got)
            missing = [n for n in required if n not in files]
            log = "".join("[harness] %s\n" % n for n in notes)
            cut = cut_off(r["text"], r["stop"])
            if cut:
                log += "[harness] The response was cut off at the output token limit.\n"
                say("WARNING: the answer was cut off; complete files: %s" % (" ".join(sorted(got)) or "none"))
            if saved:
                res = {m: dict(verdict=saved["verdict_" + m], latency=saved["latency_" + m], seconds=0.0) for m in modules}
                log = read(os.path.join(old, "feedback.log"))
            elif missing:
                res = {
                    m: dict(
                        verdict="missing_file" if design.required(a.flow, [m])[0] in missing else "not_run",
                        latency="",
                        seconds=0.0,
                    )
                    for m in modules
                }
                log += "[harness] Missing files: %s. No simulation was run.\n" % ", ".join(missing)
            else:
                say("  simulating %s" % ", ".join(modules))
                with one_at_a_time(a.sim_lock):
                    res = simulate.simulate(
                        design, a.flow, dict(files), modules, os.path.join(here, "build"), opt
                    )
                for m, x in res.items():
                    write(os.path.join(here, "simulation_%s.log" % m), x["log"])
                log += simulate.feedback_log(res)
            log = simulate.anonymous(log)
            write(os.path.join(here, "feedback.log"), log)
            generated = {n: t for n, t in files.items() if n in names}
            extra = {c + ".log": checks.CHECKS[c](generated, design.specification(a.flow, todo)) for c in a.extra_log}
            for n, t in extra.items():
                write(os.path.join(here, n), t)
            passed = all(x["verdict"] == "pass" for x in res.values())
            for m, x in res.items():
                say("  %-12s %s%s" % (m, x["verdict"], ", latency " + x["latency"] if x["latency"] else ""))
            sim_s = sum(x["seconds"] for x in res.values())
            row = [run, it, when, "%.1f" % (last - t1), " ".join(sorted(got)), " ".join(missing), int(passed)]
            row += [res[m]["verdict"] for m in modules] + [res[m]["latency"] for m in modules]
            rows.writerow(
                row
                + ["%.1f" % sim_s, r["input_tokens"], r["output_tokens"], r["stop"], "%.5f" % usd, r["cached_tokens"]]
            )
            table.flush()
            rec["iterations"].append({m: x["verdict"] for m, x in res.items()})
            for k, v in (
                ("input_tokens", r["input_tokens"]),
                ("output_tokens", r["output_tokens"]),
                ("api_seconds", last - t1),
                ("sim_seconds", sim_s),
                ("usd", usd),
            ):
                rec[k] = round(rec[k] + v, 5)
            tier = str(r["usage"].get("service_tier")).lower() if isinstance(r["usage"], dict) else "none"
            if paid and a.service_tier and tier != a.service_tier:
                say("WARNING: billed at the tier %s, not %s. The real cost can be higher." % (tier, a.service_tier))
                stopped = "service_tier"
            if passed:
                rec["passed"] = True
                break
            if stopped:
                break
            credits = r["usage"].get("credits_used") if isinstance(r["usage"], dict) else None
            if a.max_credit_rate and credits and usd and credits / usd > a.max_credit_rate:
                say("credits per USD: %.0f, limit %.0f" % (credits / usd, a.max_credit_rate))
                stopped = "credit_rate"
                break
            if cut and not offline:
                stopped = "cut_off"  # a repeated call would most likely be cut off again
                break
            if a.pause and it < a.max_iters and a.feedback != "none" and not wait_for_user(top):
                stopped = "user"
                break
            messages.append({"role": "assistant", "text": r["text"]})
            messages.append(
                {"role": "user", "text": design.feedback_prompt(a.flow, a.feedback, log, todo[-1], extra)}
            )
        if rec["iterations"] or stopped == "api_error":
            summary.append(rec)
        if stopped:
            say("stopped: %s" % stopped)
            break
    table.close()
    out = dict(stopped=stopped, wall_seconds=round(time.time() - t0, 1), runs=summary)
    write(os.path.join(top, "summary.json"), json.dumps(out, indent=1))
    good = sum(r["passed"] for r in summary)
    say(
        "%d of %d runs passed -> %s"
        % (good, len(summary), "PASS" if summary and good == len(summary) else "FAIL")
    )
    return 0 if summary and good == len(summary) else 1


if __name__ == "__main__":
    sys.exit(main())
