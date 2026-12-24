"""A design: its modules, targets, prompts and test vectors (designs/<name>/design.json)."""

import importlib.util
import json
import os

EXT = {"hls": ".cpp", "rtl": ".v"}


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class Design:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.d = json.loads(read(os.path.join(self.path, "design.json")))
        self.modules, self.targets = self.d["modules"], self.d["targets"]
        spec = importlib.util.spec_from_file_location("design_model", os.path.join(self.path, "model.py"))
        self.model = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.model)

    def file(self, *parts):
        return os.path.join(self.path, *parts)

    def prompt_file(self, name):
        return read(self.file("prompts", name)).strip()

    def vectors(self, module, seed):
        return self.model.vectors(module, seed)

    # ------------------------------------------------------------- files
    @staticmethod
    def required(flow, modules):
        return [m + EXT[flow] for m in modules]

    @staticmethod
    def expected(flow, modules):
        """File names the model may return."""
        return [m + e for m in modules for e in ([".cpp", ".h"] if flow == "hls" else [".v"])]

    def headers(self, modules):
        """The given headers, used when the model does not return its own."""
        return {m + ".h": read(self.file("headers", m + ".h")) for m in modules}

    # ----------------------------------------------------------- prompts
    def signature(self, flow, m):
        if flow == "hls":
            h = [l for l in read(self.file("headers", m + ".h")).splitlines() if l and l[0] not in "#"]
            return "%s (%s.cpp, %s.h) - Function prototype: %s" % (m, m, m, " ".join(" ".join(h).split()))
        s = self.modules[m]
        port = lambda p: p["name"] + (" [%d:0]" % (p["width"] - 1) if p["width"] > 1 else "")
        notes = lambda p: port(p) + (
            " (IEEE 754 double)" if p["c"] == "double" else " (signed)" if p.get("signed") else ""
        )
        ins, outs = [notes(p) for p in s["inputs"]], [notes(p) for p in s["outputs"]]
        for q in s.get("memories", []):
            a, w = (q["depth"] - 1).bit_length() - 1, q["width"] - 1
            for x in "ab":
                ins.append("%s_rdata_%s [%d:0]" % (q["name"], x, w))
                outs += ["%s_addr_%s [%d:0]" % (q["name"], x, a), "%s_we_%s" % (q["name"], x)]
                outs.append("%s_wdata_%s [%d:0]" % (q["name"], x, w))
        return "%s (%s.v) - Inputs: %s. Outputs: %s." % (
            m, m, ", ".join(["clk", "rst_n", "start"] + ins), ", ".join(["done"] + outs),
        )  # fmt: skip

    def attached(self, flow, todo):
        """The files that go with the first prompt, without the headers."""
        files = list(self.d["reference_code"][todo[-1]]) + list(self.d["attach_always"])
        for m in todo:
            files += [a for a in self.modules[m]["attach"][flow] if a not in files]
        return files

    def specification(self, flow, todo):
        """Text of the attached algorithms and reference code, without the IP files."""
        return "\n".join(read(self.file(f)) for f in self.attached(flow, todo) if not f.startswith("ip/"))

    def first_prompt(self, flow, target, given=(), ip_doc=True):
        todo = [m for m in self.targets[target] if m not in given]
        t = self.prompt_file("level1_%s.txt" % flow)
        text = ""
        if given:
            text = "These are already done. Do not return them. They are attached, and you can call or instantiate them:\n"
            text += "\n".join(self.signature(flow, m) for m in self.targets[target] if m in given)
        notes = [self.prompt_file("notes_%s_%s.txt" % (flow, m)) for m in todo]
        uses_fp = flow == "rtl" and any(
            a.endswith(".xci") for m in todo for a in self.modules[m]["attach"]["rtl"]
        )
        if uses_fp:
            notes.insert(0, self.prompt_file("notes_rtl_fp.txt"))
        for key, val in (
            ("modules", "\n".join(self.signature(flow, m) for m in todo)),
            ("given", text),
            ("notes", "\n".join(notes)),
            ("example", todo[-1]),
        ):
            t = t.replace("{{%s}}\n" % key, val + "\n" if val else "").replace("{{%s}}" % key, val)
        files = self.attached(flow, todo)
        if flow == "hls":
            files += ["headers/%s.h" % m for m in self.targets[target]]
        parts = [t]
        for rel in files:
            p = self.file(rel)
            if rel.endswith("pg060_excerpt.txt"):
                if not ip_doc:
                    continue
                if not os.path.exists(p):
                    raise SystemExit(
                        "The IP documentation %s is missing. Run ip/make_pg060_excerpt.sh in the design folder once "
                        "(it downloads the document from AMD), or use --no-ip-doc." % p
                    )
            parts.append("=== Attached file: %s ===\n%s" % (os.path.basename(rel), read(p).rstrip()))
        for name, body in sorted(given.items() if isinstance(given, dict) else []):
            for f, code in sorted(body.items()):
                if not f.endswith(".h"):
                    parts.append("=== Attached file: %s ===\n%s" % (f, code.rstrip()))
        return "\n\n".join(parts) + "\n"

    def feedback_prompt(self, flow, mode, log, example, extra=()):
        head = self.prompt_file(("level2_%s.txt" if mode == "level2" else "log_only_%s.txt") % flow)
        fmt = self.prompt_file("return_format_%s.txt" % flow).replace("{{example}}", example)
        text = "%s\n\n%s\n\n=== Attached file: simulation.log ===\n%s\n" % (head, fmt, log)
        for name, body in dict(extra).items():
            text += "\n=== Attached file: %s ===\n%s" % (name, body)
        return text
