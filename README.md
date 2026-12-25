# LLM Harness for HLS and RTL Generation

This harness uses Large Language Models (LLMs) to generate hardware designs from an algorithm specification. It
supports High-Level Synthesis (HLS) C++ for AMD Vitis HLS and Verilog RTL for AMD Vivado. A two-level prompting
strategy drives an automated loop: the LLM generates a design, the harness simulates it, and the errors go back to
the LLM.

Two designs are included:

- **FALCON SamplerZ** (default): the discrete Gaussian sampler of [FALCON (FN-DSA)](https://falcon-sign.info/), with
  its submodules BaseSampler, ApproxExp, and BerExp.
- **ML-KEM NTT**: the number-theoretic transforms of [ML-KEM (FIPS 203)](https://csrc.nist.gov/pubs/fips/203/final).

The repository contains the complete prompts, the testbench generators, the test vectors, and support for the
Anthropic, Google Gemini, and OpenAI-compatible APIs. Other designs can be added (see [Add a design](#add-a-design)).

## Quick start
These steps need only Python. They make no LLM call.

    git clone https://github.com/sharathpend/llm_hls_rtl_harness.git
    cd llm_hls_rtl_harness
    python3 run_harness.py --flow rtl --target SamplerZ --dry-run --no-ip-doc

The last command writes the Level-1 prompt with its attached files to a new folder under `runs/`. The option
`--no-ip-doc` leaves out the AMD floating-point guide. See [Requirements](#requirements) and [Use](#use) to simulate
designs and to run with a model.

## How it works
1. The **Level-1 prompt** describes the task: the algorithm, the reference C code, the module interfaces and
   algorithm-specific advice.
2. The harness extracts the files from the answer and simulates every module with its own testbench.
3. If a module fails, the **Level-2 prompt** goes back with the simulation log. It lists common pitfalls of HLS or
   RTL designs and is not specific to one algorithm.
4. Steps 2 and 3 repeat until every module passes or a limit is reached.

The model never sees a testbench. It sees the log, which shows failing inputs, expected outputs and expected
intermediate values. The harness replaces the home folder, the user name and the computer name in this log. The files
`simulation_<module>.log` stay as the tools wrote them, so check them before you share a run folder.

## Designs
`designs/falcon_samplerz` is the default design. It has four modules. Each target generates a module and everything below it:

| Target | Modules generated |
|---|---|
| `BaseSampler` | BaseSampler |
| `ApproxExp` | ApproxExp |
| `BerExp` | ApproxExp, BerExp |
| `SamplerZ` (default) | BaseSampler, ApproxExp, BerExp, SamplerZ |

One call of SamplerZ is one trial of the rejection loop. All random bits are inputs, so every output is
reproducible. The RTL designs use five AMD floating-point IP cores (`ip/*.xci`, 5 cycles each).

`designs/mlkem_ntt` (`--design designs/mlkem_ntt`) has the transforms of ML-KEM, Algorithms 9 and 10 of FIPS 203:

| Target | Modules generated |
|---|---|
| `ModMul` | ModMul |
| `Butterfly` | ModMul, Butterfly |
| `NTT` | ModMul, Butterfly, NTT |
| `NTT_INTT` (default) | ModMul, Butterfly, NTT, INTT |

The polynomial is an array in HLS and an external dual-port RAM in RTL. The transforms work in place. The Level-2
prompts are the same files as those of SamplerZ. This design uses no IP cores and needs no PG060.

## Prompts
The complete prompts are text files in `designs/falcon_samplerz/prompts`:

| File | Contents |
|---|---|
| `level1_hls.txt`, `level1_rtl.txt` | Level-1 prompts |
| `notes_*.txt` | algorithm-specific and interface notes, inserted into the Level-1 prompt for the requested modules |
| `level2_hls.txt`, `level2_rtl.txt` | Level-2 prompts |
| `log_only_hls.txt`, `log_only_rtl.txt` | the prompt of `--feedback log`, which only attaches the log |
| `return_format_*.txt` | how the model returns its files |

`--dry-run` writes the assembled Level-1 prompt with all attached files.

## Requirements
- Python 3.9 or later. Only the `anthropic` and `gemini` providers need a package (`pip install anthropic` or
  `pip install google-genai`).
- Vitis HLS and Vivado 2023.2 for the real check (`--sim xilinx`, the default).
- For the quick check (`--sim quick`): Icarus Verilog for RTL, or g++ and the `ap_int.h` headers for HLS. The AMD
  headers do not compile with the default C++ library of macOS, so use Linux for quick HLS checks.
- For RTL prompts: run `designs/falcon_samplerz/ip/make_pg060_excerpt.sh` once. It downloads the AMD
  floating-point operator guide (PG060), which is not redistributed here, and needs `pdftotext`. Or use
  `--no-ip-doc`.

## Use
Look at a prompt. This makes no call and needs no tools:

    python3 run_harness.py --flow rtl --target SamplerZ --dry-run --no-ip-doc

Test your own files, without a model:

    python3 run_harness.py --flow rtl --target BerExp --check my_design/ --sim quick

Run with a model. Keys are read from the environment only (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`,
or the variable named by `--key-env`):

    python3 run_harness.py --flow hls --target SamplerZ --provider anthropic --model MODEL \
        --price-in USD --price-out USD --budget-usd 5 --setup "module load xilinx/2023.2"

    python3 run_harness.py --flow rtl --target BerExp --provider openai --base-url https://HOST/v1 --model MODEL \
        --price-in USD --price-out USD --budget-usd 5

`--provider openai` works with services that offer an OpenAI-compatible chat completions endpoint.

Useful options (`--help` lists all):

| Option | Meaning |
|---|---|
| `--feedback level2\|log\|none` | Level-2 prompt and log, log only, or a single call |
| `--extra-log constants` | after a failure, also attach `constants.log` (see below) |
| `--start-from DIR` | use the first answers of an earlier invocation again, to compare kinds of feedback |
| `--runs`, `--max-iters` | independent runs, and model calls per run |
| `--given DIR` | finished submodules: attached to the prompt, not generated again |
| `--budget-usd`, `--max-calls`, `--min-interval` | limits on cost, calls and rate |
| `--pause` | after every failed call, wait for a file `continue` or `stop` in the output folder |
| `--max-credit-rate` | stop if the provider reports more credits per USD than this |
| `--price-cached`, `--long-prompt` | prices of cached input tokens and of long prompts |
| `--effort`, `--service-tier` | thinking or effort level; Gemini tier, for example `flex` |
| `--retries`, `--sim-lock` | new tries when the service is busy; one simulation at a time over several harnesses |
| `--extra JSON` | more request fields, for example thinking settings |
| `--seed` | seed of the random test vectors |
| `--cosim` | HLS: also run C/RTL cosimulation |

**Extra logs.** `--extra-log` adds logs about the generated code as separate files next to the simulation log. The
prompts stay the same. `constants` lists every integer constant above 32 bits in the other base, and 64-bit
hexadecimal constants also as an IEEE 754 double. It adds a note if a value is close to a number in the attached
specification but not equal to it, or if an integer does not appear there. It never prints the expected value. A note
is a hint, not a verdict: a design can derive its own constants. To add a log, write a function in
`llmhls/checks.py` and enter it in `CHECKS`.

**Compare kinds of feedback.** Generate the first designs once, and repair the same designs with each kind of
feedback. Add the provider, model, price, budget and simulation options to every command:

    python3 run_harness.py --flow rtl --target SamplerZ --runs 10 --max-calls 10 --feedback none
    python3 run_harness.py --flow rtl --target SamplerZ --runs 10 --max-iters 4 --max-calls 40 \
        --feedback log --start-from runs/FIRST
    python3 run_harness.py --flow rtl --target SamplerZ --runs 10 --max-iters 4 --max-calls 40 \
        --feedback level2 --extra-log constants --start-from runs/FIRST

`runs/FIRST` is the output folder of the first command. The first answer counts as one of the four iterations. A
design that already passed needs no further call.

**Double constants in Verilog.** The Level-2 RTL prompt tells the model to write a double as `DOUBLE(0.1)`. The
harness replaces it with the 64-bit hexadecimal constant before the simulation, so the files in `build/` are plain
Verilog. The model still chooses the value.

**Cost.** Prices are given per million tokens. Before each call, the harness adds the worst case (all output tokens
used) to the total in `runs/ledger.jsonl` and stops if that passes the budget. The prices are your input, and
providers may count tokens differently, so also set a limit in the provider's console. A call that times out is
not sent again, because it may have been billed. An answer that was cut off ends the invocation.

**Generated code runs on your machine.** C simulation compiles and runs code written by a model. Use a machine or
an account where that is acceptable.

## Output
Every invocation writes a folder under `runs/`:

- `run_NN/iter_NN/`: `prompt.txt`, `response.txt`, `usage.json`, one `simulation_<module>.log` per module,
  `feedback.log` and the generated files in `build/`
- `results.csv`: one line per model call, with the verdict and latency of every module, tokens, cost and time
- `summary.json`: result and totals of every run

Verdicts:

| Verdict | Meaning |
|---|---|
| `pass` | every vector is correct and every rule below holds |
| `missing_file`, `not_run` | a file is missing in the answer, so nothing was simulated |
| `compile_error`, `elab_error`, `synth_error`, `cosim_error` | that tool step failed |
| `crash` | the simulation ended without a result |
| `timeout` | no `done` within 5,000 cycles |
| `x_output` | an output has X or Z bits |
| `wrong_output` | an output is wrong |
| `state_between_calls` | HLS: the same input gives another output in another order |
| `protocol_error` | RTL: `done` is high at a wrong time, for more than one cycle, or after a reset |
| `latency_not_constant` | the latency depends on the data |
| `tool_timeout`, `tool_error` | the tool was stopped after `--sim-timeout`, or did not start |

A module is simulated with the generated modules below it, so an error in ApproxExp also shows up in BerExp.

## Test vectors
`designs/falcon_samplerz/model.py` holds the golden model and writes the vectors. The fixed part is the same for
every seed. The random part depends on `--seed`.

| Module | Vectors | Contents |
|---|---|---|
| BaseSampler | 217 | below, at and above each of the 18 table entries, known answers, edge values, random values for every output |
| ApproxExp | 162 | known answers, both ends of the input ranges, very small x, random. Tolerance 2^12 (outputs are scaled by 2^63) |
| BerExp | about 260 | byte pairs on both sides of the threshold z, thresholds just beside a boundary, large s, the limit s = 63, both ends |
| SamplerZ | 375 | known answers, the same threshold tests, z0 from 0 to 18, both values of b, negative, integer and large mu, sigma_min of both parameter sets |

- BerExp returns one bit, so a random test says little: a design with a wrong range reduction can still pass most
  random vectors. The threshold vectors fix the top 16 bits of z. The boundary vectors also fail designs that
  compute with single precision.
- ApproxExp has a tolerance because the reference C code and the specification differ in the last bits. The largest
  difference measured in 200,000 random inputs was 1,618.
- RTL testbenches start most calls right after the previous one and pause before others. They change the inputs
  between calls, reset the design during a call, and check that `done` is high for one cycle.
- HLS testbenches run all vectors twice, in opposite orders.
- Latency must be constant. BerExp and SamplerZ may vary by 2 cycles, because the second random byte matters only
  if the first one is equal.

This is a functional check. It does not show that a design is free of side channels.

ML-KEM (`designs/mlkem_ntt/model.py`): ModMul has 522 vectors, with large products just beside a multiple of q.
Butterfly has 1,060, with sums and differences just beside 0 and q. NTT and INTT have 60 polynomials each: constant,
single coefficient, structured, small, and random. The RAM model returns X if both ports use an address that one of
them writes, and the write enables must be low while no call is running.

## Quick check
`--sim quick` uses `ip/fp_ip_models.v`, simple models of the five IP cores, instead of the real ones. It runs no
synthesis, and it reports no latency for HLS. Use it for a first look, and `--sim xilinx` for results.

## Tests
No test calls a model:

    python3 tests/test_model.py       # golden model against Table 3.2 of the specification and the reference C code
    python3 tests/test_fairness.py    # correct designs with another order of operations are not rejected
    python3 tests/test_harness.py     # known-good designs, designs with one bug each, and the main loop
    python3 tests/test_harness.py --hls-include DIR    # also HLS; DIR has ap_int.h
    python3 tests/test_harness.py --sim xilinx         # the same designs with Vitis HLS and Vivado (slow)
    python3 tests/test_mlkem.py       # the ML-KEM design: golden model, known-good designs, designs with one bug each
    python3 tests/test_gemini.py      # Gemini provider against a local fake server; needs google-genai

The designs in `tests/good` exist only for these tests. The RTL ones for ApproxExp, BerExp and SamplerZ are
behavioral and cannot be synthesized.

## Add a design
Copy the structure of `designs/falcon_samplerz`:

- `design.json`: modules with ports, hierarchy, allowed latency spread and attached files, and the targets
- `model.py`: a function `vectors(module, seed)` that returns the inputs and expected outputs
- `prompts/`: the Level-1 prompts and the notes of each module. The Level-2 prompts can stay as they are.
- `memories` in `design.json`: arrays that a module reads and writes in place (see `designs/mlkem_ntt`)
- `headers/`, `algorithms/`, `reference_c/`, `ip/`: files that are attached to the prompts

RTL modules use the ports `clk`, `rst_n`, `start` and `done`, plus the inputs and outputs of `design.json`.

## License
MIT, see `LICENSE`. Files with another origin are listed in `THIRD_PARTY.md`.

## Acknowledgment
This work is supported in part by the National Science Foundation (NSF) Award No. 2350142 and Deutsche
Forschungsgemeinschaft (DFG) Award No. 543352068.
