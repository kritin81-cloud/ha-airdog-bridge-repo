#!/usr/bin/env python3
"""
Airdog / Beiang air purifier  <->  Home Assistant bridge.

Reverse-engineered from the official "Airdog X" Android app
(com.beiangtech.cleaner). It:

  1. Logs in to the vendor's cloud REST API (same endpoints the app uses).
  2. Fetches the list of purifiers bound to the account.
  3. Connects to the vendor's cloud MQTT broker (same one the app uses)
     to receive live sensor data and to publish control commands.
  4. Publishes Home Assistant MQTT Discovery config + state to your
     local HA MQTT broker, and listens for HA commands to forward
     back to the purifier.

NOTE on uncertain bits (clearly marked below): the decompiled app is
inconsistent about whether it addresses a purifier's command topics by
`userId` or `userNo` (both come back from login and are often equal,
but not guaranteed). If control commands don't reach your device, flip
CMD_ID_FIELD between "userId" and "userNo" below and watch the logs.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time

import requests
import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("airdog-bridge")

# ---------------------------------------------------------------------------
# Config (from add-on options / environment)
# ---------------------------------------------------------------------------
AIRDOG_LOGIN = os.environ["AIRDOG_LOGIN"]
AIRDOG_PASSWORD = os.environ["AIRDOG_PASSWORD"]
AIRDOG_REGION = os.environ.get("AIRDOG_REGION", "cn")  # "cn" or "abroad"

HA_MQTT_HOST = os.environ.get("MQTT_HOST", "core-mosquitto")
HA_MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
HA_MQTT_USER = os.environ.get("MQTT_USER", "") or None
HA_MQTT_PASSWORD = os.environ.get("MQTT_PASSWORD", "") or None

POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "30"))

# Which login-response field to use when addressing a device's command
# topics. The app itself is inconsistent (see note above) - "userId" is
# what most of the control code paths (switch/speed/lock/reset) use.
CMD_ID_FIELD = "userId"
# Which field to use for the *subscribe* topics that carry sensor data.
# The app subscribes using each device's deviceNo here.
DATA_ID_FIELD = "deviceNo"

if AIRDOG_REGION == "abroad":
    API_BASE = "http://app.us.beiangkeji.com"
    MQTT_BROKER_HOST = "mqtt.us.beiangkeji.com"
else:
    API_BASE = "http://app.beiangkeji.com"
    MQTT_BROKER_HOST = "mqtt.beiangkeji.com"

MQTT_BROKER_PORT = 1883
MQTT_BROKER_USER = "rabbitmq"
MQTT_BROKER_PASSWORD = "senthink123!"

LOGIN_URL = f"{API_BASE}:9011/challenger/app/login/appId/A0I000I000I00100"
USERDEVICE_URL = f"{API_BASE}:9001/columbia/app/getUserDevice"

TOPIC_SWITCH = "purifier/app/switch/{id}"
TOPIC_CHANGE_GEAR = "purifier/app/changeSpeed/{id}"
TOPIC_RESET_CLEAN = "purifier/app/resetClean/{id}"
TOPIC_SEND_PM = "purifier/server/app/sendPm/{id}"
TOPIC_OFFLINE = "purifier/server/app/dvcOfflineReply/{id}"

HA_DISCOVERY_PREFIX = "homeassistant"

# Gear ("paramCode") values used by changeSpeed, taken from the app:
GEAR_AUTO = "0A"
GEAR_SLEEP = "0B"
# Any other value ("01".."0x..") is a manual wind-speed level; the app
# sends the level as a two-digit hex string, e.g. "01","02","03"...
PRESET_AUTO = "auto"
PRESET_SLEEP = "sleep"
# Shown/selected whenever wind speed is set manually (not via Auto/Sleep).
# Being a real, distinct entry in preset_modes (not an empty/None state)
# makes HA's UI reliably show Auto as unselected and re-clickable.
PRESET_MANUAL = "manual"


def md5_upper(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest().upper()


class AirdogAccount:
    """Handles the vendor REST login + device list."""

    def __init__(self, login_name, password):
        self.login_name = login_name
        self.password = password
        self.token = None
        self.user_id = None
        self.user_no = None

    def login(self):
        body = {
            "language": "en",
            "loginName": self.login_name,
            "password": md5_upper(self.password),
            "clientType": "android",
            "clientId": "ha-bridge",
        }
        log.info("Logging in to Airdog cloud as %s ...", self.login_name)
        r = requests.post(LOGIN_URL, json=body, timeout=15)
        r.raise_for_status()
        data = r.json()
        log.debug("login response: %s", data)
        if str(data.get("code")) not in ("0", "200", "success", "None"):
            # The app's success code varies by server build; log loudly
            # instead of crashing so you can see the raw response.
            log.warning("Login response code=%s msg=%s", data.get("code"), data.get("msg"))
        self.token = data.get("token")
        self.user_id = data.get("id") or data.get("userId")
        self.user_no = data.get("userNo")
        if not self.user_id and not self.user_no:
            raise RuntimeError(f"Login did not return a user id. Raw response: {data}")
        log.info("Logged in. userId=%s userNo=%s", self.user_id, self.user_no)

    def get_devices(self):
        # The app builds this URL as:
        #   USERDEVICE_URL + "/appId/A0I000I000I00100/token/" + token
        # and sends the *userNo* (not the numeric login id) as "userId" in
        # the JSON body. Both quirks are taken straight from the app's code.
        url = f"{USERDEVICE_URL}/appId/A0I000I000I00100/token/{self.token}"
        body = {"userId": self.user_no}
        r = requests.post(url, json=body, timeout=15)
        r.raise_for_status()
        data = r.json()
        # Logged at INFO (not debug) on purpose: the exact shape of this
        # response is reverse-engineered and may vary. Check this log line
        # if device discovery ever breaks.
        log.info("Raw device list response: %s", data)

        devices = data.get("data")
        if devices is None:
            for key in ("list", "rows", "content", "records", "items"):
                if isinstance(data.get(key), list):
                    devices = data[key]
                    break
        if isinstance(devices, dict):
            for key in ("list", "rows", "content", "records", "items"):
                if isinstance(devices.get(key), list):
                    devices = devices[key]
                    break
        if not isinstance(devices, list):
            devices = []
        return devices


class Purifier:
    def __init__(self, raw: dict, account: AirdogAccount):
        self.raw = raw
        self.account = account
        self.device_no = raw.get("deviceNo") or raw.get("deviceId")
        self.name = raw.get("deviceName") or f"Airdog {self.device_no}"
        self.product_id = raw.get("productId", "")
        self.factory_id = raw.get("factoryId", "")
        # MQTT discovery topics only allow [a-zA-Z0-9_-], but deviceNo is
        # often a MAC address like "D0:BA:E4:BB:83:95" - sanitize it for use
        # in topic/unique_id strings. The *cloud* topics (TOPIC_SEND_PM etc.)
        # still use the raw self.device_no, unaffected by this.
        safe_device_no = re.sub(r"[^a-zA-Z0-9_-]", "_", self.device_no)
        self.unique_id = f"airdog_{safe_device_no}"

        # Current on/off bits for the 3 toggles packed into contentData
        # byte[4] (see apply_mqtt_payload). Needed because sending a new
        # paramCode requires specifying the state of *all three* bits at
        # once, not just the one being changed.
        self.ai_light_state = 0
        self.ai_sleep_state = 0
        self.lock_state = 0

        # Number of manual wind-speed levels. Taken from the app's own
        # per-model lookup (PurifierControlActivity.getDeviceInfo).
        dvc_model = raw.get("dvcModel", "") or ""
        if "JY300" in dvc_model:
            self.max_speed = 3
        elif "X5" in dvc_model or "MINI" in dvc_model:
            self.max_speed = 4
        else:
            self.max_speed = 5

        self.state = {
            "power": None,       # "ON"/"OFF"
            "online": None,
            "pm25": None,
            "temperature": None,
            "humidity": None,
            "formaldehyde": None,
            "battery": None,
            "ai_sleep": None,    # "ON"/"OFF" - Intelligent/Smart Sleep
            "ai_light": None,    # "ON"/"OFF" - night light
            "child_lock": None,  # "ON"/"OFF"
            "preset_mode": None,  # "auto" / "sleep" / None (manual speed)
            "percentage": None,   # 1..max_speed when not on a preset
        }

    def build_smart_paramcode(self, which: str, turn_on: bool):
        """Reproduces PurifierControlActivity.getSmartCtrOpt(order):
        contentData byte[4]'s 4-bit value is (light<<2 | sleep<<1 | lock),
        and the app sends it back as "0" + one hex digit.
        """
        light, sleep, lock = self.ai_light_state, self.ai_sleep_state, self.lock_state
        if which == "ai_light":
            light = 1 if turn_on else 0
        elif which == "ai_sleep":
            sleep = 1 if turn_on else 0
        elif which == "child_lock":
            lock = 1 if turn_on else 0
        value = (light << 2) | (sleep << 1) | lock
        return f"0{value:x}"

    @property
    def cmd_id(self):
        return self.account.user_id if CMD_ID_FIELD == "userId" else self.account.user_no

    @property
    def data_id(self):
        return self.device_no if DATA_ID_FIELD == "deviceNo" else self.account.user_no

    def apply_mqtt_payload(self, payload: dict):
        content = payload.get("contentData")
        if content:
            try:
                raw_bytes = bytes.fromhex(content)
                switch_byte = raw_bytes[2]
                if switch_byte == 2:
                    self.state["online"] = False
                else:
                    self.state["online"] = True
                    self.state["power"] = "ON" if switch_byte != 0 else "OFF"
            except Exception as e:  # noqa: BLE001
                log.debug("could not parse contentData %r: %s", content, e)

        for key, field in (
            ("pm25", "pm"),
            ("temperature", "temperature"),
            ("humidity", "humidity"),
            ("formaldehyde", "formal"),
            ("battery", "electric"),
        ):
            val = payload.get(field)
            if val not in (None, "", "null"):
                self.state[key] = val

        # byte[3] of contentData: 10=auto, 11=sleep gear, else=manual speed
        # level (1..max_speed).
        if content:
            try:
                raw_bytes = bytes.fromhex(content)
                gear = raw_bytes[3]
                if gear == 10:
                    self.state["preset_mode"] = "auto"
                    self.state["percentage"] = None
                elif gear == 11:
                    self.state["preset_mode"] = "sleep"
                    self.state["percentage"] = None
                else:
                    self.state["preset_mode"] = PRESET_MANUAL
                    self.state["percentage"] = gear
            except Exception as e:  # noqa: BLE001
                log.debug("could not parse gear byte from %r: %s", content, e)

        # byte[4] of contentData packs 3 toggle bits as a 4-bit value:
        # bit2=AI light (night light), bit1=AI/Intelligent sleep, bit0=child lock
        if content:
            try:
                raw_bytes = bytes.fromhex(content)
                bits = f"{raw_bytes[4]:04b}"
                self.ai_light_state = int(bits[1])
                self.ai_sleep_state = int(bits[2])
                self.lock_state = int(bits[3])
                self.state["ai_light"] = "ON" if self.ai_light_state else "OFF"
                self.state["ai_sleep"] = "ON" if self.ai_sleep_state else "OFF"
                self.state["child_lock"] = "ON" if self.lock_state else "OFF"
                log.info(
                    "Device reported toggle bits: ai_light=%s ai_sleep=%s "
                    "child_lock=%s power=%s (byte4=%r)",
                    self.state["ai_light"], self.state["ai_sleep"],
                    self.state["child_lock"], self.state["power"], raw_bytes[4],
                )
            except Exception as e:  # noqa: BLE001
                log.debug("could not parse toggle bits from %r: %s", content, e)


class Bridge:
    def __init__(self):
        self.account = AirdogAccount(AIRDOG_LOGIN, AIRDOG_PASSWORD)
        self.purifiers = {}  # device_no -> Purifier

        self.cloud = mqtt.Client(client_id=f"ha-bridge-{int(time.time())}")
        self.cloud.username_pw_set(MQTT_BROKER_USER, MQTT_BROKER_PASSWORD)
        self.cloud.on_connect = self._cloud_on_connect
        self.cloud.on_message = self._cloud_on_message

        self.ha = mqtt.Client(client_id="airdog_bridge_ha")
        if HA_MQTT_USER:
            self.ha.username_pw_set(HA_MQTT_USER, HA_MQTT_PASSWORD)
        self.ha.on_connect = self._ha_on_connect
        self.ha.on_message = self._ha_on_message

    # ---- setup -----------------------------------------------------
    def start(self):
        self.account.login()
        devices = self.account.get_devices()
        if not devices:
            log.warning("No devices returned for this account.")
        for raw in devices:
            p = Purifier(raw, self.account)
            self.purifiers[p.device_no] = p
            log.info("Found purifier: %s (deviceNo=%s)", p.name, p.device_no)

        self.ha.connect(HA_MQTT_HOST, HA_MQTT_PORT, keepalive=60)
        self.ha.loop_start()

        self.cloud.connect(MQTT_BROKER_HOST, MQTT_BROKER_PORT, keepalive=60)
        self.cloud.loop_start()

        threading.Thread(target=self._reauth_loop, daemon=True).start()

        log.info("Bridge running. Press Ctrl+C to stop.")
        while True:
            time.sleep(POLL_INTERVAL)

    def _reauth_loop(self):
        # Re-login periodically in case the vendor token/session expires.
        while True:
            time.sleep(6 * 3600)
            try:
                self.account.login()
            except Exception as e:  # noqa: BLE001
                log.error("re-login failed: %s", e)

    # ---- cloud MQTT (vendor broker) ---------------------------------
    def _cloud_on_connect(self, client, userdata, flags, rc):
        if rc != 0:
            log.error("Cloud MQTT connect failed rc=%s", rc)
            return
        log.info("Connected to Airdog cloud MQTT broker.")
        for p in self.purifiers.values():
            topic = TOPIC_SEND_PM.format(id=p.data_id)
            offline_topic = TOPIC_OFFLINE.format(id=p.data_id)
            client.subscribe(topic, qos=2)
            client.subscribe(offline_topic, qos=2)
            log.info("Subscribed to %s", topic)

    def _cloud_on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            log.debug("non-JSON message on %s: %s (%s)", msg.topic, msg.payload, e)
            return
        device_no = payload.get("deviceNo")
        p = self.purifiers.get(device_no)
        if not p:
            log.debug("message for unknown device %s", device_no)
            return
        p.apply_mqtt_payload(payload)
        self._publish_ha_state(p)

    def _publish_cloud_command(self, p: Purifier, topic_template: str, body: dict):
        topic = topic_template.format(id=p.cmd_id)
        self.cloud.publish(topic, json.dumps(body), qos=2)
        log.info("-> %s %s", topic, body)

    # ---- Home Assistant MQTT ----------------------------------------
    def _ha_on_connect(self, client, userdata, flags, rc):
        if rc != 0:
            log.error("HA MQTT connect failed rc=%s", rc)
            return
        log.info("Connected to Home Assistant MQTT broker.")
        for p in self.purifiers.values():
            self._publish_discovery(p)
            client.subscribe(f"airdog/{p.unique_id}/set/+")

    def _publish_discovery(self, p: Purifier):
        device = {
            "identifiers": [p.unique_id],
            "name": p.name,
            "manufacturer": "Airdog / Beiang",
            "model": p.product_id or "Air Purifier",
        }
        base = f"airdog/{p.unique_id}"

        fan_cfg = {
            "name": p.name,
            "unique_id": f"{p.unique_id}_fan",
            "state_topic": f"{base}/power/state",
            "command_topic": f"{base}/set/power",
            "payload_on": "ON",
            "payload_off": "OFF",
            "preset_mode_state_topic": f"{base}/preset/state",
            "preset_mode_command_topic": f"{base}/set/preset",
            "preset_modes": [PRESET_AUTO, PRESET_SLEEP, PRESET_MANUAL],
            "percentage_command_topic": f"{base}/set/percentage",
            "percentage_state_topic": f"{base}/percentage/state",
            "speed_range_min": 1,
            "speed_range_max": p.max_speed,
            "availability_topic": f"{base}/available",
            "device": device,
        }
        self.ha.publish(f"{HA_DISCOVERY_PREFIX}/fan/{p.unique_id}/config",
                         json.dumps(fan_cfg), retain=True)

        for key, name, icon in (
            ("ai_sleep", "Intelligent Sleep", "mdi:power-sleep"),
            ("ai_light", "Night Light", "mdi:lightbulb-night"),
            ("child_lock", "Child Lock", "mdi:lock"),
        ):
            switch_cfg = {
                "name": f"{p.name} {name}",
                "unique_id": f"{p.unique_id}_{key}",
                "state_topic": f"{base}/{key}/state",
                "command_topic": f"{base}/set/{key}",
                "payload_on": "ON",
                "payload_off": "OFF",
                "icon": icon,
                "availability_topic": f"{base}/available",
                "device": device,
            }
            self.ha.publish(f"{HA_DISCOVERY_PREFIX}/switch/{p.unique_id}_{key}/config",
                             json.dumps(switch_cfg), retain=True)

        for key, name, unit, device_class in (
            ("pm25", "PM2.5", "µg/m³", "pm25"),
            ("temperature", "Temperature", "°C", "temperature"),
            ("humidity", "Humidity", "%", "humidity"),
            ("formaldehyde", "Formaldehyde", "mg/m³", None),
            ("battery", "Battery", "%", "battery"),
        ):
            sensor_cfg = {
                "name": f"{p.name} {name}",
                "unique_id": f"{p.unique_id}_{key}",
                "state_topic": f"{base}/{key}/state",
                "unit_of_measurement": unit,
                "availability_topic": f"{base}/available",
                "device": device,
            }
            if device_class:
                sensor_cfg["device_class"] = device_class
            self.ha.publish(f"{HA_DISCOVERY_PREFIX}/sensor/{p.unique_id}_{key}/config",
                             json.dumps(sensor_cfg), retain=True)

        self.ha.publish(f"{base}/available", "online", retain=True)

    def _publish_ha_state(self, p: Purifier):
        base = f"airdog/{p.unique_id}"
        s = p.state
        self.ha.publish(f"{base}/available", "online" if s["online"] else "offline", retain=True)
        if s["power"] is not None:
            self.ha.publish(f"{base}/power/state", s["power"], retain=True)
        for key in ("pm25", "temperature", "humidity", "formaldehyde", "battery",
                    "ai_sleep", "ai_light", "child_lock"):
            if s[key] is not None:
                self.ha.publish(f"{base}/{key}/state", s[key], retain=True)
        # Always publish this, so HA's UI actually shows "Manual" instead
        # of a stale "Auto"/"Sleep" highlight when switching to a manual
        # speed - otherwise HA thinks that old preset is still active and
        # ignores a later click on the same (still-highlighted) chip.
        self.ha.publish(f"{base}/preset/state",
                         s["preset_mode"] or PRESET_MANUAL, retain=True)
        # percentage/state must always get something concrete: HA's MQTT
        # fan needs a value in range even while on a preset, so fall back
        # to 0 rather than leaving the slider stuck on a stale number.
        self.ha.publish(f"{base}/percentage/state",
                         s["percentage"] if s["percentage"] is not None else 0,
                         retain=True)

    def _ha_on_message(self, client, userdata, msg):
        # topic: airdog/<unique_id>/set/<what>
        parts = msg.topic.split("/")
        if len(parts) != 4 or parts[2] != "set":
            return
        unique_id, _, what = parts[1], parts[2], parts[3]
        p = next((pp for pp in self.purifiers.values() if pp.unique_id == unique_id), None)
        if not p:
            return
        value = msg.payload.decode("utf-8")
        log.info("HA command: %s -> %s = %s", p.name, what, value)

        if what == "power":
            body = {
                "deviceNo": p.device_no, "language": "en", "openId": p.factory_id,
                "order": "sendPower", "paramCode": "01" if value == "ON" else "00",
                "productId": p.product_id,
            }
            self._publish_cloud_command(p, TOPIC_SWITCH, body)
        elif what == "preset":
            if value == PRESET_MANUAL:
                # "Manual" is just a status label shown while on a manual
                # speed - it isn't itself a command the device understands
                # (there's no single speed implied), so there's nothing to
                # send. Re-publish current state so the UI doesn't get
                # stuck showing it as a pending selection.
                self._publish_ha_state(p)
                return
            code = GEAR_AUTO if value == PRESET_AUTO else GEAR_SLEEP
            body = {
                "deviceNo": p.device_no, "language": "en", "openId": p.factory_id,
                "order": "sendSpeed", "paramCode": code, "productId": p.product_id,
            }
            self._publish_cloud_command(p, TOPIC_CHANGE_GEAR, body)
            p.state["preset_mode"] = value
            p.state["percentage"] = None
            self._publish_ha_state(p)
        elif what in ("ai_sleep", "ai_light", "child_lock"):
            turn_on = (value == "ON")
            param_code = p.build_smart_paramcode(what, turn_on)
            # NOTE: the app hardcodes order="sendChildrenLock" for ALL THREE
            # of these toggles (sleep/light/lock) - it's apparently a
            # copy-paste leftover in the original app. The device tells
            # what actually changed purely from the paramCode bits, not
            # from "order". Sending "sendSmartSleep"/"sendLighting" here
            # (matching the button's real meaning) gets silently ignored
            # by the device - only the literal string below is accepted.
            body = {
                "deviceNo": p.device_no, "language": "en", "openId": p.factory_id,
                "order": "sendChildrenLock", "paramCode": param_code,
                "productId": p.product_id,
            }
            self._publish_cloud_command(p, TOPIC_SWITCH, body)
            # Update our local bit state + HA right away; the device's own
            # next sendPm report will reconfirm/correct it shortly after.
            if what == "ai_sleep":
                p.ai_sleep_state = 1 if turn_on else 0
            elif what == "ai_light":
                p.ai_light_state = 1 if turn_on else 0
            else:
                p.lock_state = 1 if turn_on else 0
            p.state[what] = "ON" if turn_on else "OFF"
            self._publish_ha_state(p)
        elif what == "percentage":
            # With speed_range_min/max set, HA's MQTT fan sends the raw
            # step number here (1..max_speed), not a 0-100 percentage.
            try:
                level = int(round(float(value)))
            except ValueError:
                return
            level = max(1, min(p.max_speed, level))
            body = {
                "deviceNo": p.device_no, "language": "en", "openId": p.factory_id,
                "order": "sendSpeed", "paramCode": f"{level:02X}", "productId": p.product_id,
            }
            self._publish_cloud_command(p, TOPIC_CHANGE_GEAR, body)
            p.state["preset_mode"] = PRESET_MANUAL
            p.state["percentage"] = level
            self._publish_ha_state(p)
        elif what == "speed":
            # value: 1..N -> sent as two-digit hex, e.g. "01"
            try:
                level = int(value)
                code = f"{level:02X}"
            except ValueError:
                return
            body = {
                "deviceNo": p.device_no, "language": "en", "openId": p.factory_id,
                "order": "sendSpeed", "paramCode": code, "productId": p.product_id,
            }
            self._publish_cloud_command(p, TOPIC_CHANGE_GEAR, body)


if __name__ == "__main__":
    Bridge().start()
