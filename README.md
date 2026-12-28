# Blackcoin, Quantum Quasar (Protocol V4)

> **30.1.8 development branch.** This branch is for review. Version files still
> identify 30.1.7, so include the output of `git rev-parse HEAD` in test reports.
> For a released build, use the [30.1.7 downloads](https://projectblackcoin.org/releases/v30.1.7).
>
> [Luiz Pereira's Windows fix](doc/release-notes-75.md) gives new contributors
> a place to start. [Check the generated file on Windows](https://github.com/Blackcoin-Dev/Blackcoin/issues/65)
> or [write an offline Python test](https://github.com/Blackcoin-Dev/Blackcoin/issues/74).
> Neither task needs a wallet. See the [30.1.8 milestone](https://github.com/Blackcoin-Dev/Blackcoin/milestone/1)
> for wallet tests and [CONTRIBUTING.md](CONTRIBUTING.md#outside-authors-and-maintainer-integration)
> for submitting a patch under your own name.

**Project website and current release status:** [projectblackcoin.org](https://projectblackcoin.org/)

Blackcoin (BLK) [launched in 2014](https://projectblackcoin.org/about).
Since block 10,001, Blackcoin has required proof of stake to produce a block.
**Quantum Quasar (Protocol V4)** adds ML-DSA-44 (FIPS 204) signature verification
for specified witness paths, a scheduled migration from legacy elliptic-curve
outputs, and reward and liveness rules for staking and mining.

> **Before sending BLK**, [check your node's branch](TRANSITION_GUIDE.md#legacy-blackcoin-operators).
> Quantum Quasar and Blackcoin More record different blocks at height 6,131,636.
> Ask the receiving service which branch it credits.

> **New here?** Read the Quantum Quasar White Paper
> ([PDF](doc/whitepaper-quantum-quasar.pdf) / [Markdown](doc/whitepaper-quantum-quasar.md))
> for the v30.1.1 protocol overview, worked examples, and listed consensus constants.
> Legacy operators should read the [Transition Guide](TRANSITION_GUIDE.md)
> before upgrading. See the [Changelog](CHANGELOG.md) for what shipped in each release.

**Contribute to Core.** [Choose a first issue](https://github.com/Blackcoin-Dev/Blackcoin/contribute)
or [join a wallet review](https://github.com/Blackcoin-Dev/Blackcoin/discussions/67).
We [keep your original commits](CONTRIBUTING.md#outside-authors-and-maintainer-integration),
as we did for [Luiz Pereira's Windows fix](https://github.com/Blackcoin-Dev/Blackcoin/pull/75).

## Protocol V4 components

- **ML-DSA-44 witness paths.** ML-DSA-44 (FIPS 204) via liboqs as the
  consensus-verified spending path for quantum migration (witness v16) and
  quantum cold-staking (v14). Witness v15 is frozen and reserved for a future EUTXO
  design, but v30.1.1 provides no supported v15 funding or spending workflow
  because it has no quantum ownership authorization. Consensus rejects v15
  funding and spending from Migration onward.
- **Wallet-guided legacy migration.** Gold Rush is followed by a scheduled
  **18-month** Migration phase in which holders can move eligible legacy
  elliptic-curve coins to ML-DSA-protected witness-v16 outputs with
  `migratetoquantum`, subject to wallet, key-backup, fee, and confirmation
  conditions. Legacy coins remain spendable during Gold Rush, but ordinary
  quantum funding does not activate until Migration. Final Lockout then closes
  the legacy spending path.
- **The Gold Rush.** A 180-day bonus-emission epoch (up to 51,437,700 BLK) paid
  through eligible staking solves and valid mining claims, split 50/50 between
  native PoS and an Argon2id PoW lane with a 1 MiB memory parameter.
- **Liveness demurrage.** Demurrage activates automatically at the first Final
  block. Eligible quantum coins that then remain inactive for more than six
  months slowly decay. Decayed principal is permanently burned when spent and
  is never paid to a miner, staker, treasury, or reward pool. A timely
  direct/tiered-v16 liveness attestation, ordinary spend, or successful cold-stake
  refresh keeps the applicable activity clock current.
- **Quantum staking.** Tiered self-staking, cold staking with owner/staker key
  separation, operator bonds, a per-pool decentralization cap, and conditional
  owner-wallet redelegation.
- **RGB and reserved EUTXO interfaces.** RGB client-side asset commitments plus
  inspection-only EUTXO commitment decoding and wallet metadata. Do not fund a
  witness-v15 address in v30.1.1; its creation and spend RPCs intentionally
  fail.

## The V4 timeline (mainnet)

The mainnet lifecycle is height-authoritative. Median-time-past cannot advance,
delay, or reverse a production phase transition. Durations below are estimates
based on Blackcoin's 64-second target spacing; the listed heights are the
consensus boundaries.

| Phase | Mainnet heights | Approximate duration | Legacy spend? | v14/v16 funding and spending? | Gold Rush? |
|-------|-----------------|----------------------|:---:|:---:|:---:|
| Legacy | through 5,949,999 | - | Yes | No | No |
| Gold Rush | 5,950,000-6,192,999 | 180 days | Yes | No; shadow credits are locked | Yes |
| Migration | 6,193,000-6,921,999 | 540 days | Yes | Yes | No |
| Final Lockout | from 6,922,000 | permanent | No | Yes | No |

Witness v15 has no supported funding or spending workflow in any v30.1.1 phase.
From Migration onward, consensus rejects both v15 outputs and v15 spends. The
phase table's quantum column refers only to the authenticated v14 and v16 paths.

The 10,000 BLK Gold Rush whitelist snapshot is taken at height **5,945,000**. Full schedule
and constants are in the [white paper](doc/whitepaper-quantum-quasar.md).

Height **5,993,200** is also an operator upgrade boundary. It starts the new
v30.1.1 canonical competing-claim rule (the QQP3, rank-v1 rule), not QQP4.
v30.1.0 and v30.1.1 continue to accept the same Gold Rush base chain, but only
v30.1.1 applies the emission-neutral competing-claim reimbursement rule and
therefore derives different shadow recipients and balances from that height.
Wallets, staking and mining nodes, explorers, and indexers that consume the
shadow ledger must upgrade before the boundary. Do not reopen a wallet/datadir
that has processed post-boundary v30.1.1 state in v30.1.0; use the cold
pre-upgrade copy for rollback. Base-chain compatibility does not imply
identical shadow state.

QQP4 exact-input proofs have a separate consensus activation. This release
leaves that activation disabled on mainnet (`INT_MAX`); a readiness bit or other
signalling state cannot enable it. A future QQP4 release must publish an
explicit activation height and include a declared, tested Q3 late-claim
transition and replay path before it is scheduled.

### Gold Rush PoW claim safety

Consensus and inventory can represent a bounded set of up to 64 live
`QQSPROOF` claims. That bound is not candidate permission to select independent
fee anchors. A claim that leaves the mempool is different: it remains quarantined
and its fee input stays reserved because another peer can retain and later
confirm it. Generic `abandontransaction` does not release that reservation.
Immutable v30.1.4 pauses on actionable or indeterminate quarantined
components, not merely on the raw number of historical claim objects. The
v30.1.5 and later follow the complete typed gate and may safely wait,
relay, or refresh one deterministically selected authenticated wallet-owned
family while those legacy counts remain nonzero. Multiple safe families are
serviced without selecting another fee anchor, and a purely incoming foreign
proof remains audit history rather than authority to pause the recipient.

The Issue #37 recovery release groups wallet-known sibling conflicts and
descendants by their current confirmed anchor. Its shared GUI, CLI/RPC, daemon,
and optional-automation engine separates read-only preview, exact signed-draft
persistence, and explicit commit-and-broadcast authority. Automatic recovery
is wallet-scoped, bounded, and off by default; it never unlocks a wallet or
enables mining. Every action is tip- and wallet-generation-pinned, reuses exact
bytes, and creates at most one resolution for a current anchor generation.
Rate and fee windows use active-chain median time, and recovery-authorizing
metadata is published only after durable wallet-database commit. An
indeterminate database outcome fails closed until wallet reload.

The following behavior was introduced in **v30.1.5**; it is not part of
the immutable `v30.1.4` tag. For exact
wallet-authored claims—including a strict unbound QQP2 singleton and
origin-bound QQP3/QQP4 carriers—the mining path first
relays eligible bytes and then, when necessary, appends a current-policy sibling
that spends the same confirmed fee anchor. The append-only lineage records
schema, family, root, and ordinal metadata on each carrier plus the direct
parent on every non-root refresh. It preserves the legacy target and quantum
payout without requiring or creating the configured future-new-anchor payout
key; `getpowmininginfo.payout_address` may therefore be empty or different
while a retained family is serviced. If the caller explicitly grants one-call
key-creation consent, the wallet may instead bind or create that future payout
up front so the non-HD-key backup warning is delivered synchronously.
Conflicting siblings cannot both confirm,
so the wallet does not consume another coin for each retry. Exact authenticated
claims are not retired merely because an original policy window expires.

Same-anchor siblings remain `QQSPROOF` claims; these releases do not change
their winner, loser, late-claim, reward, or reimbursement consensus rules.
Separately, for explicit fee-paying conflict recovery, either the original
claim or the managed resolution may confirm. A confirmed managed-resolution
fee is not shadow-reimbursed. Broadcast does not guarantee confirmation. See
the
[Gold Rush PoW claim lifecycle and recovery guide](doc/gold-rush-pow-claim-recovery.md)
for the manual and optional automatic flows, QQP3 origin-plus-64 eligibility,
confirmation outcomes, restart behavior, and reorg rules.

## Required v30.1.0 chainstate rebuild

v30.1.1 uses authenticated auxiliary-state schema 12 and normalizes historical
UTXO timestamps. An existing v30.1.0 datadir must not be used for staking or
mining under v30.1.1 until it has completed one explicit chainstate rebuild.
Back up every wallet, stop the old process completely, and run:

```bash
blackcoind -datadir=/path/to/data -networkactive=0 -staking=0 \
  -reindex-chainstate -daemonwait
```

`-reindex-chainstate` reconstructs state from local block files; it does not
retrieve block history that has already been pruned. The datadir must contain
the complete active-chain block data needed for the rebuild. If block files are
pruned or incomplete, set `prune=0` and use a full `-reindex` so the missing
history can be downloaded and the block index and chainstate rebuilt. Do not
delete wallet files or available block files. v30.1.1 checks required block
availability before staging and leaves the existing chainstate intact if known
pruned history makes a chainstate-only rebuild impossible.

v30.1.1 supports archival `prune=0` operation only. Startup rejects a
nonzero `-prune` value on mainnet, testnet, and signet because this Blackcoin
branch does not have an audited proof-of-stake pruning and recovery path.
Nonzero values remain available only on regtest for test coverage. Keep
complete active-chain block files for authenticated Quantum Quasar replay.

Before moving either source chainstate, the protected rebuild scans its stable
directory topology and requires enough free space for at least the logical
size of the existing chainstate plus a 50 MiB safety reserve. A failed scan or
space check leaves the source in place without creating a rebuild journal.

The rebuilding process preserves the original chainstate in a journaled backup
and leaves that backup in place after reconstruction commits. Stop cleanly and
start once more without either reindex option so a separate process can verify
the replacement before retiring the backup. Do not request a full `-reindex`
between those two starts; v30.1.1 refuses that transition rather than risking
the preserved recovery point.

v30.1.1 does not claim power-loss-atomic directory renames on Windows.
Keep a cold datadir copy, use stable power, and do not force-stop or power-cycle
Windows during the rebuild or its verification restart. If startup reports a
chainstate-rebuild journal or backup-topology error, preserve the entire datadir
and restore the cold copy instead of deleting recovery files individually.

## Optional supply-scan resource controls

The base node, P2P, staking, mining, and consensus paths do not depend on the
optional full circulating-supply scan. Before requesting that diagnostic,
inspect `getshadowresourceinfo`. A scan is single-flight, reports progress, and
can be cooperatively stopped with `abortcirculatingsupplyscan`. Outside the
reviewed operating envelope, `getcirculatingsupply` requires explicit one-call
consent; that consent cannot bypass the absolute record/seek limits, integrity
floor, storage reserve, snapshot, overflow, shutdown, or cancellation checks.
Even a successful qualification is fixed-height and host-scoped, reports
`universal_consensus_bound=false`, and is not a universal chainstate bound.

After synchronization, record and compare the height, best-block hash, UTXO
MuHash, and Gold Rush totals across a clean restart:

```bash
blackcoin-cli getblockchaininfo
blackcoin-cli gettxoutsetinfo muhash
blackcoin-cli getgoldrushstate
```

At or after the whitelist height, also require `getgoldrushstate.replay_state`
to report schema 12 with `present`, `marker_valid`, and `valid_for_tip` all
true. Keep the pre-upgrade wallet backup until the values and replay commitment
remain stable after a clean restart and a second offline chainstate rebuild.

## First run and data migration

On first run without `-datadir` or `-conf`, `blackcoind` and `blackcoin-qt` inspect the
default `.blackcoin` and legacy `~/.blackmore` locations but never select wallet data
automatically. The GUI shows source, destination, backup/rollback behavior, and applicable
migrate or exit/manual choices. Headless startup fails closed before backup or import and
prints the exact one-shot `-migratewallet=blackmore`, `-migratewallet=blackcoin`, or
`-migratewallet=none` command. Remove that command-line option after the successful first
run. Blackmore import remains copy-first, converts `blackmore.conf` to `blackcoin.conf`, and
leaves the original intact. Migration failures abort startup rather than loading the wrong
wallet. Ensure there is enough free disk for the selected directory and verified backups.

> **Important:** ML-DSA quantum keys are **not** derived from your HD seed. **Back up your
> wallet again after creating any quantum address** (migration, staking, operator, or cold-stake), or a
> restore from an older backup will not recover those funds.

## Build

Protocol V4 consensus requires **liboqs 0.15.0** for ML-DSA quantum signatures. Release builds
must use the pinned dependency tree:

```bash
make -C depends
./autogen.sh
./configure --prefix="$PWD/depends/$(./depends/config.guess)"
make -j8
```

For local development only, an exact-version host liboqs can be used instead:

```bash
./autogen.sh
./configure --with-system-liboqs
make -j8
```

The primary binaries are `src/blackcoind`, `src/blackcoin-cli`, `src/blackcoin-wallet`, and
`src/qt/blackcoin-qt`.

## Test

```bash
# focused Blackcoin / Quantum Quasar checks
./src/test/test_blackcoin --run_test=shadow_tests,blackcoin_tests --catch_system_errors=no
python3 test/functional/feature_blackcoin_phase.py
python3 test/functional/rpc_goldrushinfo.py
python3 test/functional/rpc_rgb.py

# full functional suite
python3 test/functional/test_runner.py
```

## Relationship to Blackcoin More

Blackcoin Quantum Quasar derives from
[CoinBlack/blackcoin-more](https://github.com/CoinBlack/blackcoin-more).
Both branches record the same hash at block 6,131,635.
[Compare the next block](https://projectblackcoin.org/verify#branch-check)
to see where their histories diverge. The MIT license permits reuse upstream.
Contributions in either direction are welcome.

On Quantum Quasar, block heights determine the whitelist snapshot, the Gold Rush
and Migration boundaries, and Final Lockout. Calendar dates are estimates.

## Development notes

This repository still contains legacy Blackcoin compatibility names where they are protocol,
URI, historical, migration, or test-framework compatible. New user-facing code should use the
Blackcoin daemon, CLI, wallet, and configuration names.

## License

Blackcoin is released under the MIT license. See [COPYING](COPYING) for details.

Copyright (C) 2024-2026 Quantum Quasar Developers
Copyright (C) 2009-2026 Blackcoin Core Developers
Copyright (C) 2018-2026 Blackcoin More Developers
Copyright (C) 2014-2026 Blackcoin Developers
