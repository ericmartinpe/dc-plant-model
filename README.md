# Data Center Plant Modeling (dc-plant-model)

First-pass sizing, annual energy and ASHRAE 90.4 screening for the cooling plant of a data center with direct-to-chip liquid cooling and air cooling. The Python package is `dcplant`. Given rack count, kW per rack, the liquid-capture fraction and a weather file, it reports the heat split, flows, CDU count, liquid-header pipe size and pressure drop, and whether a dry cooler can meet each water temperature. An optional EnergyPlus 25.2 model then simulates a year of the cooling plant and reports a cooling-only PUE.

This is a screening tool, not a design tool. It does not replace a load calculation, manufacturer selections, or a stamped design.

## Status

- **Done:** physics core, Schedule 40 header sizing, CLI, EPW weather input, economizer hours, EnergyPlus plant model and annual PUE, optional hourly IT load profile, UPS and distribution losses, variable-speed fans and pumps, ASHRAE 90.4 annualized MLC screening, seven example runs, tests.

## Run it

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows; use source .venv/bin/activate elsewhere
pip install -e ".[dev]"
python -m dcplant inputs/example.yaml                  # sizing report
python -m dcplant inputs/example.yaml --energyplus     # plus an annual EnergyPlus run (outputs in runs/)
python scripts/run_examples.py                       # all example inputs, Markdown summary table
python scripts/run_profile_sweep.py                  # 106 load-profile runs (needs the profiles extra)
python scripts/annualized_mlc.py                     # 90.4 annualized MLC screening, 96 runs
python scripts/plot_results.py                       # charts in docs/img from the two summaries
pytest
```

The EnergyPlus run needs EnergyPlus 25.2. The program looks for it at `--engine`, then `$ENERGYPLUS_EXE`, then the default install path for the operating system:

| OS | Default install |
|---|---|
| Windows | `C:\EnergyPlusV25-2-0` |
| macOS | `/Applications/EnergyPlus-25-2-0` |
| Linux | `/usr/local/EnergyPlus-25-2-0` |

The end-to-end test is skipped if EnergyPlus is not found.

### Weather files

The examples use TMY3 files that ship with EnergyPlus 25.2, in the `WeatherData` folder of the install, so there is nothing to download:

| Example | Weather file | ASHRAE 169 climate zone |
|---|---|---|
| San Francisco | `USA_CA_San.Francisco.Intl.AP.724940_TMY3.epw` | 3C |
| Chicago | `USA_IL_Chicago-OHare.Intl.AP.725300_TMY3.epw` | 5A |
| Tampa | `USA_FL_Tampa.Intl.AP.722110_TMY3.epw` | 2A |

`site.epw` takes an absolute path, or a file name or relative path. A relative one is looked up next to the input file first, then in the `WeatherData` folder next to the EnergyPlus executable (from `$ENERGYPLUS_EXE` if set, else the default install above). To use another climate, give the path to any EPW file.

## Inputs

See `inputs/example.yaml`. Values marked "assumption" there are example design choices, not vendor data. Change them for a real project.

- `site.epw`: the weather file (see Weather files above for how it is found). The design dry-bulb is read from it. (`site.design_db_c` can be given instead, but then economizer hours and the EnergyPlus run are not available.)
- `it`: racks, kW per rack, liquid-capture fraction.
- `liquid_loop`: technology cooling system (TCS) supply temperature and ΔT, CDU capacity, CDU approach, header velocity and length.
- `air`: CRAH air ΔT and, optionally, the CRAH chilled-water supply temperature `chw_supply_c`. If it is set, the liquid heat and the air heat are served by two plants at two water temperatures. If not, all heat goes to one plant at the facility supply temperature.
- `heat_rejection`: facility water supply to the CDUs, dry-cooler approach, chiller COP for the design-point estimate.
- `load_profile` (optional): hourly IT load as a fraction of nameplate, for the EnergyPlus run. Without it the IT load is 100% all year. Give either `csv:` (8760 values, 0–1; one column, or a column named `fraction_IT_capacity`), or `shape_maker:` with `diurnal_style`, `noise_style`, `l0` and `seed` to generate one at run time (see Part-load IT profile below). Sizing is unaffected: equipment is always sized at nameplate.
- `electrical` (optional): UPS and ITE distribution efficiencies at percent of design IT load, e.g. `ups_efficiency: {25: 0.93, 50: 0.94, 75: 0.945, 100: 0.945}` and `distribution_efficiency: {...}`. These are the two segments of the ASHRAE 90.4 design ELC. Without the section, electrical losses are not modeled.
- `energyplus`: inputs used only by the EnergyPlus model (pump heads and efficiency, CRAH fan pressure and efficiency, chilled-water ΔT, economizer HX settings). All are required when the section is present; there are no hidden defaults.
  - `energyplus.variable_speed` (optional): `min_flow_fraction`, `pump_control_head_fraction` and `fan_control_pressure_fraction`. Without it, fans and pumps run at design flow all year.

The loader rejects inputs where the facility water is too warm to cool the liquid loop: `facility_supply_c` must be at or below `liquid_loop.supply_c - cdu_approach_k`.

## Method: sizing

Each equation is in `dcplant/sizing.py`, `dcplant/pipes.py` and `dcplant/weather.py`, and each one has a hand-checked test in `tests/`.

1. **Heat split.** IT load = racks × kW/rack. Liquid heat = IT × capture fraction. Air heat = the rest.
2. **Flows.** Q = ṁ · cp · ΔT, with fixed water properties (cp = 4.18 kJ/kg·K, ρ = 1000 kg/m³) and fixed air properties (cp = 1.006 kJ/kg·K, ρ = 1.2 kg/m³, sea level).
3. **CDUs.** N = ⌈liquid kW ÷ CDU capacity⌉, installed = N + 1. CDU capacity is an input, not a catalog value.
4. **Liquid header.** Smallest Schedule 40 pipe whose velocity at the flow is at or below the target (default 2 m/s). Pressure drop by Darcy-Weisbach, with the Swamee-Jain friction factor for commercial steel (ε = 0.045 mm).
5. **Design dry-bulb.** The ASHRAE 0.4% cooling dry-bulb printed in the EPW header. The 0.4% value computed from the hourly data (35th-highest hour) is kept as a cross-check only: TMY files trim extremes, so it runs low (San Francisco: 27.2 °C hourly vs. 28.3 °C ASHRAE).
6. **Heat rejection.** A dry cooler works when design dry-bulb + approach ≤ the water supply temperature. If not, the report flags a chiller and estimates its electric draw at the input COP. Economizer hours = hours with ambient ≤ supply − approach.

## Method: EnergyPlus model

`dcplant/eplus/` writes an epJSON model, runs EnergyPlus, and reads the hourly CSV output. The model is plant-only (no zones):

- **One plant per heat stream:** liquid heat at the facility supply temperature, air heat at the CRAH chilled-water temperature. Each heat load is a `LoadProfile:Plant`: constant, or hourly from the load profile.
- **Each plant loop:** a continuous pump, then a water-side economizer heat exchanger (`HeatExchanger:FluidToFluid`) on the supply inlet branch, then an air-cooled `Chiller:Electric:EIR` that trims to its outlet setpoint.
- **Each economizer HX** rejects to its own condenser loop with a dry cooler (`FluidCooler:SingleSpeed`, a dry crossflow coil with fans).
- **Electric loads:** IT power, CRAH fans, CDU (TCS) pumps and UPS and distribution losses are `Exterior:FuelEquipment` loads on the facility meter, each with an hourly `Schedule:File` (`dcplant/eplus/loads.py`). Fan, pump and loss heat is added to the plant load it ends up in.
- **Part load:** with a load profile, IT power and the IT part of each plant load follow it hour by hour. The chiller, HX, dry cooler and flows are still sized at 100% IT.
- **UPS and distribution losses:** IT power passes through the distribution segment, then the UPS segment, at efficiencies interpolated from the `electrical` input at that hour's load. Loss = P (1/(η_dist η_UPS) − 1). The loss heat goes to the air side (UPS rooms, PDUs and branch wiring are air-cooled), and CRAH airflow is sized to carry it. `ElectricLoadCenter:Transformer` was considered for the distribution losses and not used. With no zones, its losses are rejected to outdoors, so the cooling plant would never see that heat. Its no-load + I²R model also fits a PDU transformer but not a UPS. And 90.4 defines the ELC as efficiencies at 25/50/75/100% load, which the `electrical` input matches one-to-one.
- **Variable-speed fans and pumps** (`energyplus.variable_speed`): CRAH, CDU and plant-loop flow follow heat at the design ΔT, floored at `min_flow_fraction`. Power fraction = x (c + (1 − c) x²), with x the flow fraction and c the share of design pressure held by the control setpoint (c = 0 is the pure cube law). The plant pumps use the same law through the `Pump:VariableSpeed` part-load curve. Motor and drive efficiency are held constant, which is optimistic at very low speed. Dry-cooler loop pumps stay at design flow.
- **Chiller curves** come from the EnergyPlus 25.2 `AirCooledChiller.idf` dataset (Carrier 30XA500, reference COP 2.9), in `dcplant/data/`.

Sizing rules inside the model:

- **Economizer HX UA.** Balanced counterflow with NTU = ΔT / approach, so the HX delivers the plant setpoint when the dry cooler makes water at setpoint − approach.
- **Dry cooler.** Rated at that water temperature, with entering air at setpoint − HX approach − dry-cooler approach. Fan power and air flow are autosized by EnergyPlus (fan = 0.0105 × capacity, Engineering Reference 10.7.26). The rating wet-bulb, which only sets air humidity for a dry coil, comes from the EPW: median RH near the rating dry-bulb, then the Stull (2011) wet-bulb formula.
- **Chiller capacity.** The load divided by the capacity curve at the hotter of the design dry-bulb and the EPW's hottest hour. A chiller sized only at the 0.4% design value falls short in the hours above it, and with a constant load the loop temperature then runs away.
- **Economizer enable.** An hourly outdoor-air lockout computed from the EPW, as a BMS would apply it: on when OA + dry-cooler approach ≤ plant return − minimum HX ΔT. A fixed schedule is used because EnergyPlus's `CoolingDifferentialOnOff` control did not converge here: it switches on a condenser temperature that changes when it switches.

PUE is reported as **cooling-only PUE** = (IT + cooling energy) / IT energy. With an `electrical` section, a second PUE includes the UPS and distribution losses. Lighting, ventilation, generator heaters and other facility loads are not modeled, so a full-facility PUE would be higher.

## Example results

Real output from `python scripts/run_examples.py` (EnergyPlus 25.2, TMY3 weather). All cases: 40 racks × 50 kW = 2 MW IT, constant all year, the assumptions in `inputs/example.yaml`. "Liquid" cases put 70% of IT heat into a 35 °C TCS loop fed by 32 °C facility water; the remaining air heat goes to 18 °C chilled water. "Air only" puts all heat into the 18 °C chilled-water plant.

| Case | Liquid | Design DB (°C) | PUE (cooling only) | Chillers (MWh) | Dry cooler fans (MWh) | Plant pumps (MWh) | CRAH fans + CDU pumps (MWh) | CDU plant economizer-only (h) | CRAH plant economizer-only (h) |
|---|---|---|---|---|---|---|---|---|---|
| San Francisco | 70% | 28.3 | 1.072 | 567 | 122 | 178 | 386 | 8,672 | 1,929 |
| San Francisco | 0% | 28.3 | 1.187 | 1,874 | 153 | 244 | 1,008 | – | 1,929 |
| Chicago | 70% | 33.3 | 1.079 | 730 | 101 | 174 | 386 | 7,916 | 4,413 |
| Chicago | 0% | 33.3 | 1.201 | 2,192 | 88 | 229 | 1,008 | – | 4,413 |
| Tampa | 70% | 33.6 | 1.142 | 1,815 | 119 | 159 | 386 | 5,496 | 507 |
| Tampa | 0% | 33.6 | 1.356 | 5,015 | 35 | 178 | 1,008 | – | 507 |

In every case both plants held their supply setpoint in all 8,760 hours, and EnergyPlus reported no severe errors.

Checks on these results:

- **PUE falls with liquid capture in every climate**, mostly because the 32 °C facility water can be made by a dry cooler most of the year, while 18 °C chilled water needs the chiller whenever OA is above about 11 °C.
- **PUE rises from San Francisco to Chicago to Tampa.** San Francisco is mild all year but rarely below 11 °C, so its CRAH plant has fewer economizer-only hours than Chicago's; its 32 °C liquid loop is on economizer almost all year. Tampa is warm and humid, and neither loop gets many economizer hours.
- **Economizer hours match a hand count.** Economizer-only hours should be close to the hours with OA ≤ supply − HX approach − dry-cooler approach. San Francisco liquid: 8,685 h by hand (OA ≤ 25 °C) vs. 8,672 h simulated. San Francisco air: 1,872 h by hand (OA ≤ 11 °C) vs. 1,929 h simulated.
- **CRAH fan energy matches by hand.** Air only: 2,000 kW / (1.006 × 12) / 1.2 = 138 m³/s; × 500 Pa / 0.6 = 115 kW; × 8,760 h = 1,008 MWh.

The Chicago and Tampa runs print one informational EnergyPlus warning many times: the CRAH-plant chiller sees outdoor air below 0 °C. It is trimming a numerical residual below 0.1% of the load. In Chicago that is 0.43 MWh of the 730 MWh chiller total with liquid cooling, and 1.45 of 2,192 MWh air only.

## Part-load IT profile

`inputs/san_francisco_70pct_liquid_part_load.yaml` is the San Francisco 70% liquid case with an hourly IT profile from LBNL's [shape_maker](https://github.com/LBNL-DataCenter-CoE/shape_maker). The `business_high_diurnal` shape was generated with `l0` 0.6 and seed 42, and the resulting CSV is committed in `inputs/profiles/`. Its hourly fraction runs from 0.54 to 0.87, with a mean of 0.63. The shape is an assumption chosen to show part-load effects, not data from a real site.

How shape_maker builds a profile (from its source, `shape_maker/load_shapes.py`):
- **Base and target:** `l0` is the target annual mean load. shape_maker lowers the overnight base load so the peaks bring the mean back up to about `l0`. In practice the mean lands 0–5% above `l0`: at `l0` 0.6, flat averages 0.600 and business high diurnal 0.631.
- **Daily shapes:**
  - `business` styles peak on weekdays from 8 am to 5 pm, with flat weekends and holidays.
  - `customer` styles peak every day from 4 to 9 pm.
  - The peak is 1.1 × `l0`, or 1.35 × `l0` for the `high` styles. It varies ±5% from day to day, with one-hour S-shaped ramps on each side.
- **Noise:** independent uniform noise every 15 minutes. Each day draws its noise amplitude as 3–7% of the base load (`low_noise`) or 12–18% (`high_noise`). The 15-minute values are averaged to hours.
- **Calendar:** the profile starts on Wednesday 1 January 2025, so weekdays follow that calendar, not the weather file's.

![One week of each shape_maker profile](docs/img/profile_week.svg)

![A year of the example profile](docs/img/profile_year.svg)

To make another profile, install shape_maker (`pip install -e ".[profiles]"`) and run `python scripts/make_load_profile.py OUT.csv --style ... --l0 ... --seed ...`. Or put a `shape_maker:` block in the input to generate the profile at run time. The core tool does not need shape_maker: any 8760-value CSV works.

| Case | Mean IT load | PUE (cooling only) | IT (MWh) | Chillers (MWh) | Dry cooler fans (MWh) | Plant pumps (MWh) | CRAH fans + CDU pumps (MWh) | CDU plant economizer-only (h) | CRAH plant economizer-only (h) |
|---|---|---|---|---|---|---|---|---|---|
| San Francisco, 70% liquid | 100% | 1.072 | 17,520 | 567 | 122 | 178 | 386 | 8,672 | 1,929 |
| San Francisco, 70% liquid, part load | 63% | 1.089 | 11,064 | 321 | 99 | 178 | 386 | 8,725 | 4,438 |

Both plants held setpoint in all 8,760 hours, with no EnergyPlus warnings or severe errors.

- **IT energy matches the profile:** 2,000 kW × 0.6315 mean × 8,760 h = 11,064 MWh.
- **Chiller energy falls 43%** for a 37% drop in IT energy. At constant flow, a smaller load means cooler return water, so the economizer HX carries the whole load at warmer outdoor temperatures. CRAH-plant economizer-only hours rise from 1,929 to 4,438.
- **PUE rises at part load** (1.072 to 1.089) because fans and pumps stay at design flow: 564 MWh of fixed load spread over less IT energy. These runs use constant flow, so this rise is an upper bound. With `energyplus.variable_speed`, fan and pump power follows the load (see the 90.4 MLC section).

### Profile sweep

`python scripts/run_profile_sweep.py` runs 106 year-long cases into `runs/sweep/summary.csv`:
- **Main matrix:** all five shape_maker diurnal styles × `l0` 0.4, 0.6 and 0.8 × the six example cases.
- **Baselines:** the six cases at constant 100% IT.
- **Noise and seed checks:** five more runs each, San Francisco 70% liquid.

All runs use constant-flow fans and pumps.

![Cooling-only PUE vs mean IT load](docs/img/pue_vs_mean_load.svg)

- **Mean IT load sets the PUE.** Within one case and `l0`, the five load shapes differ by at most 0.010 in PUE (Tampa air only, `l0` 0.4).
- **PUE rises as the load falls.** For example, San Francisco air only goes from 1.187 at 100% load to about 1.27 at a 40% mean, because the fixed fan and pump power is spread over less IT energy.
- **Noise level and random seed barely matter.** Each changes PUE by less than 0.0001.

## ASHRAE 90.4 annualized MLC (screening)

`python scripts/annualized_mlc.py` runs each example case at constant 25%, 50%, 75% and 100% IT and computes the annualized MLC in the form of 90.4-2025 Equation 6.5: the sum of the four annual cooling energies divided by 2.5 × 8,760 h × design IT power. The model covers only the process cooling segment, so compare it with the **process cooling segment** column of Table 6.5, not the maximum annualized MLC. The script runs four variants, layering `inputs/mlc_assumptions.yaml` onto each input. The losses there just meet 90.4 Table 8.6. The variable-speed settings are assumptions.

| Case | Base | + variable speed | + UPS and distribution losses | Both |
|---|---|---|---|---|
| San Francisco, 70% liquid | 0.089 | 0.061 | 0.115 | 0.078 |
| San Francisco, air only | 0.222 | 0.153 | 0.249 | 0.171 |
| Chicago, 70% liquid | 0.099 | 0.071 | 0.128 | 0.091 |
| Chicago, air only | 0.245 | 0.178 | 0.274 | 0.198 |
| Tampa, 70% liquid | 0.161 | 0.128 | 0.208 | 0.165 |
| Tampa, air only | 0.405 | 0.330 | 0.452 | 0.367 |

![Annualized MLC by case](docs/img/mlc_by_case.svg)

The chart shows the "both" column. Add a city's process cooling limit from Table 6.5 with `python scripts/plot_results.py --limit san_francisco=X ...`. `--reuse` reads finished runs instead of running them again. The script also writes `runs/mlc/summary.csv`.

All 96 runs held their plant setpoints in every hour with no severe errors. Two things this does not establish:
- **Compliance.** This is not a 90.4 compliance calculation.
- **Rack inlet conditions.** 90.4 Section 6.5.2(e) requires rack inlet conditions inside the recommended envelope for more than 8,460 h. There is no room air model, so this is not checked.

The chiller curves are clamped at 10 °C leaving water (see Limitations). That is the largest remaining conservatism for the chiller-heavy Tampa cases.

## Limitations

- **Fixed fluid properties** in the sizing step. Accuracy is fine for 20–40 °C water and sea-level air. Altitude is not corrected.
- **Header only.** Branch piping, CDU-to-rack piping, and fittings are not sized.
- **IT load is 100% all year** unless a `load_profile` is given. Fans and pumps run at design flow unless `energyplus.variable_speed` is given.
- **No zone air model.** The air heat is a plant load at the chilled-water temperature. Room air temperatures, rack inlet conditions, CRAH coil performance and air-side economizers are not modeled.
- **Electrical losses are efficiency tables,** not a single-line model. Feeder and branch losses are part of the distribution efficiency. Mechanical-load distribution losses (90.4 Section 8.4.1) are not modeled.
- **Chiller curves are clamped to their data range:** leaving water 4.4–10 °C and condenser air 29.4–46.1 °C. The chillers here leave water at 18–32 °C, so they are modeled at their 10 °C performance, which is conservative (warmer leaving water would give a higher COP). Below 29.4 °C outdoor air, chiller performance is held at the 29.4 °C value.
- **Separate plants and dry coolers** for liquid and air heat. A real site may share dry coolers or use a series arrangement.
- **CDU primary-side ΔT** is taken equal to the TCS ΔT.
- **Liquid-capture heat** is treated as a CDU load. Immersion and rear-door architectures are out of scope.

## Pipe data

`dcplant/data/pipe_schedule_40.csv` is the Schedule 40 table (NPS 1/8 to 24 in: OD, wall, ID), from The Engineering ToolBox, [ansi-steel-pipes-d_305](https://www.engineeringtoolbox.com/ansi-steel-pipes-d_305.html). That page cites ASTM A53, not ASME B36.10M.

I checked the table against ASME B36.10M Schedule 40 dimensions. Wall and ID are rounded to 0.01 in; the standard gives them to 0.001 in. The difference is negligible for screening-level velocity and pressure drop.

## Credits and licenses

- Code: MIT, © Eric Martin.
- Chiller curves: EnergyPlus `DataSets/AirCooledChiller.idf`, redistributed under the EnergyPlus license (BSD-style; full license text in `dcplant/data/LICENSE-EnergyPlus.txt`). That file states the curves come from manufacturer catalog data.
- Example IT load profile: generated with [shape_maker](https://github.com/LBNL-DataCenter-CoE/shape_maker) (© The Regents of the University of California, through Lawrence Berkeley National Laboratory). shape_maker is an optional dependency and is not redistributed here.
- Wet-bulb: R. Stull, "Wet-Bulb Temperature from Relative Humidity and Air Temperature," *J. Appl. Meteor. Climatol.* 50 (2011), 2267–2269.
