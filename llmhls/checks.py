"""Extra logs about the generated code, for --extra-log.

Every check is a function that gets the generated files as {file name: text} and the text of the attached
specification, and returns the text of its log. To add one, write the function and enter it in CHECKS. A log may
say that something looks wrong, but it must not print the expected value.
"""

import re
import struct
from fractions import Fraction


def without_comments(text):
    """Blank out comments and keep the line numbers."""
    blank = lambda m: m.group(0) if m.group(0)[0] == '"' else re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', blank, text, flags=re.S)


VERILOG = re.compile(r"(?<![\w'])(\d+)?\s*'[sS]?([hHdD])\s*([0-9a-fA-F_]+)\b|(?<![\w'.])(\d[\d_]*)(?![\w'.])")
CPP_TEXT = re.compile(r'"\s*(0[xX])?([0-9a-fA-F]+)\s*"(?:\s*,\s*(10|16)\b)?')
CPP_NUMBER = re.compile(r"(?<![\w.\"])(?:0[xX]([0-9a-fA-F']+)|(\d[\d']*))[uUlL]*(?![\w.\"])")


def literals(name, line):
    """Yield (literal, value, is_hex, width or None) for the integer literals of one line."""
    if name.endswith(".v"):
        for m in VERILOG.finditer(line):
            if m.group(4):
                yield m.group(0), int(m.group(4).replace("_", "")), False, None
            else:
                is_hex = m.group(2) in "hH"
                digits = m.group(3).replace("_", "")
                if digits and (is_hex or digits.isdigit()):
                    width = int(m.group(1)) if m.group(1) else None
                    yield m.group(0), int(digits, 16 if is_hex else 10), is_hex, width
        return
    for m in CPP_TEXT.finditer(line):
        is_hex = bool(m.group(1)) or m.group(3) == "16"
        if is_hex or (m.group(2).isdigit() and m.group(3) == "10"):
            yield m.group(0), int(m.group(2), 16 if is_hex else 10), is_hex, None
    for m in CPP_NUMBER.finditer(re.sub(r'"[^"]*"', '""', line)):
        digits = (m.group(1) or m.group(2)).replace("'", "")
        yield m.group(0), int(digits, 16 if m.group(1) else 10), bool(m.group(1)), 64


NEAR = Fraction(1, 100)  # relative distance up to which a value counts as close
NOTE = " -> close to a number in the attached specification, but not equal to it"
ABSENT = " -> does not appear in the attached specification"
NUMBER = re.compile(r"(?<![\w.])(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")


def numbers(spec):
    """The numbers of the specification as (value, half a unit of the last digit)."""
    out = set()
    for text in NUMBER.findall(re.sub(r"(?<=\d)\\,(?=\d)", "", spec)):
        if text[:2] in ("0x", "0X"):
            out.add((Fraction(int(text, 16)), Fraction(0)))
            continue
        mantissa, _, exponent = text.lower().partition("e")
        places = len(mantissa.partition(".")[2])
        long = len(mantissa.replace(".", "").lstrip("0")) >= 9  # a short number is not a rounded long one
        half = Fraction(1, 2) * Fraction(10) ** (int(exponent or 0) - places) if places and long else Fraction(0)
        out.add((Fraction(text), half))
    return out


def near_miss(value, refs):
    """True if value is close to a number of the specification and equal to none."""
    v, close = Fraction(value), False
    for ref, half in refs:
        if v == ref or abs(v - ref) <= half or (isinstance(value, float) and value == float(ref)):
            return False
        close = close or abs(v - ref) <= NEAR * abs(ref)
    return close


def constants(files, spec=""):
    """All integer literals above 32 bits in the other base, and 64-bit hexadecimal ones also as a double, with a
    note at values that are close to a number of the specification but not equal to it, and at integers that are not
    in the specification."""
    refs = numbers(spec)
    out = [
        "Long constants in the generated files, converted by the harness with Python and compared with the numbers",
        "in the attached specification.",
    ]
    for name in sorted(files):
        for n, line in enumerate(without_comments(files[name]).split("\n"), 1):
            for text, value, is_hex, width in literals(name, line):
                if value < 1 << 32:
                    continue
                s, number = "%s:%d: %s = %s" % (name, n, text, value if is_hex else "0x%X" % value), value
                if is_hex and value < 1 << 64:
                    d = struct.unpack(">d", value.to_bytes(8, "big"))[0]
                    if 1e-30 < abs(d) < 1e30:
                        s, number = s + ", as an IEEE 754 double %r" % d, d
                if width and value >> width:
                    s += ", does not fit in %d bits" % width
                # number is the double if the literal looks like one. As an integer it may still be right.
                if refs and all(value != ref for ref, _ in refs):
                    if near_miss(number, refs):
                        s += NOTE
                    elif isinstance(number, int) and value & (value + 1) and value & (value - 1):
                        s += ABSENT  # not for 2^n and 2^n - 1, which are masks and scale factors
                out.append(s)
    return "\n".join(out if len(out) > 2 else out + ["none found"]) + "\n"


CHECKS = {"constants": constants}
