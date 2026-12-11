import unittest

from solakon_local.devices import find_device, pick_consumer_energy, pick_inverter, pick_heatpump, pick_meter, pick_wallbox, sensors_of


def energy(unit, name):
    return {"unit_of_measurement": unit, "device_class": "energy", "state_class": "total_increasing", "friendly_name": name}


def power(name, unit="W"):
    return {"unit_of_measurement": unit, "device_class": "power", "state_class": "measurement", "friendly_name": name}


# A Hoymiles micro inverter (OpenDTU style), a grid meter (Shelly style), a KEBA wallbox and a Vitocal heat pump.
FIXTURE = {
    "dev-hoymiles": ("Solaranlage Hoymiles", {
        "sensor.solaranlage_hoymiles_power": ("420", power("Solaranlage Hoymiles Power")),
        "sensor.solaranlage_hoymiles_power_dc": ("441", power("Solaranlage Hoymiles Power DC")),
        "sensor.solaranlage_hoymiles_yieldday": ("1830", energy("Wh", "Solaranlage Hoymiles YieldDay")),
        "sensor.solaranlage_hoymiles_yieldtotal": ("812.5", energy("kWh", "Solaranlage Hoymiles YieldTotal")),
    }),
    "dev-meter": ("PowerMeter", {
        "sensor.powermeter_phase_a_power": ("-40", power("PowerMeter Phase A power")),
        "sensor.powermeter_power": ("-120", power("PowerMeter Power")),
        "sensor.powermeter_phase_a_energy": ("1500", energy("kWh", "PowerMeter Phase A energy")),
        "sensor.powermeter_total_energy": ("4321", energy("kWh", "PowerMeter Total energy")),
        "sensor.powermeter_total_energy_returned": ("987.6", energy("kWh", "PowerMeter Total energy returned")),
    }),
    # Power in kW, plus current and energy sensors that must not be picked.
    "dev-keba": ("KEBA P30", {
        "sensor.keba_p30_max_current": ("16", {"unit_of_measurement": "A", "friendly_name": "KEBA P30 Max current"}),
        "sensor.keba_p30_charging_power": ("3.7", power("KEBA P30 Charging power", "kW")),
        "sensor.keba_p30_total_energy": ("1234.5", energy("kWh", "KEBA P30 Total energy")),
    }),
    # Device name differs from the entity ID prefix; thermal output must not be picked.
    "dev-vitocal": ("Vitocal 250-A", {
        "sensor.e3_vitocal_16_heating_thermal_power": ("6.1", power("Vitocal Heating thermal power", "kW")),
        "sensor.e3_vitocal_16_power_consumption": ("1450", power("Vitocal Power consumption")),
        "sensor.e3_vitocal_16_power_consumption_today": ("8.2", energy("kWh", "Vitocal Power consumption today")),
    }),
}

DEVICES = [{"id": dev_id, "name": name, "name_by_user": None} for dev_id, (name, _) in FIXTURE.items()]
ENTRIES = [
    {"entity_id": eid, "device_id": dev_id, "disabled_by": None, "name": None, "original_name": None}
    for dev_id, (_, sensors) in FIXTURE.items() for eid in sensors
]
STATES = {eid: {"state": s, "attributes": a} for _, sensors in FIXTURE.values() for eid, (s, a) in sensors.items()}


def sensors(dev_id):
    return sensors_of(ENTRIES, STATES, dev_id)


class FindDeviceTest(unittest.TestCase):
    def test_exact_name_and_substring(self):
        self.assertEqual(find_device(DEVICES, "PowerMeter")["id"], "dev-meter")
        self.assertEqual(find_device(DEVICES, "solaranlage hoymiles")["id"], "dev-hoymiles")
        self.assertEqual(find_device(DEVICES, "keba")["id"], "dev-keba")

    def test_falls_back_to_entity_id(self):
        self.assertIsNone(find_device(DEVICES, "e3_vitocal_16"))
        self.assertEqual(find_device(DEVICES, "e3_vitocal_16", ENTRIES)["id"], "dev-vitocal")

    def test_user_name_wins_and_empty_name_finds_nothing(self):
        devices = DEVICES + [{"id": "dev-renamed", "name": "Shelly Pro 3EM", "name_by_user": "PowerMeter"}]
        devices[1] = {**devices[1], "name": "PowerMeter 2"}
        self.assertEqual(find_device(devices, "PowerMeter")["id"], "dev-renamed")
        self.assertIsNone(find_device(DEVICES, ""))
        self.assertIsNone(find_device(DEVICES, "Not there"))


class PickSensorsTest(unittest.TestCase):
    def test_sensors_of_skips_other_units(self):
        ids = [s["entityId"] for s in sensors("dev-keba")]
        self.assertNotIn("sensor.keba_p30_max_current", ids)

    def test_inverter(self):
        self.assertEqual(pick_inverter(sensors("dev-hoymiles")), {
            "pvPower": "sensor.solaranlage_hoymiles_power",
            "pvEnergy": "sensor.solaranlage_hoymiles_yieldtotal",
        })

    def test_meter(self):
        self.assertEqual(pick_meter(sensors("dev-meter")), {
            "gridPower": "sensor.powermeter_power",
            "gridImportEnergy": "sensor.powermeter_total_energy",
            "gridExportEnergy": "sensor.powermeter_total_energy_returned",
        })

    def test_wallbox(self):
        self.assertEqual(pick_wallbox(sensors("dev-keba")), {
            "wallboxPower": "sensor.keba_p30_charging_power",
            "wallboxEnergy": "sensor.keba_p30_total_energy",
        })

    def test_wallbox_energy_skips_session_and_target(self):
        # KEBA P30: session energy and energy target have no state class and are no counters.
        found = [{"entityId": f"sensor.keba_p30_{k}", "name": f"KEBA P30 {k.replace('_', ' ')}", "unit": "kWh",
                  "deviceClass": "energy", "stateClass": sc, "state": "1"}
                 for k, sc in (("session_energy", None), ("energy_target", None), ("total_energy", "total_increasing"))]
        self.assertEqual(pick_wallbox(found)["wallboxEnergy"], "sensor.keba_p30_total_energy")

    def test_heatpump(self):
        self.assertEqual(pick_heatpump(sensors("dev-vitocal")), {
            "heatpumpPower": "sensor.e3_vitocal_16_power_consumption",
            "heatpumpEnergy": "sensor.e3_vitocal_16_power_consumption_today",
        })

    def test_heatpump_energy_vicare(self):
        # Sensors of a ViCare E3 Vitocal 16: the whole unit's yearly electricity counter wins over the
        # heating / hot water parts, the daily counter, heat produced and the weekly sum (no state class).
        names = {
            "sensor.e3_vitocal_16_heizung_stromverbrauch_dieses_jahr": "Heizung Stromverbrauch dieses Jahr",
            "sensor.e3_vitocal_16_ww_stromverbrauch_dieses_jahr": "WW Stromverbrauch dieses Jahr",
            "sensor.e3_vitocal_16_stromverbrauch_heute": "Stromverbrauch heute",
            "sensor.e3_vitocal_16_stromverbrauch_dieses_jahr": "Stromverbrauch dieses Jahr",
            "sensor.e3_vitocal_16_energie": "Energie",
            "sensor.heizung_e3_vitocal_16_warmepumpeverbrauch": "Wärmepumpeverbrauch",
            "sensor.heizung_e3_vitocal_16_warmeerzeugung_fur_heizung_heute": "Wärmeerzeugung für Heizung heute",
            "sensor.e3_vitocal_16_stromverbrauch_letzte_7_tage": "Stromverbrauch letzte 7 Tage",
        }
        found = [{"entityId": eid, "name": f"E3 Vitocal 16 {n}", "unit": "kWh", "deviceClass": "energy",
                  "stateClass": None if "7_tage" in eid else "total_increasing", "state": "1"} for eid, n in names.items()]
        self.assertEqual(pick_heatpump(found)["heatpumpEnergy"], "sensor.e3_vitocal_16_stromverbrauch_dieses_jahr")

    def test_heatpump_unavailable_while_idle(self):
        # The state then has no unit, so the unit comes from the registry entry.
        eid = "sensor.e3_vitocal_16_power_consumption"
        entries = [{**e, "unit_of_measurement": "W"} if e["entity_id"] == eid else e for e in ENTRIES]
        states = {**STATES, eid: {"state": "unavailable", "attributes": {"friendly_name": "Vitocal Power consumption"}}}
        self.assertEqual(pick_heatpump(sensors_of(entries, states, "dev-vitocal"))["heatpumpPower"], eid)

    def test_consumer_energy(self):
        # Smart plug of a freezer: a broken counter named only "Gefrierschrank", the real energy counter and a
        # daily one; a dryer plug with "Energie gesamt".
        def e(eid, name, sc="total_increasing"):
            return {"entityId": eid, "name": name, "unit": "kWh", "deviceClass": "energy", "stateClass": sc, "state": "1"}
        self.assertEqual(pick_consumer_energy([e("sensor.gefrierschrank", "Gefrierschrank"),
                                               e("sensor.gefrierschrank_energy", "Gefrierschrank Energie"),
                                               e("sensor.gefrierschrank_energy_today", "Gefrierschrank Energie heute")]),
                         "sensor.gefrierschrank_energy")
        self.assertEqual(pick_consumer_energy([e("sensor.trockner_energie_gesamt", "Trockner Energie gesamt")]),
                         "sensor.trockner_energie_gesamt")
        self.assertEqual(pick_consumer_energy([e("sensor.x", "X Energie", sc=None)]), "")

    def test_nothing_to_pick(self):
        self.assertEqual(pick_meter([]), {"gridPower": "", "gridImportEnergy": "", "gridExportEnergy": ""})


if __name__ == "__main__":
    unittest.main()
