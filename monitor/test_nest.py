"""Checks the thermostat code without touching a real thermostat or Google.

    python3 test_nest.py            # Windows: py test_nest.py
"""

import http.client
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

from home_monitor import ONLINE_SITE, Monitor, make_handler
from nest import Google, Nest, NestError, PretendGoogle

PROJECT = "32c4c2bc-fe0d-461b-b51c-f3885afff2f0"
CLIENT, SECRET = "123-abc.apps.googleusercontent.com", "GOCSPX-pretend-secret"


class FakeGoogle:
    """Stands in for Google's servers: checks each request and answers like the real ones."""

    def __init__(self):
        self.home, self.sent, self.token_error = PretendGoogle(), [], None

    def __call__(self, request, timeout):
        body = request.data
        if "/token" in request.full_url:
            form = dict(urllib.parse.parse_qsl(body.decode()))
            self.sent.append(("token", form))
            if self.token_error:
                raise urllib.error.HTTPError(request.full_url, 400, "", {}, io.BytesIO(json.dumps({"error": self.token_error}).encode()))
            return Answer({"access_token": "short", "expires_in": 3599, "refresh_token": "lasting"})
        assert request.headers["Authorization"] == "Bearer short"
        path = request.full_url.split("/enterprises/" + PROJECT + "/")[1]
        self.sent.append((path, json.loads(body) if body else None))
        if path == "devices":
            camera = {"name": "enterprises/x/devices/cam", "type": "sdm.devices.types.CAMERA", "traits": {}}
            return Answer({"devices": self.home.devices() + [camera]})
        command = json.loads(body)
        self.home.command(path.split("/")[1].split(":")[0], command["command"].replace("sdm.devices.commands.", ""), command["params"])
        return Answer({})


class Answer(io.BytesIO):
    status = 200

    def __init__(self, data):
        super().__init__(json.dumps(data).encode())


class RealClient(unittest.TestCase):
    """The code that talks to Google, against FakeGoogle."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "HomeFix" / "nest.json"
        self.fake = FakeGoogle()
        self.nest = Nest(8765, path=self.path)

    def sign_in(self):
        self.nest.set_up(PROJECT, CLIENT, SECRET)
        self.nest.google.open = self.fake
        url = urllib.parse.urlsplit(self.nest.start_sign_in()["url"])
        q = dict(urllib.parse.parse_qsl(url.query))
        self.assertEqual(q["redirect_uri"], "http://localhost:8765/nest/callback")
        self.nest.finish_sign_in(urllib.parse.urlencode({"state": q["state"], "code": "abc"}))

    def test_sign_in_list_and_set(self):
        self.assertEqual(self.nest.status(True)["state"], "setup")
        self.sign_in()
        listed = self.nest.status(True)["thermostats"]
        self.assertEqual([t["name"] for t in listed], ["Downstairs", "Bedroom"])
        self.nest.set_temperature("downstairs", heat=20)
        self.assertEqual(self.fake.sent[-1], ("devices/downstairs:executeCommand", {
            "command": "sdm.devices.commands.ThermostatTemperatureSetpoint.SetHeat", "params": {"heatCelsius": 20.0}}))
        self.nest.set_temperature("bedroom", heat=19, cool=25)
        self.assertEqual(self.fake.sent[-1][1]["params"], {"heatCelsius": 19.0, "coolCelsius": 25.0})
        # A restart keeps the sign-in, and the page is never given any of it.
        again = Nest(8765, path=self.path)
        again.google.open = self.fake
        shown = json.dumps(again.status(True))
        self.assertIn("Bedroom", shown)
        for private in (SECRET, CLIENT, "lasting", "short"):
            self.assertNotIn(private, shown)

    def test_many_pages_share_one_look(self):
        self.sign_in()
        for _ in range(10):
            self.nest.status(True)
        self.assertEqual([s[0] for s in self.fake.sent].count("devices"), 1)

    def test_bad_temperatures_never_reach_google(self):
        self.sign_in()
        self.nest.status(True)
        before = len(self.fake.sent)
        for heat in (None, True, "20", float("nan"), float("inf"), 5, 40):
            with self.assertRaises(NestError):
                self.nest.set_temperature("downstairs", heat=heat)
        with self.assertRaises(NestError):
            self.nest.set_temperature("bedroom", heat=25, cool=20)
        with self.assertRaises(NestError):
            self.nest.set_temperature("cam", heat=20)
        self.assertEqual(len(self.fake.sent), before)

    def test_sign_in_must_start_here_and_works_once(self):
        self.nest.set_up(PROJECT, CLIENT, SECRET)
        self.nest.google.open = self.fake
        with self.assertRaises(NestError):
            self.nest.finish_sign_in("state=&code=abc")
        self.nest.start_sign_in()
        with self.assertRaises(NestError):
            self.nest.finish_sign_in("state=wrong&code=abc")
        self.assertEqual(self.fake.sent, [])

    def test_expired_sign_in_asks_again(self):
        self.sign_in()
        self.nest.google.token_until, self.fake.token_error = 0, "invalid_grant"
        status = self.nest.status(True)
        self.assertEqual(status["state"], "signin")
        self.assertIn("run out", status["error"])

    def test_disconnect_deletes_the_file(self):
        self.sign_in()
        self.assertTrue(self.path.exists())
        self.nest.disconnect()
        self.assertFalse(self.path.exists())


class WebPage(unittest.TestCase):
    """Who the monitor lets in."""

    def setUp(self):
        self.nest = Nest(0, pretend=True)
        handler = make_handler(Monitor(30, "ok"), self.nest)
        test = self
        test.same = True

        class FromElsewhere(handler):
            def same_computer(self):
                return test.same

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FromElsewhere)
        self.host = f"localhost:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection(self.host, timeout=5)
        send = {"Host": self.host}
        if method == "POST":
            send.update({"Origin": "http://" + self.host, "Content-Type": "application/json"})
        send.update({k.replace("_", "-"): v for k, v in headers.items()})
        c.request(method, path, None if body is None else json.dumps(body), send)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, json.loads(data) if r.getheader("Content-Type") == "application/json" else None

    def heat(self):
        return self.nest.google.all[0]["traits"]["sdm.devices.traits.ThermostatTemperatureSetpoint"]["heatCelsius"]

    def test_this_computer_can_change_it(self):
        self.ask("GET", "/api/nest")
        r, _ = self.ask("POST", "/api/nest/set", {"id": "downstairs", "heat": 19})
        self.assertEqual((r.status, self.heat()), (200, 19.0))

    def test_other_websites_cannot(self):
        self.ask("GET", "/api/nest")
        before = self.heat()
        change = {"id": "downstairs", "heat": 30}
        for bad in ({"Origin": "https://evil.example"}, {"Origin": ONLINE_SITE}, {"Origin": "null"}, {"Origin": ""},
                    {"Content_Type": "text/plain"}, {"Host": "evil.example"}):
            self.assertEqual(self.ask("POST", "/api/nest/set", change, **bad)[0].status, 403, bad)
        self.assertEqual(self.heat(), before)
        for path in ("/api/nest", "/api/nest?x=1"):
            r, _ = self.ask("GET", path, Origin=ONLINE_SITE)
            self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        r, _ = self.ask("OPTIONS", "/api/nest/set", Origin=ONLINE_SITE)
        self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
        # The network status stays readable by the online copy, as before.
        r, _ = self.ask("GET", "/api/agent", Origin=ONLINE_SITE)
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), ONLINE_SITE)
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")

    def test_a_phone_needs_the_code(self):
        self.same = False
        self.assertEqual(self.ask("GET", "/api/nest")[1], {"state": "locked", "thermostats": []})
        for action in ("set", "on", "setup", "signin", "code", "disconnect"):
            self.assertEqual(self.ask("POST", "/api/nest/" + action, {})[0].status, 403, action)
        self.assertEqual(self.ask("GET", "/nest/callback?state=x")[0].status, 403)
        code = self.nest.new_code()["code"]
        r, _ = self.ask("POST", "/api/nest/pair", {"code": code})
        cookie = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly; SameSite=Strict", cookie)
        cookie = cookie.split(";")[0]
        self.assertEqual(self.ask("GET", "/api/nest", Cookie=cookie)[1]["state"], "ok")
        self.assertEqual(self.ask("POST", "/api/nest/set", {"id": "downstairs", "heat": 18}, Cookie=cookie)[0].status, 200)
        # Still not the Google account, and the code is used up.
        self.assertEqual(self.ask("POST", "/api/nest/disconnect", {}, Cookie=cookie)[0].status, 403)
        self.assertEqual(self.ask("POST", "/api/nest/pair", {"code": code})[0].status, 403)

    def test_guessing_the_code_stops_working(self):
        self.same = False
        code = self.nest.new_code()["code"]
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.ask("POST", "/api/nest/pair", {"code": wrong})
        self.assertEqual(self.ask("POST", "/api/nest/pair", {"code": code})[0].status, 403)


if __name__ == "__main__":
    unittest.main()
