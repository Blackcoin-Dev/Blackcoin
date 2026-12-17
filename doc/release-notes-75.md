### Reproducing the ML-DSA-44 test header on Windows

Luiz Pereira ([eubastosdev](https://github.com/eubastosdev)) fixed a difference
in the way Python wrote the startup test header on Windows. In text mode,
Python added a carriage return to each of 154 lines. The resulting 14,182-byte
file failed the source check.

The generator now writes the 14,028-byte header with LF line endings. Git
preserves LF for the generator and the header even on checkouts with
`core.autocrlf=true`. The header matches the one in the 30.1.7 release.
The change affects the tools used to reproduce the test data. It leaves
the signature verification code and consensus rules unchanged.

See [Luiz's original commits](https://github.com/Blackcoin-Dev/Blackcoin/pull/68/commits),
the [signed integration](https://github.com/Blackcoin-Dev/Blackcoin/pull/75)
and the [instructions for reproducing the header](review-mldsa44-fixtures.md#reproduce-the-header).
