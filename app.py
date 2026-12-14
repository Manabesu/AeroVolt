import os
import re
from datetime import datetime
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from src.db import (
    delete_operational_area,
    export_excel_bytes,
    get_latest_graph_series,
    init_db,
    list_operational_areas,
    save_operational_area,
    save_snapshot,
)
from src.forecasting import CLUSTERS, IST, forecast_cluster_snapshot, get_model_status
from src.grid_control import CLUSTER_FEEDERS, CLUSTER_LOCAL_BUSES, HAS_PANDAPOWER, simulate_and_mitigate

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DASHBOARD_HTML = os.path.join(BASE_DIR, "static", "index.html")
ROOT_PATH = os.getenv("ROOT_PATH", "").rstrip("/")

app = FastAPI(
    title="AeroVolt Bhubaneswar Grid API (30-Min LSTM-GRU + 10-Bus AC)",
    root_path=ROOT_PATH,
)
BUILTIN_CLUSTERS = set(CLUSTERS.keys())


class OperationalAreaIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    area_type: str = Field(default="High_PV_Res")
    lat: float = Field(default=20.2961, ge=-90.0, le=90.0)
    lon: float = Field(default=85.8245, ge=-180.0, le=180.0)
    installed_pv_kw: float = Field(default=1500.0, gt=0.0, le=50000.0)
    base_load_kw: float = Field(default=1400.0, gt=0.0, le=50000.0)
    tx_mva: float = Field(default=5.0, gt=0.1, le=100.0)
    r_ohm_km: float = Field(default=0.45, gt=0.05, le=2.0)
    bess_max_kw: float = Field(default=600.0, ge=0.0, le=20000.0)
    feeder_buses: list[str] = Field(default_factory=list)


def _register_area_in_memory(area: dict) -> None:
    cid = area["cluster_id"]
    CLUSTERS[cid] = {
        "lat": float(area["lat"]),
        "lon": float(area["lon"]),
        "installed_pv_kw": float(area["installed_pv_kw"]),
        "base_load_kw": float(area["base_load_kw"]),
        "type": area["area_type"],
        "tx_mva": float(area["tx_mva"]),
        "r_ohm_km": float(area["r_ohm_km"]),
        "bess_mwh": float(area["bess_mwh"]),
        "bess_max_kw": float(area["bess_max_kw"]),
    }
    CLUSTER_FEEDERS[cid] = {
        "installed_pv_kw": float(area["installed_pv_kw"]),
        "tx_mva": float(area["tx_mva"]),
        "r_ohm_km": float(area["r_ohm_km"]),
        "bess_mwh": float(area["bess_mwh"]),
        "bess_max_kw": float(area["bess_max_kw"]),
    }
    CLUSTER_LOCAL_BUSES[cid] = (float(area["lat"]), float(area["lon"]), area["feeder_buses"])


def _ensure_cluster_loaded(cluster_id: str) -> None:
    if cluster_id in CLUSTERS:
        return
    for area in list_operational_areas():
        _register_area_in_memory(area)


init_db()
for _saved_area in list_operational_areas():
    _register_area_in_memory(_saved_area)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def serve_dashboard():
    if not os.path.exists(DASHBOARD_HTML):
        raise HTTPException(status_code=404, detail="Dashboard HTML not found")
    return FileResponse(DASHBOARD_HTML, media_type="text/html")


@app.get("/api/health")
def health_check():
    type_labels = {
        "High_PV_Res": "Residential",
        "IT_Mixed": "IT & Mixed",
        "Commercial": "Commercial",
        "Industrial": "Industrial",
    }
    custom_ids = {a["cluster_id"]: a["name"] for a in list_operational_areas()}
    cluster_meta = []
    for cid, cfg in CLUSTERS.items():
        display_name = custom_ids.get(cid, cid.replace("_", " "))
        t_label = type_labels.get(cfg["type"], cfg["type"])
        pv_mw = cfg["installed_pv_kw"] / 1000.0
        cluster_meta.append({
            "id": cid,
            "name": display_name,
            "role": f"{t_label} · {pv_mw:.2f} MW PV · {cfg['tx_mva']} MVA",
            "lat": cfg["lat"],
            "lon": cfg["lon"],
            "installed_pv_kw": cfg["installed_pv_kw"],
            "base_load_kw": cfg["base_load_kw"],
            "tx_mva": cfg["tx_mva"],
            "custom": cid not in BUILTIN_CLUSTERS,
        })
    return {
        "status": "ok",
        "clusters": list(CLUSTERS.keys()),
        "cluster_meta": cluster_meta,
        "model": get_model_status(),
        "grid_solver": "pandapower" if HAS_PANDAPOWER else "distflow",
    }


@app.post("/api/substations")
def create_substation_area(body: OperationalAreaIn):
    slug = re.sub(r"[^A-Za-z0-9]+", "_", body.name.strip()).strip("_")
    if not slug:
        raise HTTPException(status_code=400, detail="Invalid substation name")
    if slug in BUILTIN_CLUSTERS:
        raise HTTPException(status_code=409, detail=f"Built-in substation '{slug}' already exists")

    buses = [b.strip() for b in body.feeder_buses if b.strip()][:9]
    while len(buses) < 9:
        buses.append(f"Feeder Zone {len(buses) + 1}")

    area = {
        "cluster_id": slug,
        "name": body.name.strip(),
        "area_type": body.area_type,
        "lat": body.lat,
        "lon": body.lon,
        "installed_pv_kw": body.installed_pv_kw,
        "base_load_kw": body.base_load_kw,
        "tx_mva": body.tx_mva,
        "r_ohm_km": body.r_ohm_km,
        "bess_mwh": round(body.bess_max_kw / 450.0, 2),
        "bess_max_kw": body.bess_max_kw,
        "feeder_buses": buses,
        "created_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_operational_area(area)
    _register_area_in_memory(area)
    return {"status": "created", "cluster_id": slug, "area": area}


@app.delete("/api/substations/{cluster_id}")
def remove_substation_area(cluster_id: str):
    if cluster_id in BUILTIN_CLUSTERS:
        raise HTTPException(status_code=400, detail="Cannot delete built-in substation")
    deleted = delete_operational_area(cluster_id)
    CLUSTERS.pop(cluster_id, None)
    CLUSTER_FEEDERS.pop(cluster_id, None)
    CLUSTER_LOCAL_BUSES.pop(cluster_id, None)
    if not deleted:
        raise HTTPException(status_code=404, detail="Custom operational area not found")
    return {"status": "deleted", "cluster_id": cluster_id}


@app.get("/api/substation/{cluster_id}")
def get_substation_state(cluster_id: str, scenario: str = "live"):
    _ensure_cluster_loaded(cluster_id)
    if cluster_id not in CLUSTERS:
        raise HTTPException(status_code=404, detail=f"Unknown cluster: {cluster_id}")

    snap = forecast_cluster_snapshot(cluster_id, scenario=scenario)
    power = snap["power"]

    grid_res = simulate_and_mitigate(
        cluster_name=cluster_id,
        gross_load_kw=power["total_demand_kw"],
        pv_gen_kw=power["total_produced_kw"],
        pred_p10_15m_kw=power["pred_p10_15m_kw"],
    )

    mode_tag = "Live" if snap["live_api"] else "Sim"
    if scenario == "sunny":
        mode_tag = "Noon Surplus"
    elif scenario == "cloud":
        mode_tag = "Cloud Shock"

    payload = {
        "source": f"AeroVolt Backend ({mode_tag} • LSTM-GRU 30m)",
        "cluster_id": cluster_id,
        "timestamp_ist": snap["timestamp_ist"],
        "model_arch": snap["model_arch"],
        "weather": snap["weather"],
        "power": power,
        "grid": {
            "health_status": grid_res["health_status"],
            "substation_p_kw": grid_res["substation_p_kw"],
            "substation_q_kvar": grid_res["substation_q_kvar"],
            "power_factor": grid_res["power_factor"],
            "feeder_i_a": grid_res["feeder_i_a"],
            "trafo_load_pct": grid_res["trafo_load_pct"],
            "line_loss_kw": grid_res["line_loss_kw"],
            "flow_direction": grid_res["flow_direction"],
            "oltc_tap": grid_res["oltc_tap"],
            "bess_dispatch_kw": grid_res["bess_dispatch_kw"],
            "inverter_q_kvar": grid_res["inverter_q_kvar"],
            "ev_hvac_shift_kw": grid_res["ev_hvac_shift_kw"],
            "bus_names": grid_res["bus_names"],
            "bus_coords": grid_res["bus_coords"],
            "solver": grid_res["solver"],
            "vm_base_pu": [round(float(v), 4) for v in grid_res["vm_base_pu"]],
            "vm_ctrl_pu": [round(float(v), 4) for v in grid_res["vm_ctrl_pu"]],
            "operator_prompts": grid_res["operator_prompts"],
        },
        "nowcast": snap["nowcast"],
    }
    payload["snapshot_id"] = save_snapshot(payload, scenario=scenario)
    return payload


@app.get("/api/db/graphs/{cluster_id}")
def get_db_graphs(cluster_id: str, scenario: str = "live"):
    _ensure_cluster_loaded(cluster_id)
    if cluster_id not in CLUSTERS:
        raise HTTPException(status_code=404, detail=f"Unknown cluster: {cluster_id}")
    series = get_latest_graph_series(cluster_id, scenario=scenario)
    if not series:
        raise HTTPException(status_code=404, detail="No stored snapshots yet for this cluster/scenario")
    return series


@app.get("/api/db/export")
def export_db_excel(cluster_id: str | None = None):
    if cluster_id:
        _ensure_cluster_loaded(cluster_id)
        if cluster_id not in CLUSTERS:
            raise HTTPException(status_code=404, detail=f"Unknown cluster: {cluster_id}")
    xlsx_bytes = export_excel_bytes(cluster_id=cluster_id)
    filename = f"aerovolt_{cluster_id}.xlsx" if cluster_id else "aerovolt_all_substations.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
    )
