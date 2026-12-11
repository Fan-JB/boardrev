# PaperClimate schematic project generation

Run from the repository root with Python 3.10 or later.

```powershell
python -m studio.eda.generate studio/eda/paperclimate.json D:/AI-Team-OS/runs/COMP-001/W4A/PaperClimate
python -m unittest discover -s studio/tests -v
```

The second argument is a new project directory. The generator validates the
specification before creating it and refuses to replace an existing directory.
Open `PaperClimate.eprj3` from that directory. The project index points to one
schematic with two pages, `Power.esch2` and `Controller.esch2`, and its
`Schematic1.ecfg` and `Schematic1.evar` sidecars.

## Input

- `project` is a file name without an extension.
- `components` is an ordered list of objects with `ref`, `value`, `sheet`, and
  `pins`. Each `pins` object maps pin numbers to pin names.
- `nets` maps net names to lists of two or more `REF.PIN` strings.
- `no_connect` lists intentionally unused pins. Each declared pin must occur
  exactly once, in a net or in this list.

On each page, the generator embeds local symbol and device records and attaches
a wire at each connected pin. Nets contained within a sheet use named wires.
Nets shared by sheets use global ports. The record shapes are based on the
vendored [EasyEDA EPRJ3 skill](https://github.com/easyeda/easyeda-eprj3-skill).

To check each sheet's record format with the bundled EasyEDA CLI:

```powershell
$project = 'D:/AI-Team-OS/runs/COMP-001/W4A/PaperClimate'
Get-ChildItem $project -Recurse -Filter '*.esch2' | ForEach-Object {
    lceda-pro format validate --file $_.FullName --fail-on-problem
    if ($LASTEXITCODE -ne 0) { throw "Format validation failed for $($_.Name)" }
}
```

## PaperClimate design status

This example uses embedded schematic placeholders throughout. Footprints and
supplier mappings require selection and pin mapping before PCB work. In
particular, confirm the actual USB-C connector pad aliases and shell, battery
header polarity, e-paper module header order and logic levels, and the ESP32-C3
module's pad mapping including internal NC pads omitted from the schematic.
Check the TP4056 exposed pad, the FS8205A TSSOP-8 variant, the exact DW01A variant,
and the SHT30 exposed pad against the corresponding footprint. The
TPS7A2633DRVR WSON and bare SHT30 DFN require assembly review or substitutions
to meet the hand-assembly requirement.

The demonstration uses a basic TP4056 charger and external protection.
Load current during charging can affect charge termination. Cell limits,
thermal performance, LDO dropout and peak load, battery ADC accuracy,
standby current, and operating time require electrical validation. Format
validation and the generated pin-reference test cover file syntax and the
intended connectivity in the serialized records. Capture native ERC and a
native netlist before treating the design as buildable.

- [Espressif ESP32-C3-MINI-1 module data sheet](https://www.espressif.com/sites/default/files/documentation/esp32-c3-mini-1_datasheet_en.pdf)
- [TI TPS7A26 data sheet](https://www.ti.com/lit/ds/symlink/tps7a26.pdf)
- [Fortune DW01A data sheet](https://www.ic-fortune.com/upload/Download/DW01A-DS-13_EN.pdf)
- [Fortune FS8205A data sheet](https://www.ic-fortune.com/upload/Download/FS8205A-DS-12_EN.pdf)
