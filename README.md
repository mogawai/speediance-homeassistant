# Speediance Gym Manager for Home Assistant

A self-hosted, **GM Manager-style** capability for connecting your **Speediance Gym Monster** (Gym Monster 1, 2, **Gym Monster 3 / Ultra**, and Gym Pal) to **Home Assistant**.

This repository ships **both** components in a single repo so you can install them together (recommended) or standalone:

1. **Home Assistant Add-on (`speediance_manager/`)** — Runs inside the Home Assistant sidebar via **Ingress** with a full GM Manager-inspired web app:
   - **Dashboard**: training streak, weekly/monthly volume & calories, 90-day activity heatmap, muscle fatigue bars, recovery/sleep readiness, and cached all-time Personal Bests.
   - **Custom Workout Builder**: search the full Speediance exercise library, filter by category/favorites, flag avoided exercises, configure sets, reps/seconds, resistance (`kg`/`lbs`), Vita levels, resistance modes (Standard, Chain, Eccentric, Constant Speed), rest timers, and save directly to your Speediance account.
   - **Training Calendar**: month grid showing planned & completed sessions side-by-side, click any day to schedule/unschedule custom workouts, plus a subscribable **`.ics` calendar feed**.
   - **Progress & Telemetry**: volume trend chart, completed session history table, per-set resistance/watts/speed/ROM inspector, and **CSV export**.
   - **Self-Hosted MCP Server (`/mcp`) & REST API (`/api/*`)**: connect Home Assistant's **Model Context Protocol (MCP) Client** integration, Claude, or ChatGPT to review your training and build/schedule workouts on your machine.
2. **HACS Custom Integration (`custom_components/speediance/`)** — Native Home Assistant entities, calendar, and automation/Assist services:
   - **16 Sensors**: Last Workout, Last Workout Volume, Workout Streak, Weekly Volume/Sessions/Calories/Duration, Monthly Volume/Sessions, 90-Day Sessions, Custom Workouts Count, Next Scheduled Workout, Peak Muscle Fatigue (with per-muscle attributes), Recovery Score, Sleep Score, Body Weight.
   - **3 Binary Sensors**: Trained Today, Workout Scheduled Today, API Connected.
   - **Native HA Calendar (`calendar.speediance_workouts`)**: displays scheduled & completed workouts and supports creating/deleting scheduled workouts right from the HA Calendar view.
   - **2 Buttons**: Sync Now, Refresh Exercise Library.
   - **10 HA Services / Actions**: `speediance.create_workout`, `update_workout`, `delete_workout`, `schedule_workout`, `unschedule_workout`, `list_workouts`, `search_exercises`, `get_history`, `get_session_detail`, `sync_now` (with response data support for scripts, automations, and HA Assist).

> **Disclaimer:** Speediance has no official public developer API. This project talks to the private cloud API used by the Speediance mobile app for personal use with your own account. It is not affiliated with or endorsed by Speediance, and may need updates if Speediance changes its backend.

---

## Important Notes for Gym Monster 3 (Australia)

- **Region & Unit**: Set **Region** to `Global` (`api2.speediance.com`), **Unit** to `kg` (must match your Speediance app — Speediance stores weights verbatim in your account's unit), and **Timezone** to your IANA zone (e.g. `Australia/Sydney`, `Australia/Melbourne`, `Australia/Brisbane`, `Australia/Perth`).
- **SSO / Google / Apple Sign-In**: If you originally created your Speediance account with Google/Apple SSO, set a password once inside the official Speediance mobile app before signing in here.
- **Keep your phone & Gym Monster signed in (Session Slots)**: Speediance allows **one live session per client type** (`phone`, `gym-monster`, `nano`, `bike`).
  - The Add-on defaults to the **`nano`** slot and the Custom Integration defaults to the **`bike`** slot so neither signs out your phone app or your Gym Monster 3.
  - **Best setup when running both**: install the Add-on first, then configure the HACS Integration in **Add-on Bridge mode** (`http://local-speediance-manager:8099`) so both share a single `nano` session slot and SQLite cache.
- **Gym Monster 3 `device_type` Probe**: Gym Monster 1, 2, and 3 default to `device_type = 1`. Open **Settings & MCP → Probe Device Types (1–5)** inside the Add-on UI to verify which `device_type` returns your exact GM3 exercise catalog and custom workouts, and update `device_type` in Settings if needed.

---

## Installation

### Part 1: Install the Home Assistant Add-on (Sidebar Web UI + MCP)

1. Push this repository to your GitHub account (or copy the `speediance_manager/` folder to `/addons/speediance_manager` on Home Assistant OS via Samba/SSH).
2. In Home Assistant: **Settings → Add-ons → Add-on Store → ⋮ (top right) → Repositories** → paste your repository URL (or check **Local add-ons** if copied to `/addons/`).
3. Install **Speediance Gym Manager**.
4. Open the add-on's **Configuration** tab and set:
   - `email` & `password` (or leave blank and sign in from the Web UI)
   - `region`: `Global`
   - `unit`: `kg`
   - `device_model`: `gym_monster_3`
   - `device_type`: `1`
   - `client_type`: `nano`
   - `timezone`: `Australia/Sydney` (or your local Australian IANA zone)
   - `api_token`: optional secret Bearer token to protect external `/api/*` and `/mcp` calls (HA Ingress requests are automatically allowed)
5. Toggle **Show in sidebar** ON and click **Start**.
6. Click **Speediance GM** in your Home Assistant sidebar!

### Part 2: Install the HACS Custom Integration (Sensors, Calendar & Services)

1. Copy `custom_components/speediance` into your Home Assistant `/config/custom_components/speediance` directory (or add this repository as a Custom Repository in **HACS → Integrations** and install **Speediance Gym Manager**).
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → + Add Integration → Speediance Gym Manager**.
4. Choose your connection mode:
   - **Via Speediance Manager Add-on (Recommended if running Part 1)**: enter `http://local-speediance-manager:8099` and your `api_token` (if set).
   - **Direct to Speediance Cloud**: enter your Speediance email, password, `Global`, `kg`, `Gym Monster 3 / Ultra`, and `bike` slot.

---

## Connecting AI Assistants (Home Assistant Assist / Claude / MCP)

With `enable_mcp: true` in the Add-on options, a Streamable HTTP MCP endpoint is exposed at:

```text
http://<your-home-assistant-ip>:8099/mcp
```

- **Home Assistant MCP Client Integration**: Go to **Settings → Devices & Services → Add Integration → Model Context Protocol**, enter `http://local-speediance-manager:8099/mcp` (and your Bearer token if configured). Your Home Assistant Assist voice/chat agent can now check your muscle fatigue, inspect your recent sessions, and create/schedule workouts straight onto your Gym Monster 3!
- **Available MCP Tools**: `get_training_summary`, `list_workouts`, `get_workout_detail`, `search_exercises`, `create_workout`, `update_workout`, `delete_workout`, `get_calendar`, `schedule_workout`, `get_history`, `get_session_detail`, `get_muscle_fatigue`, `get_recovery`, `get_personal_bests`.

---

## Gym Display Dashboard (Multi-User Stats + Calendar)

This repository gives you **three ways** to put a touch-friendly **User Selector + General Stats + Training Calendar** dashboard on a gym wall monitor, tablet, or Home Assistant display:

### Option 1: Built-in Add-on Wall Display (Easiest — includes Tap-to-Schedule)
1. In the **Speediance Gym Manager** Add-on Configuration, add your household accounts under `users:` (or click **+ Add User** directly inside the Web UI):
   ```yaml
   users:
     - name: Alex
       email: alex@example.com
       password: "your-password"
       region: Global
       unit: kg
       device_model: gym_monster_3
       client_type: nano
       avatar_color: "#0284c7"
     - name: Sam
       email: sam@example.com
       password: "sam-password"
       region: Global
       unit: kg
       device_model: gym_monster_3
       client_type: nano
       avatar_color: "#7c3aed"
   ```
2. Open the **Gym Display** tab in the Home Assistant sidebar and click **Wall Mode**, or point your tablet / Home Assistant Webpage card directly to:
   ```text
   http://<your-home-assistant-ip>:8099/?mode=display
   ```
3. Tap any athlete pill at the top to switch all general stats, muscle fatigue bars, 90-day consistency heatmap, and the interactive training calendar immediately.

### Option 2: Native Home Assistant Lovelace Custom Card (`speediance-gym-display-card.js`)
Use this if you want a native Lovelace card that blends with your Home Assistant theme and reads your HACS `speediance` entities directly:
1. Add each household user in **Settings → Devices & Services → + Add Integration → Speediance Gym Manager** (you can point each one to the Add-on Bridge URL `http://local-speediance-manager:8099` with `addon_user_id: alex`, `addon_user_id: sam`, etc.).
2. Copy [`lovelace/speediance-gym-display-card.js`](lovelace/speediance-gym-display-card.js) to `/config/www/speediance-gym-display-card.js`.
3. In Home Assistant: **Settings → Dashboards → ⋮ → Resources → + Add Resource**:
   - URL: `/local/speediance-gym-display-card.js`
   - Type: **JavaScript Module**
4. Paste the **Option A** dashboard YAML from [`lovelace/gym-display-dashboard.yaml`](lovelace/gym-display-dashboard.yaml):
   ```yaml
   type: custom:speediance-gym-display-card
   title: Speediance Gym Monster 3
   users:
     - name: Alex
       color: "#0284c7"
       prefix: speediance_alex
     - name: Sam
       color: "#7c3aed"
       prefix: speediance_sam
   ```

### Option 3: 100% Built-in Home Assistant Cards (Zero Custom JS)
Create a Dropdown helper `input_select.speediance_display_user` with your users' names and paste **Option B** from [`lovelace/gym-display-dashboard.yaml`](lovelace/gym-display-dashboard.yaml) to switch between conditional Tile + Entities + native Calendar cards.

---

## Example Home Assistant Lovelace Dashboard (Single User)

```yaml
type: vertical-stack
cards:
  - type: horizontal-stack
    cards:
      - type: tile
        entity: sensor.speediance_gym_monster_3_ultra_workout_streak
        name: Streak
        color: deep-orange
      - type: tile
        entity: sensor.speediance_gym_monster_3_ultra_weekly_volume
        name: Weekly Volume
        color: blue
      - type: tile
        entity: sensor.speediance_gym_monster_3_ultra_weekly_calories
        name: Weekly kcal
        color: amber
  - type: entities
    title: Speediance Gym Monster 3
    entities:
      - entity: binary_sensor.speediance_gym_monster_3_ultra_trained_today
      - entity: sensor.speediance_gym_monster_3_ultra_next_scheduled_workout
      - entity: sensor.speediance_gym_monster_3_ultra_last_workout
      - entity: sensor.speediance_gym_monster_3_ultra_peak_muscle_fatigue
      - entity: sensor.speediance_gym_monster_3_ultra_recovery_score
      - entity: button.speediance_gym_monster_3_ultra_sync_now
  - type: calendar
    entities:
      - calendar.speediance_gym_monster_3_ultra_workouts
    initial_view: listWeek
```

## Example Automations

### 1. Morning Reminder When a Workout is Scheduled Today

```yaml
alias: "Gym Monster: Morning Workout Reminder"
trigger:
  - platform: time
    at: "07:00:00"
condition:
  - condition: state
    entity_id: binary_sensor.speediance_gym_monster_3_ultra_workout_scheduled_today
    state: "on"
action:
  - service: notify.mobile_app_your_phone
    data:
      title: "Speediance Workout Today"
      message: >-
        Scheduled: {{ states('sensor.speediance_gym_monster_3_ultra_next_scheduled_workout') }}.
        Current streak: {{ states('sensor.speediance_gym_monster_3_ultra_workout_streak') }} days!
```

### 2. Turn On Gym Fan & Lights When Today's Session Completes or Starts

```yaml
alias: "Gym Monster: Post-Workout Summary Notification"
trigger:
  - platform: state
    entity_id: binary_sensor.speediance_gym_monster_3_ultra_trained_today
    from: "off"
    to: "on"
action:
  - service: notify.mobile_app_your_phone
    data:
      title: "Workout Synced!"
      message: >-
        Finished {{ states('sensor.speediance_gym_monster_3_ultra_last_workout') }}
        ({{ states('sensor.speediance_gym_monster_3_ultra_last_workout_volume') }} kg).
```

### 3. Schedule a Custom Workout via HA Service

```yaml
service: speediance.schedule_workout
data:
  date: "2026-12-31"
  template_code: "YOUR_TEMPLATE_CODE"
```

---

## Development & Running Tests

```bash
pip install pytest pytest-asyncio aiohttp pyyaml
pytest -v
```

To run the Add-on web app locally on your workstation for testing:

```bash
cd speediance_manager
SPEEDIANCE_DATA_DIR=./data python3 -m app.main
# Open http://localhost:8099
```
