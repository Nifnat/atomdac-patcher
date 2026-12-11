# atomdac-patcher

Vibecode warning: if it's not obvious!

Patches for the **JDS Labs Atom DAC+** v2.1.2 firmware. Bring your own firmware: this repo contains no
firmware.

Two independent fixes:

| Option | Fixes | What it changes |
|---|---|---|
| `--dpll 15` | Audio dropouts on S/PDIF input | Default DPLL bandwidth 7 → 15. ESS register 12 goes from `0x7A` to `0xFA`. This matches JDS's own unreleased `v211-DPLL-15` test build, ported to v2.1.2. |
| `--usbfix` | After the USB host disappears and comes back (console powered off and on, KVM switched away and back), USB audio never resumes until the DAC is power-cycled. The light is off on the normal build; on the nosleep build the light is on but there's no sound. | Two branch instructions in the USB SET_INTERFACE handler. |

Both were tested on real hardware with a PS5 → USB 1.1 hub → Atom DAC+ (UAC1).

> **Use at your own risk.** This is unofficial and not affiliated with or endorsed by JDS Labs. Flashing modified
> firmware may void your warranty. The tool verifies everything it can offline (see below), but a
> mistake could still stop the DAC from booting. Recovery would then mean JDS's DFU tools or JDS support.

## Requirements

Python 3.8+, no third-party packages.

## Usage

1. Download the official v2.1.2 upgrade zip from JDS Labs and extract the `.bin`. The normal build is
   `atom_dac_plus_v2.1.2-upgrade.bin`; the build without auto standby is
   `atom_dac_plus_nosleep_v2.1.2-upgrade.bin`.
2. Check what you have:

   ```
   python -m atomdac_patcher info atom_dac_plus_v2.1.2-upgrade.bin
   ```

3. Patch:

   ```
   python -m atomdac_patcher patch atom_dac_plus_v2.1.2-upgrade.bin out/atom_dac_plus_v2.1.2-DPLL-15-usbfix.bin --dpll 15 --usbfix
   ```

4. Flash the output with JDS's normal DFU updater, exactly as you would an official update.

The tool only accepts the official images it knows by hash (listed below). `--force` overrides this for other
versions, but those are untested.

### Supported inputs and verified outputs

| Input | Input SHA-1 | `--dpll 15 --usbfix` output SHA-1 |
|---|---|---|
| `atom_dac_plus_v2.1.2-upgrade.bin` | `17345bf43258f1c8a3b3f2e1964dac7859385b4d` | `0ac271e1269ba4695be3e57691a85765c085c5d8` |
| `atom_dac_plus_nosleep_v2.1.2-upgrade.bin` | `15cfb897c729e5bbc0aab0a5aa4be845a715d463` | `500a44b7510b6cd2f6c8d03b5137dbc6ee3bc136` |

The input hashes are the ones in JDS's README. Patching is deterministic, so the same input and options always
give the same output. The tool tells you when your output matches one of the builds above that has been flashed
and verified.

## What the tool verifies before writing

- The input is a recognised official image, and each patch site matches its expected instruction pattern exactly once.
- The rebuilt image decompresses to the original program with only the intended bytes changed.
- Nothing outside the compressed program and its checksum differs from the input.
- The checksum is recomputed for the new contents.

## How it works

The firmware runs on an XMOS xCORE-200. The `.bin` is an xflash QSPI boot image:

- **Nibble swap.** Every byte is stored nibble-swapped.
- **Self-extracting payload.** A boot stub copies the image to high RAM and runs a small decompressor stored at the
  end of the image. That decompressor unpacks the application to `0x40000`.
- **Compression.** It's a byte LZ with three escape bytes that differ per build. `ESC 00` is a literal escape byte.
  - `E0 x` copies `(x>>4)+3` bytes from distance `(x&15)*2`.
  - `E1 x` copies `(x>>6)+3` bytes from `((x&63)+15)*2`.
  - `E2 x y` copies `(x>>4)+3` bytes from `(((x&15)<<8|y)+15)*2`.
- **Checksum.** The last non-zero word is a reflected CRC-32 (poly `0xEDB88320`). Its start offset and init value
  aren't known. CRC is linear, though, so a same-length edit is re-signed exactly with
  `crc ^= rawcrc(old ^ new)`. This was confirmed against JDS's own pair of test builds.

Patching decompresses the program, edits it, and re-compresses it with an optimal parse. The result is smaller
than xflash's own output, so it's padded back to exactly the original stream length, which keeps the checksum
fix valid.

**DPLL.** At boot, v2.x copies 14 default setting bytes into RAM. Register 12 of the ES9038Q2M is then set to
`((setting[8] << 4) | 0xA) & 0xFA`. The patch changes default `setting[8]`.

**USB reconnect.** JDS's SET_INTERFACE hook for the audio streaming interface only marks the stream active when
the USB library's remembered alt setting changes from 0 to non-zero (and inactive on non-zero to 0). A USB bus reset clears the
stream flag but not that remembered value. So a host that disappears without first selecting alt 0, then reconnects
and selects alt 1, looks like "1 → 1" and is ignored. The normal build then stays in standby; the nosleep build
stays muted by 2.1.2's mute-when-USB-inactive feature. The patch changes the two conditional branches to fall
through: alt ≠ 0 always means active and alt 0 always means inactive.

```
bf  r0, 3
bt  r1, 4   ->  bt r1, 0
bl  set_stream_active
bu  2
bf  r1, 1   ->  bf r1, 0
bl  set_stream_inactive
```

## Tests

```
python -m unittest discover -s tests
```

The firmware-free codec test always runs. Put your official `.bin` files in `firmware/` (git-ignored) or point
`ATOMDAC_FIRMWARE` at a folder of them to also run the round-trip, checksum and verified-output tests.
