import streamlit as st
import pandas as pd
import numpy as np
import pydeck as pdk
import altair as alt
from math import radians, sin, cos, asin, sqrt
from streamlit_folium import st_folium  # only used for click capture
import folium

st.set_page_config(page_title="Heating Demand — Fast Interactive Map", layout="wide")

# -----------------------------
# Constants
# -----------------------------
DATA_PATH_DEFAULT = "/mnt/data/locations_with_fmy_temps_ssp585_2080_merged.csv"
MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
BASELINE_MONTHS = [f"baseline_{m}" for m in MONTHS]
DAYS_IN_MONTH = [31,28,31,30,31,30,31,31,30,31,30,31]

# -----------------------------
# Helper functions
# -----------------------------
@st.cache_data
def load_data(path) -> pd.DataFrame:
    df = pd.read_csv(path)
    for col in ["Latitude","Longitude","Year"] + BASELINE_MONTHS + MONTHS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df

def degree_days(setpoint_c, monthly_t):
    delta = np.maximum(0.0, setpoint_c - monthly_t)
    return delta * np.array(DAYS_IN_MONTH)

def monthly_heating_kwh(hdd_days, area_m2, u_value, hours_per_day, system_eff):
    UA = area_m2 * u_value
    return hdd_days * hours_per_day * UA / 1000.0 / max(system_eff, 1e-6)

def yearly_total(arr): 
    return float(np.nansum(arr))

def haversine_km(lat1, lon1, lat2, lon2):
    lon1, lat1, lon2, lat2 = map(radians,[lon1,lat1,lon2,lat2])
    dlon, dlat = lon2-lon1, lat2-lat1
    a = sin(dlat/2)**2 + cos(lat1)*cos(lat2)*sin(dlon/2)**2
    return 6371.0*2*asin(sqrt(a))

def find_nearest(df, lat, lon):
    dists = df.apply(lambda r: haversine_km(lat, lon, r["Latitude"], r["Longitude"]), axis=1)
    return dists.idxmin()

# -----------------------------
# Sidebar inputs
# -----------------------------
st.sidebar.header("Data source")
use_upload = st.sidebar.radio("Choose data", ["Use default", "Upload CSV"]) == "Upload CSV"
user_file = st.sidebar.file_uploader("Upload CSV", type=["csv"]) if use_upload else None
df = load_data(user_file if user_file else DATA_PATH_DEFAULT)

st.sidebar.header("Building parameters")
area_m2 = st.sidebar.number_input("Floor area [m²]", 10.0, 5000.0, 120.0)
setpoint_c = st.sidebar.number_input("Heating setpoint [°C]", 10.0, 25.0, 20.0)
u_value = st.sidebar.number_input("U-value [W/m²·K]", 0.1, 5.0, 0.9)
system_eff = st.sidebar.number_input("System efficiency [-]", 0.1, 1.5, 0.9)
hours_per_day = st.sidebar.number_input("Heating hours/day", 1.0, 24.0, 24.0)
int_gain_equiv = st.sidebar.number_input("Internal gains offset [°C]", 0.0, 5.0, 0.0)

st.sidebar.header("Scenario & Year")
scenarios = sorted(df["Scenario"].astype(str).unique())
years = sorted(df["Year"].dropna().astype(int).unique())
sel_scenario = st.sidebar.selectbox("Scenario", scenarios)
sel_year = st.sidebar.selectbox("Year", years)
df_view = df[(df["Scenario"]==sel_scenario)&(df["Year"]==sel_year)]
if df_view.empty:
    st.stop()

# -----------------------------
# Map + location selection
# -----------------------------
st.title("Heating Demand — Interactive Map + Monthly Results")

if "selected_location" not in st.session_state:
    st.session_state["selected_location"] = df_view["Location"].iloc[0]

left, right = st.columns([1.2,1.0])

with left:
    st.subheader("Click near a city to select")

    # Use Folium for clicks but smaller markers and cached base map
    m = folium.Map(
        location=[df_view["Latitude"].mean(), df_view["Longitude"].mean()],
        zoom_start=4, tiles="cartodbpositron"
    )
    for _, r in df_view.iterrows():
        folium.CircleMarker(
            [r["Latitude"], r["Longitude"]],
            radius=4,  # smaller, scales visually better
            fill=True, fill_opacity=0.85,
            color="#e34a33" if r["Location"] == st.session_state["selected_location"] else "#2b8cbe",
            tooltip=r["Location"]
        ).add_to(m)

    map_event = st_folium(m, height=500, width=None)

    if map_event and map_event.get("last_clicked"):
        lat, lon = map_event["last_clicked"]["lat"], map_event["last_clicked"]["lng"]
        idx = find_nearest(df_view, lat, lon)
        st.session_state["selected_location"] = df_view.loc[idx, "Location"]

with right:
    st.subheader("Or select from list")
    locs = df_view["Location"].tolist()
    sel_loc = st.selectbox("Location", locs, index=locs.index(st.session_state["selected_location"]))
    st.session_state["selected_location"] = sel_loc
    row = df_view[df_view["Location"]==sel_loc].iloc[0]
    st.markdown(f"**Scenario:** {sel_scenario} | **Year:** {sel_year}")
    st.markdown(f"**Lat/Lon:** {row['Latitude']:.3f}, {row['Longitude']:.3f}")

# -----------------------------
# Heating demand calculations
# -----------------------------
t_base = row[BASELINE_MONTHS].to_numpy(float)
t_delta = row[MONTHS].to_numpy(float)
t_future = t_base + t_delta  # ✅ baseline + delta always
t_today = t_base

# quick sanity check
st.info(f"**Temperature check (Feb):** baseline_Feb={t_base[1]:.2f} °C, ΔFeb={t_delta[1]:.2f} °C → future_Feb={t_future[1]:.2f} °C")

eff_set = max(0.0, setpoint_c - int_gain_equiv)
hdd_today = degree_days(eff_set, t_today)
hdd_future = degree_days(eff_set, t_future)

e_today = monthly_heating_kwh(hdd_today, area_m2, u_value, hours_per_day, system_eff)
e_future = monthly_heating_kwh(hdd_future, area_m2, u_value, hours_per_day, system_eff)

results = pd.DataFrame({
    "Month": MONTHS,
    "Heating demand today [kWh]": np.round(e_today,2),
    "Heating demand future [kWh]": np.round(e_future,2)
})

tot_today = yearly_total(e_today)
tot_future = yearly_total(e_future)
delta_abs = tot_future - tot_today
delta_pct = 100*delta_abs/tot_today if tot_today>0 else np.nan

# -----------------------------
# Results display
# -----------------------------
st.markdown("---")
st.subheader(f"Results — {sel_loc}")
cols = st.columns(3)
cols[0].metric("Annual demand today [kWh]", f"{tot_today:,.0f}")
cols[1].metric(f"Annual demand future [kWh]", f"{tot_future:,.0f}")
cols[2].metric("Change", f"{delta_abs:,.0f}", f"{delta_pct:+.1f}%")

st.dataframe(results, hide_index=True, use_container_width=True)

# Grouped bar chart
plot_df = results.melt(id_vars="Month", var_name="Case", value_name="kWh")
chart = (
    alt.Chart(plot_df)
    .mark_bar(width=20)
    .encode(
        x=alt.X("Month:N", sort=MONTHS),
        y=alt.Y("kWh:Q", title="Heating demand [kWh]"),
        color="Case:N",
        xOffset="Case:N",
        tooltip=["Month","Case","kWh"]
    )
    .properties(height=400)
)
st.altair_chart(chart, use_container_width=True)

# -----------------------------
# Debug temperatures
# -----------------------------
st.markdown("### 🔍 Debug: Temperatures used")
debug = pd.DataFrame({
    "Month": MONTHS,
    "Baseline [°C]": t_base,
    "Delta [°C]": t_delta,
    "Future used [°C]": t_future
})
st.dataframe(debug, hide_index=True, use_container_width=True)
st.caption("Future = Baseline + Delta (e.g. February → baseline_Feb + Feb)")
