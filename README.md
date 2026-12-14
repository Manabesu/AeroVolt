<div align="center">

# ⚡ AeroVolt

### **Predictive 33/11 kV Grid Intelligence & Autonomous Rooftop Solar Control**

*Turning volatile urban rooftop solar from a grid liability into a dispatchable, self-healing asset — 30 minutes ahead.*

<p>
  <code>⚡ 33/11 kV Smart Grid</code> •
  <code>🧠 LSTM-GRU + CQR</code> •
  <code>🔌 pandapower | DistFlow</code> •
  <code>🛡️ IEEE 1547 Volt-VAR</code> •
  <code>🚀 FastAPI</code>
</p>

<p>
  <a href="#-the-challenge">The Challenge</a> •
  <a href="#-how-aerovolt-works">Architecture</a> •
  <a href="#-two-stage-mitigation-engine">Control Engine</a> •
  <a href="#-bhubaneswar-3311-kv-clusters">Clusters</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-api-reference">API</a>
</p>

</div>

---

## 🌩️ The Challenge

> **Legacy distribution SCADA is reactive.** It detects overvoltage and feeder stress *only after* bus limits are breached.

As urban feeders absorb dense rooftop PV, utilities face two compounding instabilities:

| Instability Mode | Physical Trigger | Grid Consequence |
| :--- | :--- | :--- |
| **☀️ Noon Reverse-Power Surge** | Midday solar surplus exceeds local feeder demand (`net_kw < -150 kW`) | Reverse power exports into the 33 kV substation; bus voltages climb past `1.045 pu` |
| **☁️ Sudden Cloud-Shock Ramp** | Fast-moving cloud fronts drop PV output by `≥ 40%` within 15 minutes | Steep voltage sags (`< 0.96 pu`), transformer stress, and excessive OLTC tap wear |

---

## ✨ The AeroVolt Solution

AeroVolt pairs **uncertainty-aware 30-minute AI nowcasting** with a **10-bus AC power-flow solver** and a **two-stage physical control hierarchy**—demonstrated across three 33/11 kV feeders in **Bhubaneswar** (*Chandrasekharpur*, *Patia*, and *Saheed Nagar*).

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>🧠 30-Min Multi-Task Nowcasting</h3>
      <ul>
        <li><b>Hybrid Architecture:</b> <code>MultiTaskLSTMGRU30mNet</code> (41-feature solar/weather pipeline + temporal attention) paired with <code>GRULoad30mNet</code> (2-layer GRU load forecaster).</li>
        <li><b>Calibrated Uncertainty:</b> Conformalized Quantile Regression (<b>CQR</b>) produces <code>P10 / P50 / P90</code> solar envelopes at 5-minute steps (<code>+5m</code> to <code>+30m</code>).</li>
        <li><b>Multi-Modal Outputs:</b> Jointly predicts solar PV, temperature delta, cloud fraction, rain probability, and 5 WMO weather regimes.</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <h3>🛡️ Proactive AC Grid Control</h3>
      <ul>
        <li><b>Conservative Ramp Arming:</b> Automatically arms against the <code>P10</code> 15-min worst-case trajectory whenever predicted drop reaches <code>≥ 40%</code>.</li>
        <li><b>Full 10-Bus AC Solver:</b> Solves 33/11 kV radial power flow via <code>pandapower</code> with an automatic <code>DistFlow</code> fallback.</li>
        <li><b>Zero-Downtime Portability:</b> Seamlessly falls back to a Physics + CQR heuristic when PyTorch or checkpoints are absent (e.g., lightweight or serverless deployments).</li>
      </ul>
    </td>
  </tr>
</table>

---

## 🧭 How AeroVolt Works

```mermaid
flowchart LR
    classDef ingest fill:#0f172a,stroke:#38bdf8,color:#f8fafc,stroke-width:1.5px
    classDef ai fill:#1e1b4b,stroke:#a78bfa,color:#f8fafc,stroke-width:1.5px
    classDef decision fill:#27272a,stroke:#fbbf24,color:#fef3c7,stroke-width:1.5px
    classDef grid fill:#064e3b,stroke:#34d399,color:#ecfdf5,stroke-width:1.5px
    classDef ui fill:#18181b,stroke:#f472b6,color:#fdf2f8,stroke-width:1.5px

    A["🌤️ Open-Meteo Live Feed<br/>Clear-Sky Physics Fallback"]:::ingest
    B["📊 41 Solar + 8 Load Features<br/>Lag, Ramp, Cloud, Wind"]:::ingest
    C["🧠 MultiTaskLSTMGRU30m + GRULoad30m<br/>CQR Quantiles (+5m..+30m)"]:::ai
    D{"⚡ Ramp Alert?<br/>(>= 40% P10 Drop)"}:::decision
    E["🔌 Stage 0: 10-Bus AC Baseline<br/>pandapower / DistFlow"]:::grid
    F["🔋 Stage 1: Fast Solid-State<br/>BESS + EV/HVAC DR + IEEE 1547 Q"]:::grid
    G{"📏 Bus Voltage in<br/>[0.955, 1.045] pu?"}:::decision
    H["⚙️ Stage 2: OLTC Tap Step<br/>(±4 taps @ 1.25%)"]:::grid
    I["🖥️ FastAPI & Operator Console<br/>Map • Bus Profile • Directives"]:::ui

    A --> B --> C --> D --> E --> F --> G
    G -- "No" --> H --> I
    G -- "Yes" --> I
```

---

## 🎛️ Two-Stage Mitigation Engine

AeroVolt enforces strict **physical actuation priority** in [`src/grid_control.py`](src/grid_control.py) so fast power electronics absorb transients before mechanical tap changers ever move:

| Stage | Layer | Actuators & Rules | Purpose |
| :---: | :--- | :--- | :--- |
| **0** | **Unmitigated Baseline** | Solves 10-bus feeder at `OLTC Tap = 0` against `target_pv_kw` (`P10` if `ramp_alert` else current PV) | Quantifies baseline `vm_base_pu`, line losses, and transformer loading |
| **1** | **Fast Solid-State** | • **BESS:** Discharges up to `70%` of 15m ramp deficit (or pre-charges `55%` of noon surplus)<br/>• **EV / HVAC DR:** Sheds up to `250 kW` on ramp shock or shifts up to `320 kW` into noon surplus<br/>• **IEEE 1547 Volt-VAR:** kVA-clamped reactive power (`Q_max = min(0.44·S, √(S² − P²))`) | Resolves fast voltage swings and reverse-power surpluses in milliseconds |
| **2** | **Slow Mechanical** | • **OLTC Tap Changer:** Steps `±1` or `±2` taps (`1.25%`/step) *only* if Stage 1 leaves `V_max > 1.045 pu` or `V_min < 0.955 pu` | Preserves transformer tap-changer lifespan under extreme excursions |

**Feeder Health Classification:**
`🟢 GREEN` (`0.96–1.045 pu` & import/balanced) • `🟡 YELLOW` (`> 1.045 pu`, `< 0.96 pu`, or reverse export `> 300 kW`) • `🔴 RED` (`> 1.06 pu` or `< 0.94 pu`)

---

## 🗺️ Bhubaneswar 33/11 kV Clusters

Every cluster models a 10-bus 11 kV radial feeder (`33/11kV GSS` → `Damana` → `Patia` → `KIIT` → `Sailashree` → `Niladri` → `Jaydev` → `Nayapalli` → `Saheed Ngr` → `Vani Vihar`):

| Substation Cluster | Feeder Profile | Installed PV | Base Load | Transformer | Line `R` | BESS Storage |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **Chandrasekharpur** | High-PV Residential | `2,800 kW` | `1,650 kW` | `5.0 MVA` | `0.50 Ω/km` | `2.0 MWh` / `900 kW` |
| **Patia** | IT / Mixed Urban | `2,400 kW` | `1,800 kW` | `5.0 MVA` | `0.44 Ω/km` | `2.0 MWh` / `850 kW` |
| **Saheed Nagar** | Commercial Hub | `1,500 kW` | `2,200 kW` | `6.3 MVA` | `0.38 Ω/km` | `1.5 MWh` / `750 kW` |

---

## 🖥️ Substation Operator Console

Built into [`static/index.html`](static/index.html) using **Tailwind CSS**, **Leaflet + Leaflet.heat**, and **Chart.js**:

- **Live Geospatial Heatmap:** Interactive Bhubaneswar cluster map with feeder status overlays.
- **30-Minute Nowcast & Bus Profiles:** Side-by-side `vm_base_pu` vs. `vm_ctrl_pu` 10-bus voltage curves and `P10 / P50 / P90` solar ribbons.
- **One-Click Stress Testing:** Toggle between `Live`, `Noon Surplus` (`sunny`), and `Cloud Shock` (`cloud`) scenarios directly from the console.
- **Actionable Operator Directives:** Human-readable dispatch prompts for BESS, Volt-VAR, EV/HVAC shifting, and OLTC stepping.

---

## 🚀 Quick Start

<details open>
<summary><b>One-Command Launch (Recommended)</b></summary>

**Linux / macOS:**
```bash
./run.sh
```

**Windows (CMD / PowerShell):**
```cmd
run.bat
```
```powershell
.\run.ps1
```

Open **http://127.0.0.1:8000** in your browser.

</details>

<details>
<summary><b>Manual Setup & Optional Full ML Stack</b></summary>

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8000
```

> **Note on Dependencies:** [`requirements.txt`](requirements.txt) stays intentionally lean (`fastapi`, `uvicorn`, `requests`, `numpy`) for instant startup and lightweight deployments. Install `torch`, `pandas`, and `pandapower` in your local environment to run full neural checkpoint inference and `pandapower` Newton-Raphson AC power flow.

</details>

---

## 🔌 API Reference

| Method & Path | Description |
| :--- | :--- |
| `GET /` | Serves the interactive Substation Grid Operator Console. |
| `GET /api/health` | Returns service health, cluster list, LSTM-GRU model/checkpoint status, and active AC solver (`pandapower` or `distflow`). |
| `GET /api/substation/{cluster_id}` | Query param `scenario=live\|sunny\|cloud`. Returns live/simulated weather, `P10/P50/P90` 30-min nowcast, 10-bus base vs. mitigated voltages, power factor, line losses, actuator setpoints, and operator prompts. |

---

## 📁 Project Structure

```text
aerovolt/
├── app.py                        # FastAPI application & REST endpoints
├── src/
│   ├── forecasting.py            # 41-feature pipeline, MultiTaskLSTMGRU30mNet, GRULoad30mNet, CQR & fallback
│   └── grid_control.py           # 10-bus 33/11 kV AC solver (pandapower / DistFlow) & 2-stage mitigation
├── static/
│   └── index.html                # Dark-mode Operator Console (Tailwind, Leaflet, Chart.js)
├── notebooks/
│   └── aerovolt_training.ipynb   # Model training & evaluation notebook
├── requirements.txt              # Core runtime dependencies
└── run.sh / run.bat / run.ps1    # Cross-platform startup scripts
```
