# Building AXS

Build with Python 3.11.4 or later on a POSIX system: the build unpacks the source archive with `tarfile`'s extraction filters, which 3.11.4 added. The package itself runs on Python 3.11 or later, linked to SQLite 3.37 or later. The locked build tools install only as binary wheels, so the build needs a platform they are published for; CI builds on Linux x86-64. Run commands from a clean checkout in a disposable virtual environment. The reference implementation has no third-party runtime dependencies.

```sh
python -m pip install --require-hashes --only-binary=:all: --no-deps -r tools/ci/locks/build.txt -r tools/ci/locks/release.txt
python -I -B tools/ci/package_check.py build dist
python -I -B tools/ci/package_check.py check dist
python -I -B -m twine check --strict dist/*
```

Start with an empty `dist` directory. The build unpacks the source archive and constructs the wheel from that copy. For a clean installation, create a second environment and install the wheel with `python -m pip install --no-index --no-deps dist/*.whl`. Check `axs version`, then follow the [engineering guide](docs/engineering.md) to run the scenarios with the source tree moved aside.

The [specification](spec/AXS-1.md) defines the protocol. The [design](docs/design.md) and [decisions](docs/adr/) describe the implementation.
