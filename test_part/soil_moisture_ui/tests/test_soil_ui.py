"""Unit and UI smoke tests for the A.Plant Soil Moisture & Calibration UI."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from app.calibration_manager import (  # noqa: E402
    CalibrationProfileStore,
    StabilityAnalyzer,
    evaluate_calibration_quality,
)
from app.constants import DEFAULT_DRY_ADC, DEFAULT_THRESHOLD_PCT, DEFAULT_WET_ADC  # noqa: E402
from app.models import CalibrationProfile, compute_soil_pct, evaluate_sensor_health  # noqa: E402
from app.serial_client import SimulatorEngine, parse_serial_line  # noqa: E402


class TestSoilModels(unittest.TestCase):
    def test_compute_soil_pct_matches_firmware(self) -> None:
        self.assertAlmostEqual(compute_soil_pct(3200, 3200, 1100), 0.0, places=4)
        self.assertAlmostEqual(compute_soil_pct(1100, 3200, 1100), 100.0, places=4)
        self.assertAlmostEqual(compute_soil_pct(2150, 3200, 1100), 50.0, places=4)
        # Clamping outside calibration range
        self.assertEqual(compute_soil_pct(3800, 3200, 1100), 0.0)
        self.assertEqual(compute_soil_pct(700, 3200, 1100), 100.0)
        # Firmware min span guard: span = max(100, dry - wet)
        self.assertAlmostEqual(compute_soil_pct(1050, 1100, 1080), 50.0, places=4)

    def test_evaluate_sensor_health(self) -> None:
        self.assertEqual(evaluate_sensor_health(80, 3200, 1100)[0], "SHORT")
        self.assertEqual(evaluate_sensor_health(4080, 3200, 1100)[0], "OPEN")
        self.assertEqual(evaluate_sensor_health(2000, 1500, 1600)[0], "BAD_CAL")
        self.assertEqual(evaluate_sensor_health(2000, 1600, 1450)[0], "BAD_CAL")
        self.assertEqual(evaluate_sensor_health(3500, 3200, 1100)[0], "OVER_DRY")
        self.assertEqual(evaluate_sensor_health(900, 3200, 1100)[0], "OVER_WET")
        self.assertEqual(evaluate_sensor_health(2050, 3200, 1100)[0], "OK")


class TestCalibrationManager(unittest.TestCase):
    def test_stability_analyzer_states(self) -> None:
        analyzer = StabilityAnalyzer(window=20)
        for v in (2000, 2001, 2002):
            st = analyzer.push(v, 1612)
        self.assertEqual(st.status, "WAIT")
        self.assertFalse(st.ready)

        analyzer.reset()
        for v in [2000, 2002, 1998, 2001, 1999, 2000, 2003, 1997]:
            st = analyzer.push(v, 1612)
        self.assertEqual(st.status, "STABLE")
        self.assertTrue(st.ready)

        analyzer.reset()
        for v in [2000, 2040, 2000, 2040, 2000, 2040, 2000, 2040]:
            st = analyzer.push(v, 1612)
        self.assertEqual(st.status, "NOISY")
        self.assertTrue(st.ready)

        analyzer.reset()
        for v in [1800, 2200, 1800, 2200, 1800, 2200, 1800, 2200]:
            st = analyzer.push(v, 1612)
        self.assertEqual(st.status, "UNSTABLE")
        self.assertFalse(st.ready)

    def test_evaluate_calibration_quality(self) -> None:
        self.assertEqual(evaluate_calibration_quality(3200, 1100)["grade"], "EXCELLENT")
        self.assertEqual(evaluate_calibration_quality(2600, 1900)["grade"], "OK")
        self.assertEqual(evaluate_calibration_quality(2300, 2000)["grade"], "POOR")
        self.assertEqual(evaluate_calibration_quality(1500, 1550)["grade"], "INVALID")

    def test_profile_store_crud_and_export_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = Path(tmp) / "profiles.json"
            store = CalibrationProfileStore(store_path)
            self.assertEqual(len(store.list_profiles()), 4)

            custom = CalibrationProfile(
                name="Đất Test",
                soil_type="Than bùn",
                dry_adc=3050,
                wet_adc=1200,
                threshold_pct=38,
                notes="Test profile",
                updated_at="2026-11-27 18:30:00",
            )
            store.upsert(custom)
            self.assertIsNotNone(store.get("Đất Test"))

            export_file = Path(tmp) / "export.json"
            store.export_to(export_file)
            self.assertTrue(store.delete("Đất Test"))
            self.assertIsNone(store.get("Đất Test"))

            imported = store.import_from(export_file)
            self.assertGreaterEqual(imported, 1)
            self.assertIsNotNone(store.get("Đất Test"))


class TestSerialAndSimulator(unittest.TestCase):
    def test_parse_serial_line(self) -> None:
        tel = parse_serial_line('TEL:{"soil_pct":61.5,"soil_adc":1900}')
        self.assertEqual(tel["kind"], "tel")
        self.assertEqual(tel["data"]["soil_adc"], 1900)

        evt = parse_serial_line('EVT:{"event":"SOIL_DRY","detail":"low"}')
        self.assertEqual(evt["kind"], "evt")
        self.assertEqual(evt["data"]["event"], "SOIL_DRY")

        ack = parse_serial_line('ACK:{"cmd":"CAL_DRY","adc":3150}')
        self.assertEqual(ack["kind"], "ack")
        self.assertEqual(ack["data"]["adc"], 3150)

        raw_json = parse_serial_line('{"soil_adc":2100,"soil_pct":52.4}')
        self.assertEqual(raw_json["kind"], "tel")

        raw_txt = parse_serial_line("ESP32 boot ok")
        self.assertEqual(raw_txt["kind"], "raw")
        self.assertEqual(raw_txt["msg"], "ESP32 boot ok")

    def test_simulator_commands_and_soil_dry_hysteresis(self) -> None:
        sim = SimulatorEngine(seed=42)
        sim.set_noise_amp(0.0)

        ping_ack = sim.handle_command("PING")
        self.assertEqual(ping_ack[0]["data"]["cmd"], "PING")

        info_ack = sim.handle_command("INFO")
        self.assertEqual(info_ack[0]["data"]["fw"], "APLANT_UNIFIED_v2.0")

        tel_ack = sim.handle_command("TEL_MS:100")
        self.assertEqual(tel_ack[0]["data"]["ms"], 100)
        self.assertEqual(sim.tel_ms, 100)

        # Calibrate DRY at 3100
        sim.set_target_adc(3100)
        for _ in range(16):
            sim.tick()
        cal_dry = sim.handle_command("CAL_DRY")
        self.assertEqual(cal_dry[0]["data"]["cmd"], "CAL_DRY")
        self.assertEqual(sim.dry_adc, 3100)

        # Calibrate WET at 1200
        sim.set_target_adc(1200)
        for _ in range(16):
            sim.tick()
        cal_wet = sim.handle_command("CAL_WET")
        self.assertEqual(cal_wet[0]["data"]["cmd"], "CAL_WET")
        self.assertEqual(sim.wet_adc, 1200)

        # Threshold update
        sim.handle_command("THRESH:45")
        self.assertEqual(sim.threshold_pct, 45)

        # Trigger SOIL_DRY below 45%
        sim.set_target_adc(2700)  # ~21%
        events = []
        for _ in range(16):
            for pkt in sim.tick():
                if pkt["kind"] == "evt":
                    events.append(pkt["data"]["event"])
        self.assertIn("SOIL_DRY", events)

        # Hysteresis +5%: moving to 47% (still < 45 + 5 = 50) must NOT reset flag
        sim.set_target_adc(2207)  # (3100-2207)/1900*100 = 47%
        for _ in range(16):
            sim.tick()
        self.assertTrue(sim.soil_dry_sent)

        # Moving above 50% resets hysteresis flag
        sim.set_target_adc(2000)  # ~57.9%
        for _ in range(16):
            sim.tick()
        self.assertFalse(sim.soil_dry_sent)

        # NVS_RESET restores defaults
        sim.handle_command("NVS_RESET")
        self.assertEqual(sim.dry_adc, DEFAULT_DRY_ADC)
        self.assertEqual(sim.wet_adc, DEFAULT_WET_ADC)
        self.assertEqual(sim.threshold_pct, DEFAULT_THRESHOLD_PCT)


class TestUiSmoke(unittest.TestCase):
    def test_main_window_lifecycle_and_calibration(self) -> None:
        from app.main_window import SoilMoistureApp

        app = SoilMoistureApp(start_simulator=True)
        try:
            app.withdraw()
            app.update_idletasks()

            # Step simulator several times and verify canvases update cleanly
            app.simulator.set_noise_amp(0.0)
            app._apply_sim_preset(3150)
            for _ in range(18):
                app.run_simulator_step()
            app.update()

            # Send CAL_DRY, then move to wet and send CAL_WET
            app._capture_dry_now()
            self.assertEqual(app.latest_tel.soil_dry_adc, 3150)

            app._apply_sim_preset(1150)
            for _ in range(18):
                app.run_simulator_step()
            with mock.patch("tkinter.messagebox.askyesno", return_value=True):
                app._capture_wet_now()
            self.assertEqual(app.latest_tel.soil_wet_adc, 1150)

            # Update threshold
            app.var_threshold.set(42)
            app._apply_threshold_to_device()
            self.assertEqual(app.latest_tel.threshold_pct, 42)

            # Switch chart channels and notebook tabs
            for ch in ("adc", "mv", "pct"):
                app._set_chart_channel(ch)
            for idx in range(3):
                app.notebook.select(idx)
            app.var_compare_profile.set(True)
            app._on_compare_toggle()
            app.update()

            # Confirm all 4 canvases have rendered items
            self.assertGreater(len(app.gauge.find_all()), 0)
            self.assertGreater(len(app.stability_bar.find_all()), 0)
            self.assertGreater(len(app.curve_canvas.find_all()), 0)
            self.assertGreater(len(app.live_chart.find_all()), 0)
        finally:
            app._on_close()


if __name__ == "__main__":
    unittest.main()
