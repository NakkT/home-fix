"""Nest thermostats for the home monitor: see and change the temperature.

Google's official way in is the Smart Device Management (SDM) API. You sign in once on
the computer that runs the monitor, and this file keeps that sign-in on that computer:

    your browser  ->  home_monitor.py + nest.py  ->  Google  ->  thermostat

The sign-in never goes to the browser, the public website or GitHub. It is saved in your
user folder (see private_path), outside this project, so it can't be committed by mistake.

Who may change the temperature (home_monitor.py asks allowed() first):
  - this computer: always
  - a phone or laptop on your Wi-Fi: after you type in a code shown on this computer
  - other websites open in your browser: never

With --simulate, two pretend thermostats are shown and Google is never contacted.
"""

import hashlib
import http.client
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SDM = "https://smartdevicemanagement.googleapis.com/v1"
TOKEN_URL = "https://www.googleapis.com/oauth2/v4/token"
SIGN_IN_URL = "https://nestservices.google.com/partnerconnections"
SCOPE = "https://www.googleapis.com/auth/sdm.service"

COLDEST, HOTTEST = 8.8, 32.3   # Celsius: 48 to 90 F
LIST_SECONDS = 20              # Google allows 5 looks a minute. Every open page shares one.
CODE_SECONDS = 600             # a phone code or a started sign-in lasts 10 minutes
CODE_TRIES = 5                 # wrong guesses before a phone code stops working


class NestError(Exception):
    """A problem to show on the page, in plain words."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def private_path():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "HomeFix" / "nest.json"


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def temperature(value):
    """A safe Celsius temperature, or an error. Nothing else is ever sent to Google."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise NestError("That isn't a temperature.")
    if not COLDEST <= value <= HOTTEST:
        raise NestError("Pick a temperature between 48 and 90 °F (9 and 32 °C).")
    return round(float(value), 2)


def tidy(device):
    """The few facts the page needs, from Google's long description of a device."""
    traits = device.get("traits", {})

    def trait(name):
        return traits.get("sdm.devices.traits." + name, {})

    rooms = [p.get("displayName") for p in device.get("parentRelations", [])]
    eco = trait("ThermostatEco").get("mode") == "MANUAL_ECO"
    goal = trait("ThermostatEco" if eco else "ThermostatTemperatureSetpoint")
    return {
        "id": device["name"].rsplit("/", 1)[-1],
        "name": trait("Info").get("customName") or next((r for r in rooms if r), None) or "Thermostat",
        "online": trait("Connectivity").get("status") != "OFFLINE",
        "scale": "C" if trait("Settings").get("temperatureScale") == "CELSIUS" else "F",
        "now": trait("Temperature").get("ambientTemperatureCelsius"),
        "humidity": trait("Humidity").get("ambientHumidityPercent"),
        "doing": trait("ThermostatHvac").get("status", "OFF"),
        "mode": trait("ThermostatMode").get("mode", "OFF"),
        "modes": [m for m in trait("ThermostatMode").get("availableModes", []) if m != "OFF"],
        "eco": eco,
        "heat": goal.get("heatCelsius"),
        "cool": goal.get("coolCelsius"),
    }


class Google:
    """Talks to Google with the saved sign-in."""

    def __init__(self, saved, opener=urllib.request.urlopen):
        self.saved, self.open = saved, opener
        self.token, self.token_until = None, 0

    def _ask(self, request):
        """Returns (http status, answer)."""
        try:
            with self.open(request, timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read())
            except ValueError:
                return e.code, {}
        except (OSError, ValueError, http.client.HTTPException):
            raise NestError("Couldn't reach Google. Check the internet connection and try again.", 502) from None

    def _get_token(self, **extra):
        form = {"client_id": self.saved["client_id"], "client_secret": self.saved["client_secret"], **extra}
        status, answer = self._ask(urllib.request.Request(TOKEN_URL, urllib.parse.urlencode(form).encode()))
        if status != 200 or not answer.get("access_token"):
            reason = answer.get("error")
            if reason == "invalid_grant":
                raise NestError("Google's sign-in has run out. Sign in again.", 401)
            if reason in ("invalid_client", "unauthorized_client"):
                raise NestError("Google didn't accept the client ID and secret. Check them and set up again.", 401)
            raise NestError("Google didn't complete the sign-in. Try again in a minute.", 502)
        self.token = answer["access_token"]
        self.token_until = time.time() + answer.get("expires_in", 3600) - 120
        return answer

    def finish_sign_in(self, code, redirect):
        answer = self._get_token(code=code, grant_type="authorization_code", redirect_uri=redirect)
        if not answer.get("refresh_token"):
            raise NestError("Google didn't send a lasting sign-in. Sign in again.", 502)
        return answer["refresh_token"]

    def call(self, path, body=None, retry=True):
        if time.time() >= self.token_until:
            self._get_token(refresh_token=self.saved["refresh_token"], grant_type="refresh_token")
        status, answer = self._ask(urllib.request.Request(
            f"{SDM}/enterprises/{self.saved['project_id']}/{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}))
        if status == 200:
            return answer
        if status == 401 and retry:
            self.token_until = 0
            return self.call(path, body, retry=False)
        error = answer.get("error")
        said = str(error.get("message") or "") if isinstance(error, dict) else ""
        if status == 429:
            raise NestError("Google only allows a few changes a minute. Wait a minute and try again.", 429)
        if status in (401, 403, 404):
            raise NestError("Google says this sign-in can't use the thermostats. Check the Device Access project ID, "
                            "then sign in again. " + said, 502)
        raise NestError("The thermostat didn't accept that. " + said, 502)

    def devices(self):
        return self.call("devices").get("devices", [])

    def command(self, device_id, name, params):
        self.call(f"devices/{device_id}:executeCommand", {"command": "sdm.devices.commands." + name, "params": params})


class PretendGoogle:
    """Two thermostats that live only in memory and follow the same rules as real ones."""

    def __init__(self):
        def device(key, name, now, mode, **goal):
            traits = {
                "Info": {"customName": name}, "Connectivity": {"status": "ONLINE"},
                "Settings": {"temperatureScale": "FAHRENHEIT"}, "Humidity": {"ambientHumidityPercent": 41},
                "Temperature": {"ambientTemperatureCelsius": now}, "ThermostatHvac": {"status": "OFF"},
                "ThermostatMode": {"mode": mode, "availableModes": ["HEAT", "COOL", "HEATCOOL", "OFF"]},
                "ThermostatEco": {"mode": "OFF", "availableModes": ["OFF", "MANUAL_ECO"], "heatCelsius": 15.5, "coolCelsius": 26.0},
                "ThermostatTemperatureSetpoint": goal}
            return {"name": "enterprises/pretend/devices/" + key, "type": "sdm.devices.types.THERMOSTAT",
                    "traits": {"sdm.devices.traits." + k: v for k, v in traits.items()}}

        self.all = [device("downstairs", "Downstairs", 20.3, "HEAT", heatCelsius=21.1),
                    device("bedroom", "Bedroom", 21.8, "HEATCOOL", heatCelsius=18.9, coolCelsius=23.9)]
        self._heat_or_cool()

    def _heat_or_cool(self):
        for d in self.all:
            t = tidy(d)
            heating = t["mode"] in ("HEAT", "HEATCOOL") and (t["heat"] or -99) > t["now"]
            cooling = t["mode"] in ("COOL", "HEATCOOL") and (t["cool"] or 99) < t["now"]
            d["traits"]["sdm.devices.traits.ThermostatHvac"]["status"] = "HEATING" if heating else "COOLING" if cooling else "OFF"

    def devices(self):
        return json.loads(json.dumps(self.all))

    def command(self, device_id, name, params):
        traits = next(d for d in self.all if d["name"].endswith("/" + device_id))["traits"]
        trait, action = name.split(".")
        mode = traits["sdm.devices.traits.ThermostatMode"]["mode"]
        if trait == "ThermostatTemperatureSetpoint":
            needs = {"SetHeat": "HEAT", "SetCool": "COOL", "SetRange": "HEATCOOL"}[action]
            if mode != needs or traits["sdm.devices.traits.ThermostatEco"]["mode"] != "OFF":
                raise NestError("The thermostat didn't accept that. Command not allowed in current thermostat mode.", 502)
        if name == "ThermostatMode.SetMode":
            goal = {"HEAT": {"heatCelsius": 20.0}, "COOL": {"coolCelsius": 24.0}, "HEATCOOL": {"heatCelsius": 20.0, "coolCelsius": 24.0}}
            traits["sdm.devices.traits.ThermostatTemperatureSetpoint"] = goal.get(params["mode"], {})
        traits["sdm.devices.traits." + trait].update(params)
        self._heat_or_cool()


class Nest:
    """Everything the monitor's web page can ask for."""

    def __init__(self, port, pretend=False, path=None):
        self.redirect = f"http://localhost:{port}/nest/callback"
        self.pretend = pretend
        self.path = None if pretend else Path(path or private_path())
        self.lock = threading.RLock()
        self.saved = self._load()
        self.google = PretendGoogle() if pretend else Google(self.saved)
        self.sign_in = None   # (secret word, when it runs out)
        self.code = None      # [phone code, when it runs out, tries left]
        self._forget_list()

    # ---- what is saved on this computer ----

    def _load(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
            return saved if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fresh = self.path.with_suffix(".new")
            fresh.unlink(missing_ok=True)
            # 0o600: only your own user account can read it. (On Windows the folder already sees to that.)
            with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                json.dump(self.saved, f, indent=2)
            os.replace(fresh, self.path)
        except OSError as e:
            raise NestError(f"Couldn't save to {self.path}: {e.strerror}", 500) from None

    def _forget_list(self):
        self.list, self.list_at, self.list_error = [], 0, None

    # ---- who may use it ----

    def allowed(self, same_computer, token):
        return same_computer or bool(token) and fingerprint(token) in self.saved.get("phones", [])

    def new_code(self):
        with self.lock:
            self.code = [f"{secrets.randbelow(10**6):06}", time.time() + CODE_SECONDS, CODE_TRIES]
            return {"code": self.code[0]}

    def pair(self, typed):
        """Swap the code for a long random token that the phone keeps. Each code works once."""
        with self.lock:
            if not self.code or time.time() > self.code[1] or self.code[2] <= 0:
                raise NestError("There's no code waiting. Get a new one on the home computer.", 403)
            self.code[2] -= 1
            if not secrets.compare_digest(str(typed).strip().encode(), self.code[0].encode()):
                raise NestError("That code isn't right." if self.code[2] else "Too many wrong tries. Get a new code on the home computer.", 403)
            self.code = None
            token = secrets.token_urlsafe(32)
            self.saved["phones"] = (self.saved.get("phones", []) + [fingerprint(token)])[-20:]
            self._save()
            return token

    # ---- setting up and signing in ----

    def set_up(self, project_id, client_id, client_secret):
        project_id, client_id, client_secret = (str(v or "").strip() for v in (project_id, client_id, client_secret))
        if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", project_id):
            raise NestError("The project ID should look like 32c4c2bc-fe0d-461b-b51c-f3885afff2f0. It's on the Device Access page, not the Google Cloud one.")
        if not re.fullmatch(r"[\w.-]+\.apps\.googleusercontent\.com", client_id):
            raise NestError("The client ID should end in .apps.googleusercontent.com.")
        if not re.fullmatch(r"[\w-]{10,200}", client_secret):
            raise NestError("The client secret doesn't look complete. Copy it again.")
        with self.lock:
            self.saved = {"project_id": project_id, "client_id": client_id, "client_secret": client_secret,
                          "phones": self.saved.get("phones", [])}
            self._save()
            self.google = Google(self.saved)
            self._forget_list()

    def start_sign_in(self):
        with self.lock:
            if "project_id" not in self.saved:
                raise NestError("Fill in the three values first.")
            word = secrets.token_urlsafe(24)
            self.sign_in = (word, time.time() + CODE_SECONDS)
            return {"url": f"{SIGN_IN_URL}/{self.saved['project_id']}/auth?" + urllib.parse.urlencode({
                "redirect_uri": self.redirect, "access_type": "offline", "prompt": "consent", "response_type": "code",
                "client_id": self.saved["client_id"], "scope": SCOPE, "state": word})}

    def finish_sign_in(self, query):
        """Google sends the browser back here. The secret word proves that we started it."""
        q = urllib.parse.parse_qs(query)
        with self.lock:
            started, self.sign_in = self.sign_in, None
            word = q.get("state", [""])[0]
            if not started or time.time() > started[1] or not secrets.compare_digest(word.encode(), started[0].encode()):
                raise NestError("That sign-in wasn't started here, or it took too long. Go back and try again.", 403)
            if not q.get("code"):
                raise NestError("Google didn't give permission. Go back and try again.", 403)
            self.saved["refresh_token"] = self.google.finish_sign_in(q["code"][0], self.redirect)
            self._save()
            self._forget_list()

    def disconnect(self):
        """Forget the Google sign-in and every phone."""
        with self.lock:
            self.saved = {}
            if self.path:
                try:
                    self.path.unlink(missing_ok=True)
                except OSError as e:
                    raise NestError(f"Couldn't delete {self.path}: {e.strerror}", 500) from None
                self.google = Google(self.saved)
            self._forget_list()

    # ---- thermostats ----

    def status(self, same_computer):
        with self.lock:
            out = {"here": same_computer, "pretend": self.pretend, "thermostats": []}
            if same_computer:
                out["redirect"] = self.redirect
            if not self.pretend and "refresh_token" not in self.saved:
                return dict(out, state="signin" if "project_id" in self.saved else "setup")
            if time.time() - self.list_at > (0 if self.pretend else LIST_SECONDS):
                self.list_at = time.time()
                try:
                    self.list = [tidy(d) for d in self.google.devices() if d.get("type") == "sdm.devices.types.THERMOSTAT"]
                    self.list_error = None
                except NestError as e:
                    self.list_error = e
            if self.list_error:
                out["error"] = str(self.list_error)
                if self.list_error.status == 401:
                    return dict(out, state="signin")
            return dict(out, state="ok", thermostats=self.list)

    def _find(self, device_id):
        """Only thermostats Google listed can be changed."""
        for t in self.list:
            if t["id"] == device_id:
                return t
        raise NestError("That thermostat isn't in the list. Reload the page.", 404)

    def set_temperature(self, device_id, heat=None, cool=None):
        with self.lock:
            t = self._find(device_id)
            if t["eco"] or t["mode"] == "OFF":
                raise NestError("Turn off Eco or turn the thermostat on first.")
            goal = {}
            if t["mode"] in ("HEAT", "HEATCOOL"):
                goal["heatCelsius"] = temperature(heat)
            if t["mode"] in ("COOL", "HEATCOOL"):
                goal["coolCelsius"] = temperature(cool)
            if len(goal) == 2 and goal["heatCelsius"] >= goal["coolCelsius"]:
                raise NestError("The heat setting has to be lower than the cool setting.")
            action = {"HEAT": "SetHeat", "COOL": "SetCool", "HEATCOOL": "SetRange"}[t["mode"]]
            self.google.command(device_id, "ThermostatTemperatureSetpoint." + action, goal)
            # Show the change now. The next look at Google confirms it.
            t["heat"], t["cool"] = goal.get("heatCelsius"), goal.get("coolCelsius")

    def turn_on(self, device_id, mode):
        """Leave Eco, or start heating or cooling when it's off: until then no temperature can be set."""
        with self.lock:
            t = self._find(device_id)
            if t["eco"]:
                self.google.command(device_id, "ThermostatEco.SetMode", {"mode": "OFF"})
            elif t["mode"] == "OFF" and mode in t["modes"]:
                self.google.command(device_id, "ThermostatMode.SetMode", {"mode": mode})
            else:
                raise NestError("That thermostat is already on.")
            self.list_at = 0  # its temperature settings are different now, so look again
