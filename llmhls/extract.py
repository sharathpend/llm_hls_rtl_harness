"""Find the returned files in a model's answer."""

import re


def extract_files(text, names):
    """Match every closed fenced code block to one of the expected file names.

    The name is taken from the info string or the three lines before the block, else from a "File:" comment
    in its first two lines. A block without a closing fence (an answer that was cut off) is dropped. A bare
    "File: name" line inside the block is not code and is removed.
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
    return found
