#!/usr/bin/env bash
# Download AMD PG060 (Floating-Point Operator v7.1, December 16, 2020) and keep only the parts that
# the RTL prompt needs. The outputs are not committed (AMD document); run this once per machine.
#
# Kept (PDF page numbers):
#   4-5    IP facts, core overview
#   7-9    standards, rounding, NaNs, accuracy
#   11-16  port descriptions and operation details
#   17-19  floating-point and fixed-point number representation
#   22-30  clocking, resets, AXI4-Stream protocol, TDATA/TUSER packing
#   31-39  customizing the core and user parameters (the XCI parameter names)
# Dropped: performance and resources, accumulator, constraints, C model, test bench, appendices.
set -euo pipefail
cd "$(dirname "$0")"
URL=https://www.xilinx.com/support/documents/ip_documentation/floating_point/v7_1/pg060-floating-point.pdf
[ -f pg060.pdf ] || curl -sSL -A "Mozilla/5.0" -o pg060.pdf "$URL"
PAGES="4-5 7-9 11-16 17-19 22-30 31-39"
out=pg060_excerpt.txt
{
  echo "Excerpt of AMD PG060, Floating-Point Operator v7.1 LogiCORE IP Product Guide (December 16, 2020)."
  echo "Only the sections on interfaces, number formats, protocol and parameters are included."
  echo "PDF pages: $PAGES."
  for r in $PAGES; do
    pdftotext -q -f "${r%-*}" -l "${r#*-}" -layout pg060.pdf - | grep -vE 'Send Feedback|^ *PG060 December 16, 2020 +www.xilinx.com|^ *Floating-Point Operator v7.1 *$'
  done
} | sed -E "s/^ {1,8}//; s/ +$//" | cat -s > "$out"   # drop the common indent and trailing spaces, squeeze blank lines
echo "wrote $out ($(wc -w < "$out") words)"
