# Files with another origin

- `designs/falcon_samplerz/reference_c/`: excerpts of the Falcon reference implementation, Copyright (c) 2017-2019
  Falcon Project, MIT license. Every file keeps the original notice.
- `designs/falcon_samplerz/algorithms/`: Algorithms 12 to 15 and their constants, written in LaTeX after the FALCON
  specification v1.2. `kat/falcon_table_3_2.csv` holds the test vectors of its Table 3.2. The specification is
  available at https://falcon-sign.info/.
- `designs/falcon_samplerz/ip/*.xci`: configuration files of the AMD Floating-Point Operator v7.1, written by Vivado
  2023.2. The IP core itself is part of Vivado and is not included.
- `designs/mlkem_ntt/algorithms/`: Algorithms 9 and 10, notation and constants, written in LaTeX after FIPS 203 (NIST).
  The reference C code of that design was written for this repository.
- AMD PG060 (the guide of that IP core) and the `ap_int.h` headers of Vitis HLS are not included.
