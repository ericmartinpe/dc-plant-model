# datacenter_cooling_sizer

First-pass sizing and annual energy for a data center with direct-to-chip liquid cooling and air cooling. Given rack count, kW per rack, the liquid-capture fraction and a weather file, it reports the heat split, flows, CDU count, liquid-header pipe size and pressure drop, and whether a dry cooler can meet each water temperature. An optional EnergyPlus 25.2 model then simulates a year of the cooling plant and reports a cooling-only PUE.

This is a screening tool, not a design tool. It does not replace a load calculation, manufacturer selections, or a stamped design.

## Status

- **Done:** physics core, Schedule 40 header sizing, CLI, EPW weather input, economizer hours, EnergyPlus plant model and annual PUE, six example runs, tests.
- **Open:** verify the pipe table against ASME B36.10M (see Pipe data).

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows; use source .venv/bin/activate elsewhere
pip install -e ".[dev]"
python -m sizer inputs/example.yaml                  # sizing report
python -m sizer inputs/example.yaml --energyplus     # plus an annual EnergyPlus run (outputs in runs/)
python scripts/run_examples.py                       # all example inputs, Markdown summary table
pytest
```

The EnergyPlus run needs EnergyPlus 25.2. The program looks for it at `--engine`, then `$ENERGYPLUS_EXE`, then the default install path (`C:\EnergyPlusV25-2-0\energyplus.exe` on Windows). The end-to-end test is skipped if EnergyPlus is not found.

### Weather files

The examples read TMY3 EPW files from `weather/`, which is not committed. Download them from the EnergyPlus weather site (`https://energyplus-weather.s3.amazonaws.com/north_and_central_america_wmo_region_4/USA/...`) and save them with these names:

| File in `weather/` | Source file |
|---|---|
| `USA_WA_Seattle.epw` | `WA/USA_WA_Seattle-Tacoma.Intl.AP.727930_TMY3/USA_WA_Seattle-Tacoma.Intl.AP.727930_TMY3.epw` |
| `USA_NY_Buffalo.epw` | `NY/USA_NY_Buffalo-Greater.Buffalo.Intl.AP.725280_TMY3/USA_NY_Buffalo-Greater.Buffalo.Intl.AP.725280_TMY3.epw` |
| `USA_AZ_Phoenix.epw` | `AZ/USA_AZ_Phoenix-Sky.Harbor.Intl.AP.722780_TMY3/USA_AZ_Phoenix-Sky.Harbor.Intl.AP.722780_TMY3.epw` |

## Inputs

See `inputs/example.yaml`. Values marked "assumption" there are example design choices, not vendor data. Change them for a real project.

- `site.epw`: the weather file, relative to the YAML file. The design dry-bulb is read from it. (`site.design_db_c` can be given instead, but then economizer hours and the EnergyPlus run are not available.)
- `it`: racks, kW per rack, liquid-capture fraction.
- `liquid_loop`: technology cooling system (TCS) supply temperature and ΔT, CDU capacity, CDU approach, header velocity and length.
- `air`: CRAH air ΔT and, optionally, the CRAH chilled-water supply temperature `chw_supply_c`. If it is set, the liquid heat and the air heat are served by two plants at two water temperatures. If not, all heat goes to one plant at the facility supply temperature.
- `heat_rejection`: facility water supply to the CDUs, dry-cooler approach, chiller COP for the design-point estimate.
- `energyplus`: inputs used only by the EnergyPlus model (pump heads and efficiency, CRAH fan pressure and efficiency, chilled-water ΔT, economizer HX settings). All are required when the section is present; there are no hidden defaults.

The loader rejects inputs where the facility water is too warm to cool the liquid loop: `facility_supply_c` must be at or below `liquid_loop.supply_c - cdu_approach_k`.

## Method: sizing

Each equation is in `sizer/sizing.py`, `sizer/pipes.py` and `sizer/weather.py`, and each one has a hand-checked test in `tests/`.

1. **Heat split.** IT load = racks × kW/rack. Liquid heat = IT × capture fraction. Air heat = the rest.
2. **Flows.** Q = ṁ · cp · ΔT, with fixed water properties (cp = 4.18 kJ/kg·K, ρ = 1000 kg/m³) and fixed air properties (cp = 1.006 kJ/kg·K, ρ = 1.2 kg/m³, sea level).
3. **CDUs.** N = ⌈liquid kW ÷ CDU capacity⌉, installed = N + 1. CDU capacity is an input, not a catalog value.
4. **Liquid header.** Smallest Schedule 40 pipe whose velocity at the flow is at or below the target (default 2 m/s). Pressure drop by Darcy-Weisbach, with the Swamee-Jain friction factor for commercial steel (ε = 0.045 mm).
5. **Design dry-bulb.** The ASHRAE 0.4% cooling dry-bulb printed in the EPW header. The 0.4% value computed from the hourly data (35th-highest hour) is kept as a cross-check only: TMY files trim extremes, so it runs low (Seattle: 28.3 °C hourly vs. 29.4 °C ASHRAE).
6. **Heat rejection.** A dry cooler works when design dry-bulb + approach ≤ the water supply temperature. If not, the report flags a chiller and estimates its electric draw at the input COP. Economizer hours = hours with ambient ≤ supply − approach.

## Method: EnergyPlus model

`sizer/eplus/` writes an epJSON model, runs EnergyPlus, and reads the hourly CSV output. The model is plant-only (no zones):

- **One plant per heat stream:** liquid heat at the facility supply temperature, air heat at the CRAH chilled-water temperature. Each heat load is a constant `LoadProfile:Plant`.
- **Each plant loop:** a continuous pump, then a water-side economizer heat exchanger (`HeatExchanger:FluidToFluid`) on the supply inlet branch, then an air-cooled `Chiller:Electric:EIR` that trims to its outlet setpoint.
- **Each economizer HX** rejects to its own condenser loop with a dry cooler (`FluidCooler:SingleSpeed`, a dry crossflow coil with fans).
- **Electric loads:** IT power, CRAH fans and CDU (TCS) pumps are constant `Exterior:FuelEquipment` loads on the facility meter. Fan and pump heat is added to the plant load it ends up in.
- **Chiller curves** come from the EnergyPlus 25.2 `AirCooledChiller.idf` dataset (Carrier 30XA500, reference COP 2.9), in `sizer/data/`.

Sizing rules inside the model:

- **Economizer HX UA.** Balanced counterflow with NTU = ΔT / approach, so the HX delivers the plant setpoint when the dry cooler makes water at setpoint − approach.
- **Dry cooler.** Rated at that water temperature, with entering air at setpoint − HX approach − dry-cooler approach. Fan power and air flow are autosized by EnergyPlus (fan = 0.0105 × capacity, Engineering Reference 10.7.26). The rating wet-bulb, which only sets air humidity for a dry coil, comes from the EPW: median RH near the rating dry-bulb, then the Stull (2011) wet-bulb formula.
- **Chiller capacity.** The load divided by the capacity curve at the hotter of the design dry-bulb and the EPW's hottest hour. A chiller sized only at the 0.4% design value falls short in the hours above it, and with a constant load the loop temperature then runs away.
- **Economizer enable.** An hourly outdoor-air lockout computed from the EPW, as a BMS would apply it: on when OA + dry-cooler approach ≤ plant return − minimum HX ΔT. A fixed schedule is used because EnergyPlus's `CoolingDifferentialOnOff` control did not converge here: it switches on a condenser temperature that changes when it switches.

PUE is reported as **cooling-only PUE** = (IT + cooling energy) / IT energy. UPS and transformer losses, lighting and other facility loads are not modeled, so a full-facility PUE would be higher.

## Example results

Real output from `python scripts/run_examples.py` (EnergyPlus 25.2, TMY3 weather). All cases: 40 racks × 50 kW = 2 MW IT, constant all year, the assumptions in `inputs/example.yaml`. "Liquid" cases put 70% of IT heat into a 35 °C TCS loop fed by 32 °C facility water; the remaining air heat goes to 18 °C chilled water. "Air only" puts all heat into the 18 °C chilled-water plant.

| Case | Liquid | Design DB (°C) | PUE (cooling only) | Chillers (MWh) | Dry cooler fans (MWh) | Plant pumps (MWh) | CRAH fans + CDU pumps (MWh) | Liquid economizer-only (h) | Air economizer-only (h) |
|---|---|---|---|---|---|---|---|---|---|
| Seattle | 70% | 29.4 | 1.064 | 440 | 112 | 179 | 386 | 8,607 | 4,334 |
| Seattle | 0% | 29.4 | 1.161 | 1,432 | 136 | 245 | 1,008 | – | 4,334 |
| Buffalo | 70% | 30.3 | 1.071 | 588 | 100 | 176 | 386 | 8,355 | 4,749 |
| Buffalo | 0% | 30.3 | 1.184 | 1,878 | 98 | 235 | 1,008 | – | 4,749 |
| Phoenix | 70% | 43.4 | 1.179 | 2,493 | 104 | 156 | 386 | 4,656 | 912 |
| Phoenix | 0% | 43.4 | 1.340 | 4,699 | 53 | 188 | 1,008 | – | 912 |

In every case both plants held their supply setpoint in all 8,760 hours, and EnergyPlus reported no severe errors.

Checks on these results:

- **PUE falls with liquid capture in every climate**, mostly because the 32 °C facility water can be made by a dry cooler most of the year, while 18 °C chilled water needs the chiller whenever OA is above about 11 °C.
- **PUE rises as economizer hours fall:** Seattle < Buffalo < Phoenix.
- **Economizer hours match a hand count.** Economizer-only hours should be close to the hours with OA ≤ supply − HX approach − dry-cooler approach. Seattle liquid: 8,613 h by hand (OA ≤ 25 °C) vs. 8,607 h simulated. Seattle air: 4,294 h by hand (OA ≤ 11 °C) vs. 4,334 h simulated.
- **CRAH fan energy matches by hand.** Air only: 2,000 kW / (1.006 × 12) / 1.2 = 138 m³/s; × 500 Pa / 0.6 = 115 kW; × 8,760 h = 1,008 MWh.

The Seattle and Buffalo runs print one informational EnergyPlus warning many times: the air-plant chiller sees outdoor air below 0 °C. It is trimming a numerical residual below 0.1% of the load. In Buffalo that is 0.43 MWh of the 588 MWh chiller total.

## Limitations

- **Fixed fluid properties** in the sizing step. Accuracy is fine for 20–40 °C water and sea-level air. Altitude is not corrected.
- **Header only.** Branch piping, CDU-to-rack piping, and fittings are not sized.
- **Constant 100% IT load all year.** No part-load or utilization schedule.
- **No zone air model.** The air heat is a plant load at the chilled-water temperature; room air temperatures, CRAH coil performance and air-side economizers are not modeled. CRAH fans and CDU pumps run at constant power.
- **Chiller curves are clamped to their data range:** leaving water 4.4–10 °C and condenser air 29.4–46.1 °C. The chillers here leave water at 18–32 °C, so they are modeled at their 10 °C performance, which is conservative (warmer leaving water would give a higher COP). Below 29.4 °C outdoor air, chiller performance is held at the 29.4 °C value.
- **Separate plants and dry coolers** for liquid and air heat. A real site may share dry coolers or use a series arrangement.
- **CDU primary-side ΔT** is taken equal to the TCS ΔT.
- **Liquid-capture heat** is treated as a CDU load. Immersion and rear-door architectures are out of scope.

## Pipe data

`sizer/data/pipe_schedule_40.csv` is the Schedule 40 table (NPS 1/8 to 24 in: OD, wall, ID), from The Engineering ToolBox, [ansi-steel-pipes-d_305](https://www.engineeringtoolbox.com/ansi-steel-pipes-d_305.html). That page cites ASTM A53, not ASME B36.10M. Its values are rounded to 0.01 in.

**Before using these values in any design, check them against ASME B36.10M (current edition).** The page's ID values match the Schedule 40 dimensions I know from B36.10M, but I have not verified them against the standard text itself.

## Credits and licenses

- Code: MIT, © Eric Martin.
- Chiller curves: EnergyPlus `DataSets/AirCooledChiller.idf`, redistributed under the EnergyPlus license (BSD-style; full license text in `sizer/data/LICENSE-EnergyPlus.txt`). That file states the curves come from manufacturer catalog data.
- Wet-bulb: R. Stull, "Wet-Bulb Temperature from Relative Humidity and Air Temperature," *J. Appl. Meteor. Climatol.* 50 (2011), 2267–2269.
