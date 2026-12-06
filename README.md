<p align="center">
  <img src="icon.png" alt="E.ON Next Home" width="160"/>
</p>

<h1 align="center">E.ON Next Home</h1>
<h3 align="center">Home Assistant Integration</h3>

<p align="center">
  <a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Custom-orange.svg" alt="HACS Custom"/></a>
  <a href="https://github.com/callumeveratt/ha-eon-next-home/releases"><img src="https://img.shields.io/github/v/release/callumeveratt/ha-eon-next-home" alt="GitHub Release"/></a>
  <a href="https://github.com/callumeveratt/ha-eon-next-home/blob/master/LICENSE"><img src="https://img.shields.io/github/license/callumeveratt/ha-eon-next-home" alt="License"/></a>
  <img src="https://img.shields.io/badge/HA-2025.11%2B-blue" alt="Home Assistant 2025.11+"/>
</p>

---

> [!WARNING]
> This integration uses the **private E.ON Next / Kraken API**, reverse-engineered from the E.ON Next Home mobile app. It is not officially supported or endorsed by E.ON Next. It may break without warning if E.ON Next updates their app or API.

> [!NOTE]
> E.ON Next's smart charging backend is built on [Octopus Energy's Kraken platform](https://kraken.tech) — the same technology behind Intelligent Octopus Go. This integration covers **EV smart charging**, **smart meter usage and cost** for the Energy dashboard, and **tariff rates**.

---

## Features

### ⚡ Energy dashboard

If you have a smart meter, the integration imports your half-hourly electricity and gas usage, and what E.ON Next charged for it, into Home Assistant's long-term statistics. No extra hardware is needed.

E.ON Next only receives meter readings once a day, so the data is **1–2 days behind**. That's why it's imported as statistics against the half-hour it belongs to, rather than as a live sensor. On first setup it backfills everything back to when your E.ON Next supply started, which can take a minute. If that first import is interrupted, the next run carries on where it stopped. After that it checks for new readings once a day (and on each Home Assistant start), and re-imports the last 3 days each time so late or corrected readings are picked up.

To use it, go to **Settings → Dashboards → Energy**:

1. Under **Electricity grid → Add consumption**, choose **E.ON Next Electricity Consumption**. Under cost, pick **Use an entity tracking the total costs** and choose **E.ON Next Electricity Cost**
2. Under **Gas consumption**, choose **E.ON Next Gas Consumption** and **E.ON Next Gas Cost** the same way

Costs are E.ON Next's own half-hourly figures at your tariff's rates, VAT included. They don't include the standing charge. Recent days will be empty until E.ON Next receives the readings.

Statistics aren't entity states, so they can't be shown on most cards or used in automations. For that, the **Previous Day Consumption** and **Previous Day Cost** sensors hold the totals for the latest whole day of readings, in your local time, including the 23 and 25 hour days when the clocks change. They have no state class, so they don't appear as Energy dashboard sources and nothing is counted twice. They keep their last value through a restart until the next import finishes. With more than one property on the account (for example the old and new home after moving), the total covers every property, and a day is only shown once each property has a whole day of readings for it.

### 🔋 Sensors

| Entity | Description | Category |
|--------|-------------|----------|
| Smart Charge Status | Device registration status (`Live` / `Suspended`) | — |
| Smart Charge State | What E.ON's app shows for the car, from Kraken's device state: e.g. `smart_control_capable` (home and plugged in, nothing scheduled yet), `smart_control_in_progress` (smart charging scheduled or running), `smart_control_not_available` (away or unplugged), `lost_connection`. Attribute `suspended` | — |
| Vehicle | Your registered EV name (e.g. Audi Q4 e-tron) | Diagnostic |
| Smart Charge Window Start | Start time of the next planned charging window. Attributes `slots` (every planned slot: `start`, `end`, `energy_kwh`, `source`) and `slot_count` | — |
| Smart Charge Window End | End time of the last planned charging window | — |
| Smart Charge Energy | Total kWh planned for the upcoming session | — |
| Battery Capacity | Vehicle battery size (kWh) | Diagnostic |
| Charger Max Power | Charger rated power (kW) | Diagnostic |
| Last Charging Session | kWh added in the most recent finished charging session (E.ON lists a session once it ends; brief connections that added nothing are skipped). Attributes `start`, `end`, `soc_change`, `soc_final` and `recent_sessions` (the last 10, including any that added nothing). Updated every 30 minutes | — |
| Charged Last 24 Hours | kWh delivered in E.ON's completed charging slots over the last 24 hours. Attribute `slots` (each with `energy_kwh` and `location`: `at_home` / `away`). Updated every 30 minutes | — |

### 📟 Meters

Each fuel gets its own device, **E.ON Next Electricity Meter** and **E.ON Next Gas Meter** (gas only if you have gas with E.ON Next). The device page shows the meter's manufacturer, SMETS version, model code, firmware and serial number, refreshed once a day so a firmware update or meter exchange shows up without a restart.

| Entity | Description | Category |
|--------|-------------|----------|
| Current Rate | Unit rate right now (GBP/kWh, inc. VAT). Attributes list the upcoming time-of-use windows | — |
| Effective Rate | Electricity meter only. The rate the whole home is actually paying now: the same as Current Rate, except during one of E.ON's smart-charging slots, when it's the off-peak rate (see Cheap Rate). Use it to price your usage. Attribute `reason`. Only created on tariffs with a cheaper off-peak rate |
| Standing Charge | Daily standing charge (GBP/day, inc. VAT) | — |
| Readings Up To | End of the latest half-hour E.ON Next has a reading for | Diagnostic |
| Electricity Previous Day Consumption | kWh used on the latest whole day E.ON Next has readings for (usually yesterday or the day before, as readings are 1–2 days behind). Attributes `date`, `start`, `end` | — |
| Electricity Previous Day Cost | What E.ON Next charged for that day (GBP, inc. VAT, excluding the standing charge). Unknown if any half-hour of the day came without a cost. Attributes as above | — |
| Electricity Meter Reading | What your meter's display reads (kWh): your latest meter reading on E.ON Next plus the usage recorded since, so it's 1–2 days behind like the usage data. Attributes `last_meter_read`, `last_meter_read_at`, `last_meter_read_source`, `usage_since_read` and `usage_up_to`. Updated every 6 hours | — |
| Status | Smart meter status, e.g. `commissioned`. Attributes `smets_version`, `payment_mode` and, on the electricity meter, `network_devices` (everything on the meter's home area network: comms hub, in-home display, consumer access device). Disabled by default | Diagnostic |
| Consumer Access Device | Electricity meter only. On when a consumer access device (CAD) is paired with the meter, the usual way to get live readings since E.ON Next's own data is 1 to 2 days behind. Attributes `manufacturer`, `model`. Disabled by default | Diagnostic |
| Data Frequency | Electricity meter only. How often E.ON Next collects your smart meter data (`half_hourly`, `daily` or `monthly`). Disabled by default | Diagnostic |
| MPAN / MPRN | The meter point number. Disabled by default because it identifies your supply | Diagnostic |

Earlier versions put the rate, standing charge, readings and off-peak entities on a single **E.ON Next Energy** device. On upgrade they move to the meter devices with their entity ids and history unchanged, and the old E.ON Next Energy device is removed.

The meter readings are for checking against your meter and for submitting reads. E.ON Next only keeps billing reads (for example your opening read, or one you submit), so between those the reading is worked out from your smart meter's usage. If your last read was one you typed in, it's off by however much you rounded it. Meters with more than one register (day/night) and imperial gas meters aren't supported. For the Energy dashboard, use the imported statistics above rather than these sensors: they put usage in the half-hour it happened, whereas a sensor that jumps once a day would put a whole day's usage in one hour.

On time-of-use tariffs such as Next Drive, the current rate changes at the exact start and end of each window, including around the clocks changing. Day/night (Economy 7) tariffs aren't supported for rate sensors yet. Usage and cost import still works on those tariffs.

### 💡 Binary Sensors

| Entity | Description |
|--------|-------------|
| Charger Online | Whether the smart charger has an active connection to E.ON Next's servers |
| Smart Charging Scheduled | Whether dispatch windows are currently planned |
| Smart Charge Slot Active | On only while now is inside one of the planned slots (so gaps between split slots read as off). Switches exactly at each slot boundary. Attributes `current_slot_end`, `next_slot_start` |
| Smart Charge Plan Late | On when E.ON's planned charging finishes after the ready-by time, so the car won't be ready in time (changing the target charge and back usually makes E.ON plan again). The deadline is the first ready-by time after the plan's first slot starts, using that day's time. Off when nothing is planned; unknown if E.ON holds no ready-by times. Attributes `plan_end`, `ready_by` and `minutes_late` |
| Smart Charge Device Active | Whether the Kraken device is registered and live |
| Vehicle Link Problem | On when E.ON reports a problem with its link to the car: one of its alert messages, a lost connection or a failed authorisation with the car maker. Until it's fixed E.ON plans no charging. Attributes `details`, `alerts` (message and time) and `reauthentication_supported`. A repair also appears under Settings → Repairs while it's on |
| Ready For Smart Charging | On when E.ON can smart-charge the car now: home, plugged in and controllable (`smart_control_capable`, `smart_control_in_progress` or `boosting`). Off when the app would show the car as unplugged or unavailable, even before any slot is planned. Unknown if E.ON doesn't report a state |
| Off-Peak | On the electricity meter, on during the tariff's cheapest window (e.g. 00:00–06:00 on Next Drive). Only created on tariffs with a cheaper off-peak rate |
| Cheap Rate | On the electricity meter, on whenever the whole home is on the off-peak rate: in the off-peak window, or while one of E.ON's smart-charging slots is running. On [Next Drive Smart](https://www.eonnext.com/tariffs/next-drive/smart) E.ON bills the whole home at the off-peak rate during its smart-charging slots, day or night; boost charging is billed at the normal rate, so boost slots don't count. Attribute `reason` (`off_peak`, `smart_charge_slot` or none). Only created on tariffs with a cheaper off-peak rate |
| Electricity Readings Stale / Gas Readings Stale | Diagnostic. On when E.ON Next's latest reading for that fuel is more than 4 days (96 hours) old. Readings normally arrive up to 2 days late and are imported once a day, so they can be nearly 3 days old on a normal day. Past 4 days a whole day is overdue, which means E.ON has stopped receiving them (a smart meter or DCC problem) or the import is failing, and the Energy dashboard will soon show a gap. Stays available while imports fail. Attributes `readings_up_to`, `stale_after_hours` and `last_import_succeeded` |

### 🔘 Switches

| Entity | Description |
|--------|-------------|
| Boost Charge | Start or cancel an immediate full-rate charge |
| Smart Charging | On while E.ON smart-controls the car (normal). Turn off to suspend smart control, the same as pausing it in the E.ON Next app, e.g. while you're away or want to charge on your own terms. Turn back on to resume |

### 🔢 Numbers

| Entity | Description | Range | Category |
|--------|-------------|-------|----------|
| Target Charge | Target state of charge for autopilot charging | 10–100 % (step 5) | Config |

### 🕐 Times

| Entity | Description | Category |
|--------|-------------|----------|
| Ready By | Time the car should be fully charged by | Config |

E.ON keeps the target charge and ready-by time together, so changing one sends the other back as E.ON holds it right now (read fresh, not from the last poll). Every change is then read back from E.ON: if E.ON doesn't keep it, you get an error saying what it shows instead.

### ▶️ Actions

| Action | What it does |
|--------|--------------|
| `eon_next_home.set_charge_preferences` | Sets the target charge (`target_charge`, 10–100% in steps of 5), the ready-by time (`ready_by`, hours and minutes: seconds are dropped) or both in one call, then checks E.ON kept them. A value you leave out stays as E.ON holds it. Returns what E.ON now holds |
| `eon_next_home.replan` | Asks E.ON to plan the charging again by moving the target charge 5% and straight back, the same trick that works by hand in the app when E.ON's slots don't line up with the ready-by time. Returns what E.ON holds afterwards. Refuses if E.ON holds no charging preferences, rather than creating some |

Both take an optional `config_entry_id`, only needed if you have more than one E.ON Next account set up. For example, to charge to 100% by 04:00:

```yaml
action: eon_next_home.set_charge_preferences
data:
  target_charge: 100
  ready_by: "04:00"
```

### 📣 Events

`eon_next_home_preferences_changed` fires whenever the target charge or ready-by time changes. `changed_by` says who changed it:

- `home_assistant`: this integration, once E.ON has confirmed the change
- `outside_home_assistant`: the E.ON Next app, or E.ON itself. E.ON sometimes resets a car to its own defaults (e.g. 80% by 08:00) after syncing with it, which this catches at the next poll, or straight away if it happens to a change Home Assistant has just made

The event data also has `target_charge`, `ready_by`, `same_every_day`, `previous_target_charge`, `previous_ready_by`, `vehicle`, `device_id` and `config_entry_id`. Nothing fires on the first poll after start-up or when E.ON switches to another car. To put your settings back when E.ON changes them:

```yaml
triggers:
  - trigger: event
    event_type: eon_next_home_preferences_changed
    event_data:
      changed_by: outside_home_assistant
actions:
  - action: eon_next_home.set_charge_preferences
    data:
      target_charge: 100
      ready_by: "04:00"
```

---

## Installation

### Via HACS (Recommended)

1. Open **HACS** in Home Assistant
2. Go to **Integrations**
3. Click the **⋮** menu → **Custom repositories**
4. Enter this repository URL and set the category to **Integration**
5. Click **Add**, then find and click **Download** on the E.ON Next Home card
6. Restart Home Assistant

### Manual

1. Download this repository as a ZIP and extract it
2. Copy the `custom_components/eon_next_home/` folder into your HA config directory at `config/custom_components/eon_next_home/`
3. Restart Home Assistant

---

## Setup

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **E.ON Next Home**
3. Enter your E.ON Next account **API key** (starts with `sk_live_`)
4. Click **Submit** — the integration will authenticate and discover your account. If your login can see more than one account (for example a solar export account), you will be asked to choose one. To switch later, use **Reconfigure** on the integration

> Your API key is stored locally in Home Assistant's config store and is only used to authenticate with the E.ON Next API.

### Getting your API key

In October 2026 E.ON Next moved sign-in to a new verification-code login and stopped accepting email and password from integrations. You now need an account API key (it starts with `sk_live_`). E.ON Next's website and app don't display it, but a short script can get it using the sign-in your browser already has. It only talks to E.ON Next's own API.

An account has **one** live API key, and E.ON only shows it in full **once**, when it's created. If you already use one elsewhere (e.g. Predbat or EnergyDock) and saved it, use that same key.

Use a computer for this, because phone and tablet browsers have no console.

1. Sign in at [eonnext.com/dashboard](https://www.eonnext.com/dashboard)
2. Open the browser console (F12, then the **Console** tab). Chrome may ask you to type `allow pasting` first
3. Copy the script below with the copy button in its top right corner, paste it into the console and press Enter

<!-- Kept identical to scripts/get_api_key.js by tests/test_readme_snippet.py -->
```js
// Get your E.ON Next account API key for the E.ON Next Home integration.
//
// Sign in at https://www.eonnext.com/dashboard on a computer, open the
// browser console (F12, then Console), paste this whole script and press Enter.
//
// It reuses the sign-in your browser already has and only talks to E.ON
// Next's own API. If the account has no key it offers to create one. E.ON
// only shows a key in full once, when it's created, so if one already exists
// it tells you how it starts and offers to replace it.
(async () => {
  const API = "https://api.eonnext-kraken.energy/v1/graphql/";
  // The E.ON Next website's own public sign-in app ID. It's the same for every
  // customer and only tells us where the website saved your sign-in.
  const CLIENT_ID = "OrFeFacHUoXK2afczePYMLCRMXpwRxzW";

  const notExpired = (jwt) => {
    try {
      const b64 = jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      return JSON.parse(atob(b64)).exp * 1000 > Date.now() + 30000;
    } catch {
      return false;
    }
  };

  // Same order the E.ON Next website uses: its Kraken token, then the Auth0 id token.
  const candidates = [localStorage.getItem("jwtToken")];
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith(`@@auth0spajs@@::${CLIENT_ID}`) && key.endsWith("@@user@@")) {
      try {
        candidates.push(JSON.parse(localStorage.getItem(key)).id_token);
      } catch {}
    }
  }
  const token = candidates.find((t) => t && notExpired(t));
  if (!token) {
    alert("No E.ON Next sign-in found. Sign in at www.eonnext.com/dashboard, reload the page, then run this again.");
    return;
  }

  const graphql = async (query) => {
    const res = await fetch(API, {
      method: "POST",
      headers: { Authorization: token, "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
    const body = await res.json();
    if (body.errors) throw new Error(body.errors.map((e) => e.message).join("; "));
    return body.data;
  };

  const show = async (key) => {
    let copied = false;
    try {
      await navigator.clipboard.writeText(key);
      copied = true;
    } catch {}
    const advice = [
      "Paste it into Home Assistant when E.ON Next Home asks for an API key.",
      "Save it in your password manager now: E.ON won't show it in full again,",
      "and anyone with it can read and change your account.",
    ];
    console.log(
      "\n\nYour E.ON Next API key:\n\n%c" + key + "%c\n\n" + advice.join("\n") + "\n\n",
      "font-size:1.4em;font-weight:bold;font-family:monospace;padding:4px 8px;border:1px solid",
      "",
    );
    prompt(
      (copied ? "Your API key has been copied to the clipboard. " : "Copy your API key from the box below. ") +
        "It's also shown in the console.\n\n" + advice.join(" "),
      key,
    );
  };

  try {
    const { viewer } = await graphql("{ viewer { liveSecretKey } }");
    const current = viewer.liveSecretKey;
    if (current && !current.includes("*")) {
      await show(current);
      return;
    }
    if (current) {
      // E.ON hides all but the start of an existing key, e.g. sk_live_AbCd*****
      const hint = current.replace(/\*+$/, "");
      const answer = prompt(
        `This account already has an API key starting ${hint}\n\n` +
          "E.ON only shows a key in full once, when it's created. If you saved it " +
          "(check your password manager for a key starting like this), press Cancel " +
          "and use that.\n\n" +
          "Otherwise you can replace it. The old key stops working straight away " +
          "everywhere it's used (Home Assistant, Predbat and so on).\n\n" +
          "To replace it, type REPLACE below and press OK. Press Cancel to keep it.",
      );
      if ((answer || "").trim().toUpperCase() !== "REPLACE") {
        console.log("Your existing API key was not changed.");
        return;
      }
    } else if (
      !confirm(
        "This account has no API key yet.\n\n" +
          "Press OK to create one now, or Cancel to stop without changing anything.",
      )
    ) {
      console.log("No API key created.");
      return;
    }
    const data = await graphql("mutation { regenerateSecretKey { key } }");
    await show(data.regenerateSecretKey.key);
  } catch (err) {
    alert(`E.ON Next returned an error: ${err.message}`);
  }
})();
```

**What happens next**

- **No key yet:** you're asked first. Press **OK** to create one, or **Cancel** to stop
- **Key already exists:** E.ON only shows how it starts, e.g. `sk_live_AbCd`, so you can find it in your password manager. If you can't, type `REPLACE` and press **OK** to create a new one. The old key stops working straight away everywhere it's used
- Your new key is shown in a box ready to copy. It's also copied to the clipboard and printed on its own line in the console

Paste the key into Home Assistant, and **save it in your password manager**. E.ON won't show it in full again, and anyone with it can read and change your account. Please read the script before running it, as you should with anything you paste into a browser.

### Upgrading from 1.1.4 or earlier

After updating, Home Assistant will show a **Re-authenticate** card for E.ON Next Home under **Settings → Devices & Services**. Enter your API key there. Your entities and history are kept, and the old saved email and password are removed.

### Removing the integration

1. Go to **Settings → Devices & Services** and open **E.ON Next Home**
2. Click the **⋮** menu on the entry and choose **Delete**
3. If you installed through HACS, open **HACS**, find **E.ON Next Home**, click **⋮** → **Remove**, then restart Home Assistant. For a manual install, delete `config/custom_components/eon_next_home/` and restart

The imported electricity and gas statistics stay in your history after removal, so past days in the Energy dashboard aren't lost. Remove them from **Settings → Dashboards → Energy** if you no longer want them shown. Your API key keeps working for anything else that uses it.

---

## Requirements

- An E.ON Next account
- For EV features: an EV registered for smart charging, with a compatible smart charger connected to the E.ON Next Home app (e.g. Ohme Home Pro)
- For the Energy dashboard: a smart meter sending half-hourly readings
- Home Assistant **2025.11** or newer (needed for the long-term statistics import)

---

## How it works

- All reads and writes use the **Kraken GraphQL API** (`api.eonnext-kraken.energy`) — the same endpoint E.ON Next's app backend is built on
- EV data is polled on a configurable interval (default **15 minutes**, minimum 2 minutes). Tariffs are refreshed hourly, meter readings once a day and meter details (make, model, firmware) once a day
- The scan interval can be changed at any time via the **Configure** button on the integration card in **Settings → Devices & Services**
- ⚠️ Setting the interval too low may cause E.ON Next to rate-limit or block your account — 15 minutes is recommended
- **Adaptive polling** (an option on the same screen, off by default) polls every 2 minutes for 15 minutes after the car is plugged in or unplugged or E.ON changes its plan, so a new plan or a problem shows quickly. The rest of the time it uses the scan interval
- Setting the **Target Charge** or **Ready By** entities (or the `set_charge_preferences` action) writes back to the API immediately via the `setDevicePreferences` mutation, then reads the preferences back to confirm E.ON kept them
- Authentication exchanges your API key for short-lived Kraken access tokens (≈1 hour), which are renewed automatically
- If E.ON Next rejects the API key (e.g. it was replaced by generating a new one), Home Assistant will prompt you to enter the new key
- All API calls are made over HTTPS

---

## Contributions

Pull requests are welcome. If you find a bug or want to request a feature (e.g. solar or export), please open an [issue](https://github.com/callumeveratt/ha-eon-next-home/issues).

When reporting a bug, attach the integration's diagnostics: **Settings → Devices & services → E.ON Next Home → ⋮ → Download diagnostics**. It holds what the integration last read from E.ON Next (the car's status and charging plan, tariff rates, when each part last updated and any error) with the API key, access token, account number, E.ON's device IDs and the car's name removed.

---

## Disclaimer

This project is not affiliated with, endorsed by, or officially connected to E.ON Next or Octopus Energy. Use at your own risk.
