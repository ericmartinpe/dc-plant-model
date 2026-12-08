"""Fluid properties and unit conversions. All values are fixed (not temperature-dependent) for v1."""

# Water (liquid loop), approximately 20-40 C
CP_WATER_KJ_KGK = 4.18
RHO_WATER_KG_M3 = 1000.0
MU_WATER_PA_S = 0.00089  # dynamic viscosity at ~25 C

# Air, sea level, ~20 C
CP_AIR_KJ_KGK = 1.006
RHO_AIR_KG_M3 = 1.2

# Commercial steel pipe absolute roughness (m)
PIPE_ROUGHNESS_M = 0.000045

# Unit conversions
GPM_PER_M3_S = 15850.3
CFM_PER_M3_S = 2118.88
IN_TO_M = 0.0254
