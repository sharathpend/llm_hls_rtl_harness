"""Find the returned files in a model's answer."""

import re
import struct

DOUBLE = re.compile(r"(?<![\w$.`])`?DOUBLE\s*\(([^()\n]*)\)")
NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def convert_doubles(files):
    """Replace DOUBLE(decimal number) in Verilog files by the 64-bit constant. Returns (files, messages).

    A backtick before DOUBLE, as in a Verilog macro, is accepted too.
    """
    out, messages = {}, []
    for name, text in files.items():
        if name.endswith(".v") and "DOUBLE" in text:
            lines = text.split("\n")
            for n, line in enumerate(lines):
                code, slashes, comment = line.partition("//")
                if re.match(r"\s*`define\s+DOUBLE\b", code):
                    code = ""
                    messages.append("%s:%d: the definition of DOUBLE was removed." % (name, n + 1))

                def value(m):
                    number = m.group(1).strip()
                    if not NUMBER.fullmatch(number):
                        return m.group(0)
                    return "64'h%016X" % struct.unpack(">Q", struct.pack(">d", float(number)))

                code = DOUBLE.sub(value, code)
                if re.search(r"(?<![\w$.])DOUBLE\s*\(", code):
                    messages.append("%s:%d: DOUBLE needs one decimal number in parentheses." % (name, n + 1))
                lines[n] = code + slashes + comment
            text = "\n".join(lines)
        out[name] = text
    return out, messages


def extract_files(text, names):
    """Match every closed fenced code block to one of the expected file names.

    The name is taken from the info string or the three lines before the block, else from a "File:" comment
    in its first two lines. A block without a closing fence (an answer that was cut off) is dropped. A bare
    "File: name" line inside the block is not code and is removed. If no file is found this way, the answer is split
    at its "File: name" lines (see split_at_names).
    """

    def named(txt):
        hits = [
            (m.start(), n)
            for n in names
            for m in re.finditer(r"(?<![\w.])" + re.escape(n) + r"(?![\w.])", txt)
        ]
        return max(hits)[1] if hits else None  # the name closest to the block

    found, lines, i = {}, text.split("\n"), 0
    while i < len(lines):
        m = re.match(r"^\s*(`{3,}|~{3,})(.*)$", lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].strip().startswith(m.group(1)):
            j += 1
        if j >= len(lines):
            break
        body = lines[i + 1 : j]
        inside = re.search(r"[Ff]ile(?:name)?\s*:\s*(\S+)", "\n".join(body[:2]))
        name = named(m.group(2)) or (named(inside.group(1)) if inside else None)
        name = name or named("\n".join(lines[max(0, i - 3) : i]))
        if body and re.match(r"^\s*File(?:name)?\s*:\s*\S+\s*$", body[0]):
            body = body[1:]
        if name and "".join(body).strip():
            found[name] = "\n".join(body).rstrip() + "\n"
        i = j + 1
    return found or split_at_names(lines, names)


def split_at_names(lines, names):
    """Files of an answer without code blocks: each starts after a line "File: name". The text up to the last
    endmodule, #endif or closing brace is kept, and a file without such an end is dropped."""
    parts, name = {}, None
    for line in lines:
        m = re.match(r"^[\s#*]*File(?:name)?\s*:\s*[`*]*([\w.]+)[`*]*\s*$", line)
        if m:
            name = m.group(1) if m.group(1) in names else None
            if name:
                parts[name] = []
        elif name:
            parts[name].append(line)
    found = {}
    for name, body in parts.items():
        end = r"\s*endmodule\b" if name.endswith(".v") else r"(\}|\s*#endif\b)"
        last = max((i for i, line in enumerate(body) if re.match(end, line)), default=None)
        rest = [] if last is None else [l for l in body[last + 1 :] if l.strip()]
        if last is not None and not any(re.match(r"\s*module\b", l) for l in rest):
            found[name] = "\n".join(l for l in body[: last + 1] if not l.lstrip().startswith("```")).strip() + "\n"
    return found
