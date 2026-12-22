# Verify offline installation files

[简体中文](OFFLINE.md) · [Install](INSTALL_EN.md) · [Managed hosts](MANAGED_EN.md) · [Upgrades](UPGRADE_EN.md)

Run [verify_release.py](../tools/verify_release.py) as a regular user from a trusted source release with Python 3.11 or later. It uses only the standard library. It reads the files in place without network access, extraction to disk, installation or execution of the packaged code.

**Establish trust first.** Obtain the corresponding source tree and `SHA256SUMS` from a verified release channel or keep a separate trusted digest for the release wheel. Matching a checksum supplied alongside an untrusted archive cannot establish who published it.

## Check a directory for one target

Follow the installation layout. Download dependencies for the target platform into an empty `wheelhouse`. Keep the Deck wheel one level above the source directory.

```bash
python3 -I -S -B tools/verify_release.py wheelhouse \
  --wheel ../cpa_deck-0.6.12-py3-none-any.whl --checksums ../SHA256SUMS
```

For a managed installation append `--managed`. The tool reads `requirements-managed.txt` and the included `requirements-linux.txt`. It checks pinned names, versions and allowed hashes, including pip. Use a separate directory for each target and keep exactly one wheel per dependency. Extra packages, wrong versions, duplicates and missing dependencies fail verification.

## Check a ZIP with extra files

Place Deck and its dependency wheels at the archive root. If present, lock files must match their trusted source copies. Declare other files with `--require` and an independently trusted digest. This example includes an optional `helpers/example.py` file. Omit that argument if you do not include it. Set the three variables from your trusted records using 64 lowercase hexadecimal characters per SHA-256 digest.

```bash
python3 -I -S -B tools/verify_release.py offline.zip --managed \
  --wheel-sha256 "$DECK_SHA256" --archive-sha256 "$ZIP_SHA256" \
  --require helpers/example.py "$HELPER_SHA256" --json
```

`--archive-sha256` verifies the entire ZIP and is optional. Choose one of `--wheel-sha256` or `--checksums`. Repeat `--require` for each extra file. Names may use ASCII letters, digits, dots, underscores, plus signs and hyphens. Use `/` for subdirectories. Absolute paths, traversal, links, encrypted entries and duplicate names are rejected. Each directory or ZIP is limited to 1,024 entries. The ZIP and expanded contents must each fit within 256 MiB. Use stored or Deflate compression.

## Check a previous release

For rollback use the original wheel, checksums and trusted source tree for that version. This example keeps them and a matching dependency directory under `previous`.

```bash
python3 -I -S -B tools/verify_release.py previous/wheelhouse \
  --source previous/cpa-deck-0.3.0 --checksums previous/SHA256SUMS \
  --wheel previous/cpa_deck-0.3.0-py3-none-any.whl
```

A successful check exits with code 0 and reports the version, profile and dependency count. Use `--json` for scripts. A nonzero exit code means you should stop before installation and obtain matching files. Leave the current service and data in place. Share only a redacted error category when asking for help.

This checks inventory and digests. It cannot verify CPU, Python ABI, system library or host configuration compatibility. Still perform an offline installation, `pip check`, Deck preflight and a rollback rehearsal on a compatible target. Keep private settings, credentials and ledgers out of public releases.
