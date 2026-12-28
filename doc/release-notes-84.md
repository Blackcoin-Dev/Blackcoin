### Starting a Blackcoin Core build from a fresh checkout

Jeremy Justus ([jeremyjpj0916](https://github.com/jeremyjpj0916)) corrected
the checkout commands for [FreeBSD](build-freebsd.md), [NetBSD](build-netbsd.md),
[OpenBSD](build-openbsd.md), [macOS](build-osx.md), [Unix](build-unix.md)
and [Windows](build-windows.md). The guides now clone Blackcoin-Dev/Blackcoin
and enter the `Blackcoin` directory before running the build commands.

The default checkout follows `main`. To review the 30.1.8 development branch
in a new directory, use these commands instead of the guide's checkout steps.

```sh
git clone --branch blackcoin-dev/core-30.1.8-dev https://github.com/Blackcoin-Dev/Blackcoin.git
cd Blackcoin
git rev-parse HEAD
```

Include the resulting commit ID and your operating system with a build report.
See [Jeremy's original change](https://github.com/Blackcoin-Dev/Blackcoin/pull/82)
and the [signed integration](https://github.com/Blackcoin-Dev/Blackcoin/pull/84).
