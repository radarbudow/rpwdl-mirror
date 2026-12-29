"""Strażnik serwera skyron-engine działający POZA serwerem (29.12.2026, zgoda właściciela).

Stary strażnik (landradar/server-watchdog.yml) chodził na tym samym serwerze, więc gdy serwer padł, nie miał kto go
podnieść. Ten działa na darmowych runnerach GitHuba (repo publiczne). Objaw awarii: zadania serwerowe w repozytoriach
radarbudow / radarmed / landradar czekają w kolejce > STUCK_MIN min i żadne nie trwa. Wtedy restart przez API Hetznera:
najpierw miękki (reboot), po ESCALATE_MIN twardy (reset), potem najwyżej jedno działanie na COOLDOWN_MIN.
Sekrety: HCLOUD_TOKEN (API Hetznera), WATCH_TOKEN (odczyt Actions w 3 prywatnych repozytoriach). Bez sekretów – nic nie robi."""
import datetime as dt
import json
import os
import urllib.request

REPOS = ["radarbudow/radarbudow", "radarbudow/radarmed", "radarbudow/landradar"]
SERVER = os.environ.get("HCLOUD_SERVER", "skyron-engine")
STUCK_MIN, ESCALATE_MIN, COOLDOWN_MIN = 25, 20, 60
STATE = "watch_state.json"
now = dt.datetime.now(dt.timezone.utc)


def req(url, token, method="GET", body=None):
    r = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                                        "Content-Type": "application/json", "User-Agent": "skyron-watch"})
    with urllib.request.urlopen(r, timeout=30) as f:
        return json.loads(f.read() or b"{}")


def age(ts):
    return (now - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 60


def main():
    gt, ht = os.environ.get("WATCH_TOKEN"), os.environ.get("HCLOUD_TOKEN")
    if not gt or not ht:
        print("::warning::brak sekretów WATCH_TOKEN / HCLOUD_TOKEN – strażnik nieaktywny")
        return
    oldest, running = 0.0, 0
    for repo in REPOS:
        for st in ("queued", "in_progress"):
            runs = req(f"https://api.github.com/repos/{repo}/actions/runs?status={st}&per_page=50", gt)["workflow_runs"]
            if st == "in_progress":
                running += sum(1 for r in runs if age(r["updated_at"]) < 15)
            else:
                oldest = max([oldest] + [age(r["created_at"]) for r in runs])
    print(f"najstarsze w kolejce: {oldest:.0f} min, trwające (aktywne): {running}")
    try:
        state = json.load(open(STATE))
    except Exception:
        state = {"actions": []}
    if oldest < STUCK_MIN or running:
        if state.get("actions"):
            state["actions"] = []
            json.dump(state, open(STATE, "w"), indent=1)
            print("serwer działa – reset licznika")
        return
    last = state["actions"][-1] if state["actions"] else None
    if last and age(last["at"]) < (ESCALATE_MIN if len(state["actions"]) == 1 else COOLDOWN_MIN):
        print(f"czekam po ostatnim działaniu ({last['kind']}, {age(last['at']):.0f} min temu)")
        return
    srv = req(f"https://api.hetzner.cloud/v1/servers?name={SERVER}", ht)["servers"][0]
    if srv["status"] == "off":
        kind = "poweron"
    elif not last or last["kind"] == "reset":
        kind = "reboot"
    else:
        kind = "reset"
    req(f"https://api.hetzner.cloud/v1/servers/{srv['id']}/actions/{kind}", ht, "POST", {})
    state["actions"] = (state["actions"] + [{"kind": kind, "at": now.isoformat(), "queued_min": round(oldest)}])[-10:]
    json.dump(state, open(STATE, "w"), indent=1)
    print(f"::warning::serwer {SERVER} ({srv['status']}): wykonano {kind}")


if __name__ == "__main__":
    main()
