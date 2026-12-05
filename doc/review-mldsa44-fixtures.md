# Review the ML-DSA-44 startup fixtures

This check uses public test data. You need Python 3, curl and a checkout of Blackcoin-Dev Core v30.1.7. The second step also requires an OpenSSL build with ML-DSA-44 support. A node build, wallet and network connection to any blockchain are unnecessary.

## Reproduce the header

From the repository root, run the following commands in a POSIX shell. The generator checks the SHA-256 of the downloaded Wycheproof file before reading it.

```sh
work=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/C2SP/wycheproof/6d7cccd0fcb1917368579adeeac10fe802f1b521/testvectors_v1/mldsa_44_verify_test.json -o "$work/vectors.json" &&
python3 contrib/devtools/gen-mldsa44-kat.py "$work/vectors.json" "$work/mldsa_kat.h" &&
cmp src/crypto/mldsa_kat.h "$work/mldsa_kat.h"
```

A successful comparison prints nothing and exits with status 0. The v30.1.7 generated header has SHA-256 `db85df52775e4a6e53b918e9202c6c551eed53248a6539002c7d510fb47c7028`.

## Check the two verdicts with OpenSSL

Continue in the same shell after the header comparison succeeds. Extract the public key and the two messages and signatures into the temporary directory.

```sh
python3 - "$work" <<'PY'
import json
import sys
from pathlib import Path

work = Path(sys.argv[1])
group = json.loads((work / "vectors.json").read_text())["testGroups"][0]
(work / "key.der").write_bytes(bytes.fromhex(group["publicKeyDer"]))
cases = {case["tcId"]: case for case in group["tests"]}
for case_id in (20, 15):
    for field in ("msg", "sig"):
        (work / f"{case_id}.{field}").write_bytes(bytes.fromhex(cases[case_id][field]))
PY
openssl version
for id in 20 15; do
    openssl pkeyutl -verify -rawin -pubin -keyform DER -inkey "$work/key.der" \
        -in "$work/$id.msg" -sigfile "$work/$id.sig"
    echo "case $id verification exit status $?"
done
```

Case 20 should verify with status 0. Case 15 has a noncanonical hint encoding and should report a signature verification failure. A missing provider, unreadable key or unsupported algorithm is a setup error. Check the positive case first and retain the diagnostic for case 15.

Report the source revision (`git rev-parse HEAD`), OS and architecture, Python and OpenSSL versions, header comparison and both verdicts. These checks cover fixture generation and offline verification. Core's runtime path can be reviewed separately in [src/crypto/mldsa.cpp](../src/crypto/mldsa.cpp).
