import json
import os
import sqlite3
from io import BytesIO
from xml.sax.saxutils import escape
import zipfile

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCAL_DB_DIR = os.path.join(BASE_DIR, "data")


def _resolve_db_path() -> str:
    try:
        os.makedirs(LOCAL_DB_DIR, exist_ok=True)
        test_path = os.path.join(LOCAL_DB_DIR, ".write_test")
        with open(test_path, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(test_path)
        return os.path.join(LOCAL_DB_DIR, "aerovolt_timeseries.db")
    except OSError:
        return "/tmp/aerovolt_timeseries.db"


DB_PATH = _resolve_db_path()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS telemetry_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recorded_at_ist TEXT NOT NULL,
                cluster_id TEXT NOT NULL,
                scenario TEXT NOT NULL,
                source TEXT NOT NULL,
                model_arch TEXT NOT NULL,
                temp_c REAL,
                ghi_wm2 REAL,
                cloud_pct REAL,
                upwind_cloud_pct REAL,
                rain_prob_pct REAL,
                total_produced_kw REAL,
                total_demand_kw REAL,
                pred_p10_15m_kw REAL,
                pred_p50_15m_kw REAL,
                pred_p90_15m_kw REAL,
                worst_drop_15m_pct REAL,
                health_status TEXT,
                substation_p_kw REAL,
                substation_q_kvar REAL,
                power_factor REAL,
                feeder_i_a REAL,
                trafo_load_pct REAL,
                line_loss_kw REAL,
                bess_dispatch_kw REAL,
                inverter_q_kvar REAL,
                ev_hvac_shift_kw REAL,
                oltc_tap INTEGER,
                bus_names_json TEXT NOT NULL,
                vm_base_json TEXT NOT NULL,
                vm_ctrl_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_snapshots_cluster_time
                ON telemetry_snapshots (cluster_id, scenario, id DESC);

            CREATE TABLE IF NOT EXISTS nowcast_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id INTEGER NOT NULL,
                recorded_at_ist TEXT NOT NULL,
                cluster_id TEXT NOT NULL,
                scenario TEXT NOT NULL,
                step_idx INTEGER NOT NULL,
                lead TEXT NOT NULL,
                time_ist TEXT NOT NULL,
                ghi_wm2 REAL,
                pv_p10_kw REAL,
                pv_p50_kw REAL,
                pv_p90_kw REAL,
                cloud_pct REAL,
                rain_pct REAL,
                weather TEXT,
                gross_load_kw REAL,
                net_grid_kw REAL,
                ramp_alert INTEGER,
                grid_action TEXT,
                FOREIGN KEY (snapshot_id) REFERENCES telemetry_snapshots(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_nowcast_snapshot
                ON nowcast_points (snapshot_id, step_idx);

            CREATE TABLE IF NOT EXISTS operational_areas (
                cluster_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                area_type TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                installed_pv_kw REAL NOT NULL,
                base_load_kw REAL NOT NULL,
                tx_mva REAL NOT NULL,
                r_ohm_km REAL NOT NULL,
                bess_mwh REAL NOT NULL,
                bess_max_kw REAL NOT NULL,
                feeder_buses_json TEXT NOT NULL,
                created_at_ist TEXT NOT NULL
            );
            """
        )


def save_operational_area(area: dict) -> None:
    init_db()
    with _connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO operational_areas (
                cluster_id, name, area_type, lat, lon,
                installed_pv_kw, base_load_kw, tx_mva, r_ohm_km,
                bess_mwh, bess_max_kw, feeder_buses_json, created_at_ist
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                area["cluster_id"],
                area["name"],
                area["area_type"],
                float(area["lat"]),
                float(area["lon"]),
                float(area["installed_pv_kw"]),
                float(area["base_load_kw"]),
                float(area["tx_mva"]),
                float(area["r_ohm_km"]),
                float(area["bess_mwh"]),
                float(area["bess_max_kw"]),
                json.dumps(area["feeder_buses"]),
                area["created_at_ist"],
            ),
        )


def list_operational_areas() -> list[dict]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM operational_areas ORDER BY created_at_ist ASC").fetchall()
    return [
        {
            "cluster_id": r["cluster_id"],
            "name": r["name"],
            "area_type": r["area_type"],
            "lat": r["lat"],
            "lon": r["lon"],
            "installed_pv_kw": r["installed_pv_kw"],
            "base_load_kw": r["base_load_kw"],
            "tx_mva": r["tx_mva"],
            "r_ohm_km": r["r_ohm_km"],
            "bess_mwh": r["bess_mwh"],
            "bess_max_kw": r["bess_max_kw"],
            "feeder_buses": json.loads(r["feeder_buses_json"]),
            "created_at_ist": r["created_at_ist"],
        }
        for r in rows
    ]


def delete_operational_area(cluster_id: str) -> bool:
    init_db()
    with _connect() as conn:
        cur = conn.execute("DELETE FROM operational_areas WHERE cluster_id = ?", (cluster_id,))
    return cur.rowcount > 0


def save_snapshot(payload: dict, scenario: str = "live") -> int:
    init_db()
    w = payload["weather"]
    p = payload["power"]
    g = payload["grid"]
    nowcast = payload.get("nowcast", [])

    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO telemetry_snapshots (
                recorded_at_ist, cluster_id, scenario, source, model_arch,
                temp_c, ghi_wm2, cloud_pct, upwind_cloud_pct, rain_prob_pct,
                total_produced_kw, total_demand_kw,
                pred_p10_15m_kw, pred_p50_15m_kw, pred_p90_15m_kw, worst_drop_15m_pct,
                health_status, substation_p_kw, substation_q_kvar, power_factor,
                feeder_i_a, trafo_load_pct, line_loss_kw,
                bess_dispatch_kw, inverter_q_kvar, ev_hvac_shift_kw, oltc_tap,
                bus_names_json, vm_base_json, vm_ctrl_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["timestamp_ist"],
                payload["cluster_id"],
                scenario,
                payload["source"],
                payload["model_arch"],
                w["temp_c"],
                w["ghi_wm2"],
                w["cloud_pct"],
                w["upwind_cloud_pct"],
                w["rain_prob_pct"],
                p["total_produced_kw"],
                p["total_demand_kw"],
                p["pred_p10_15m_kw"],
                p["pred_p50_15m_kw"],
                p["pred_p90_15m_kw"],
                p["worst_drop_15m_pct"],
                g["health_status"],
                g["substation_p_kw"],
                g["substation_q_kvar"],
                g["power_factor"],
                g["feeder_i_a"],
                g["trafo_load_pct"],
                g["line_loss_kw"],
                g["bess_dispatch_kw"],
                g["inverter_q_kvar"],
                g["ev_hvac_shift_kw"],
                g["oltc_tap"],
                json.dumps(g["bus_names"]),
                json.dumps(g["vm_base_pu"]),
                json.dumps(g["vm_ctrl_pu"]),
            ),
        )
        snapshot_id = cur.lastrowid

        conn.executemany(
            """
            INSERT INTO nowcast_points (
                snapshot_id, recorded_at_ist, cluster_id, scenario, step_idx,
                lead, time_ist, ghi_wm2, pv_p10_kw, pv_p50_kw, pv_p90_kw,
                cloud_pct, rain_pct, weather, gross_load_kw, net_grid_kw,
                ramp_alert, grid_action
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    snapshot_id,
                    payload["timestamp_ist"],
                    payload["cluster_id"],
                    scenario,
                    idx,
                    row["lead"],
                    row["time_ist"],
                    row["ghi_wm2"],
                    row["pv_p10_kw"],
                    row["pv_p50_kw"],
                    row["pv_p90_kw"],
                    row["cloud_pct"],
                    row["rain_pct"],
                    row["weather"],
                    row["gross_load_kw"],
                    row["net_grid_kw"],
                    1 if row["ramp_alert"] else 0,
                    row["grid_action"],
                )
                for idx, row in enumerate(nowcast)
            ],
        )
    return int(snapshot_id)


def get_latest_graph_series(cluster_id: str, scenario: str = "live") -> dict | None:
    init_db()
    with _connect() as conn:
        recent_snaps = conn.execute(
            """
            SELECT * FROM telemetry_snapshots
            WHERE cluster_id = ? AND scenario = ?
            ORDER BY id DESC LIMIT 4
            """,
            (cluster_id, scenario),
        ).fetchall()
        if not recent_snaps:
            return None

        snap = recent_snaps[0]
        pts = conn.execute(
            """
            SELECT lead, time_ist, ghi_wm2, pv_p10_kw, pv_p50_kw, pv_p90_kw,
                   cloud_pct, rain_pct, weather, gross_load_kw, net_grid_kw,
                   ramp_alert, grid_action
            FROM nowcast_points
            WHERE snapshot_id = ?
            ORDER BY step_idx ASC
            """,
            (snap["id"],),
        ).fetchall()

        total_rows = conn.execute("SELECT COUNT(*) FROM telemetry_snapshots").fetchone()[0]

    # Chronological past snapshots (oldest -> newest, excluding current)
    prior = list(reversed(recent_snaps[1:]))
    history = [
        {
            "label": r["recorded_at_ist"][11:16] if len(r["recorded_at_ist"]) >= 16 else "Past",
            "pv_kw": r["total_produced_kw"],
            "gross_load_kw": r["total_demand_kw"],
            "net_grid_kw": r["substation_p_kw"],
            "cloud_pct": r["cloud_pct"],
        }
        for r in prior
    ]

    # Pad up to 3 past points if DB has fewer than 3 prior snapshots yet
    pad_needed = max(0, 3 - len(history))
    if pad_needed > 0:
        padded = []
        for i in range(pad_needed, 0, -1):
            mins = i
            pv_est = round(max(0.0, snap["total_produced_kw"] * (1.0 - 0.008 * i)), 1)
            load_est = round(max(50.0, snap["total_demand_kw"] * (1.0 - 0.005 * i)), 1)
            padded.append({
                "label": f"-{mins}m",
                "pv_kw": pv_est,
                "gross_load_kw": load_est,
                "net_grid_kw": round(load_est - pv_est, 1),
                "cloud_pct": snap["cloud_pct"],
            })
        history = padded + history

    current_point = {
        "label": "Now",
        "time_ist": snap["recorded_at_ist"][11:16] if len(snap["recorded_at_ist"]) >= 16 else "Now",
        "pv_kw": snap["total_produced_kw"],
        "gross_load_kw": snap["total_demand_kw"],
        "net_grid_kw": snap["substation_p_kw"],
        "cloud_pct": snap["cloud_pct"],
    }

    return {
        "snapshot_id": snap["id"],
        "recorded_at_ist": snap["recorded_at_ist"],
        "cluster_id": snap["cluster_id"],
        "scenario": snap["scenario"],
        "db_total_snapshots": total_rows,
        "history": history,
        "current": current_point,
        "nowcast": [
            {
                "lead": r["lead"],
                "time_ist": r["time_ist"],
                "ghi_wm2": r["ghi_wm2"],
                "pv_p10_kw": r["pv_p10_kw"],
                "pv_p50_kw": r["pv_p50_kw"],
                "pv_p90_kw": r["pv_p90_kw"],
                "cloud_pct": r["cloud_pct"],
                "rain_pct": r["rain_pct"],
                "weather": r["weather"],
                "gross_load_kw": r["gross_load_kw"],
                "net_grid_kw": r["net_grid_kw"],
                "ramp_alert": bool(r["ramp_alert"]),
                "grid_action": r["grid_action"],
            }
            for r in pts
        ],
        "voltage": {
            "bus_names": json.loads(snap["bus_names_json"]),
            "vm_base_pu": json.loads(snap["vm_base_json"]),
            "vm_ctrl_pu": json.loads(snap["vm_ctrl_json"]),
        },
        "capacity": {
            "total_produced_kw": snap["total_produced_kw"],
            "total_demand_kw": snap["total_demand_kw"],
            "substation_p_kw": snap["substation_p_kw"],
            "bess_dispatch_kw": snap["bess_dispatch_kw"],
            "ev_hvac_shift_kw": snap["ev_hvac_shift_kw"],
        },
    }


def _col_letter(idx: int) -> str:
    res = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        res = chr(65 + rem) + res
    return res


def _build_sheet_xml(headers: list[str], rows: list[list]) -> str:
    all_rows = [headers] + rows
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    for r_idx, row in enumerate(all_rows, start=1):
        lines.append(f'<row r="{r_idx}">')
        for c_idx, val in enumerate(row, start=1):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                lines.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
            else:
                text = "" if val is None else str(val)
                lines.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(text)}</t></is></c>')
        lines.append("</row>")
    lines.append("</sheetData></worksheet>")
    return "".join(lines)


def export_excel_bytes(cluster_id: str | None = None) -> bytes:
    """Export stored time-series snapshots and nowcast points as a multi-sheet .xlsx workbook."""
    init_db()
    with _connect() as conn:
        if cluster_id:
            snaps = conn.execute(
                "SELECT * FROM telemetry_snapshots WHERE cluster_id = ? ORDER BY id DESC",
                (cluster_id,),
            ).fetchall()
            pts = conn.execute(
                "SELECT * FROM nowcast_points WHERE cluster_id = ? ORDER BY snapshot_id DESC, step_idx ASC",
                (cluster_id,),
            ).fetchall()
        else:
            snaps = conn.execute("SELECT * FROM telemetry_snapshots ORDER BY id DESC").fetchall()
            pts = conn.execute("SELECT * FROM nowcast_points ORDER BY snapshot_id DESC, step_idx ASC").fetchall()

    snap_headers = [
        "Snapshot_ID", "Recorded_IST", "Cluster", "Scenario", "Source",
        "Temp_C", "GHI_Wm2", "Cloud_Pct", "Upwind_Cloud_Pct", "Rain_Prob_Pct",
        "Solar_PV_kW", "Demand_kW", "P10_15m_kW", "P50_15m_kW", "P90_15m_kW",
        "Worst_Drop_15m_Pct", "Health", "Substation_P_kW", "Substation_Q_kVAR",
        "Power_Factor", "Feeder_I_A", "Trafo_Load_Pct", "Line_Loss_kW",
        "BESS_kW", "VoltVAR_kVAR", "EV_HVAC_Shift_kW", "OLTC_Tap",
    ]
    snap_rows = [
        [
            r["id"], r["recorded_at_ist"], r["cluster_id"], r["scenario"], r["source"],
            r["temp_c"], r["ghi_wm2"], r["cloud_pct"], r["upwind_cloud_pct"], r["rain_prob_pct"],
            r["total_produced_kw"], r["total_demand_kw"], r["pred_p10_15m_kw"], r["pred_p50_15m_kw"],
            r["pred_p90_15m_kw"], r["worst_drop_15m_pct"], r["health_status"], r["substation_p_kw"],
            r["substation_q_kvar"], r["power_factor"], r["feeder_i_a"], r["trafo_load_pct"],
            r["line_loss_kw"], r["bess_dispatch_kw"], r["inverter_q_kvar"], r["ev_hvac_shift_kw"],
            r["oltc_tap"],
        ]
        for r in snaps
    ]

    pt_headers = [
        "Snapshot_ID", "Recorded_IST", "Cluster", "Scenario", "Lead", "Time_IST",
        "GHI_Wm2", "PV_P10_kW", "PV_P50_kW", "PV_P90_kW", "Cloud_Pct", "Rain_Pct",
        "Weather", "Gross_Load_kW", "Net_Grid_kW", "Ramp_Alert", "Grid_Action",
    ]
    pt_rows = [
        [
            r["snapshot_id"], r["recorded_at_ist"], r["cluster_id"], r["scenario"],
            r["lead"], r["time_ist"], r["ghi_wm2"], r["pv_p10_kw"], r["pv_p50_kw"],
            r["pv_p90_kw"], r["cloud_pct"], r["rain_pct"], r["weather"], r["gross_load_kw"],
            r["net_grid_kw"], "YES" if r["ramp_alert"] else "NO", r["grid_action"],
        ]
        for r in pts
    ]

    bus_headers = ["Snapshot_ID", "Recorded_IST", "Cluster", "Bus_Name", "Base_pu", "Mitigated_pu"]
    bus_rows = []
    for r in snaps:
        names = json.loads(r["bus_names_json"])
        base_v = json.loads(r["vm_base_json"])
        ctrl_v = json.loads(r["vm_ctrl_json"])
        for b_name, vb, vc in zip(names, base_v, ctrl_v):
            bus_rows.append([r["id"], r["recorded_at_ist"], r["cluster_id"], b_name, vb, vc])

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            '<sheet name="Snapshots" sheetId="1" r:id="rId1"/>'
            '<sheet name="Nowcast_30m" sheetId="2" r:id="rId2"/>'
            '<sheet name="Bus_Voltages" sheetId="3" r:id="rId3"/>'
            "</sheets></workbook>",
        )
        zf.writestr("xl/worksheets/sheet1.xml", _build_sheet_xml(snap_headers, snap_rows))
        zf.writestr("xl/worksheets/sheet2.xml", _build_sheet_xml(pt_headers, pt_rows))
        zf.writestr("xl/worksheets/sheet3.xml", _build_sheet_xml(bus_headers, bus_rows))

    return buf.getvalue()
