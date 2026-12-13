import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from runtime.forge_control import ForgeControl, as_json, transfer_slot

from minecraftia.engine import Engine, plan_observed, same_evidence, verify_observed
from minecraftia.simulation import make_simulation
from minecraftia.state import Config, Uncertain


class ProofTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load(ROOT / "config.example.json")
        self.backend = make_simulation(self.config)
        self.engine = Engine(self.config, self.backend)
        self.state = self.engine.observe()
        self.block = self.config.chests[0]
        self.other = (self.block[0] + 1, self.block[1], self.block[2])

    def test_refused_hook_and_state_change_leave_all_inputs_unexecuted(self):
        def unexpected(*_):
            self.backend.reading = replace(self.backend.reading, phase="nuit")
        for callback in (Mock(side_effect=OSError("disk")), unexpected):
            with self.subTest(callback=callback), patch.object(self.backend, "execute") as execute:
                before = self.engine.observe()
                result = self.engine.propose("target", {"target": self.block}, before, before_execute=callback)
                self.assertEqual(result["status"], "refused")
                execute.assert_not_called()
                self.assertIsNone(self.engine.pending)

    def test_the_send_age_is_measured_on_the_reading_taken_after_the_hook(self):
        clock = [1000.0]

        def slow_hook(*_):
            clock[0] += 1.6  # enregistrement plus long que l’âge maximal d’une lecture

        with patch("minecraftia.simulation.monotonic", lambda: clock[0]), \
                patch("minecraftia.engine.time.monotonic", lambda: clock[0]), \
                patch.object(self.backend, "execute") as execute:
            before = self.engine.observe()
            self.engine.propose("target", {"target": self.block}, before, before_execute=slow_hook)
            execute.assert_called_once()

    def test_later_clock_tick_requires_same_phase_and_same_menu(self):
        later = replace(self.state, tick=self.state.tick + 1, reading=replace(self.state.reading, day_tick=6001))
        self.assertTrue(same_evidence(self.state, later))
        self.assertFalse(same_evidence(self.state, replace(later, tick=self.state.tick)))
        self.assertFalse(same_evidence(self.state, replace(later, reading=replace(later.reading, phase="nuit"))))

    def test_both_halves_must_be_authorized_and_the_open_inventory_must_match(self):
        state = replace(self.state, reading=replace(self.state.reading, target=self.block), target_type="chest",
                        metadata={"target_chest_partner": self.other})
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "open", {})
        config = replace(self.config, chests=(self.block, self.other))
        action = plan_observed(config, state, "open", {})
        after = replace(state, reading=replace(state.reading, screen="coffre"), open_chest=self.other,
                        metadata={"open_chest_partner": self.block})
        verify_observed(config, state, after, action)
        with self.assertRaises(Uncertain):
            verify_observed(config, state, replace(after, metadata={}), action)

    def test_unknown_inventory_is_uncertain_never_a_type_error(self):
        state = replace(self.state, reading=replace(self.state.reading, screen="coffre"), open_chest=self.block,
                        chest_slots=None, player_slots=None, cursor_empty=True)
        args = {"direction": "take", "item": "minecraft:iron_ingot", "quantity": 1}
        with self.assertRaises(Uncertain):
            plan_observed(self.config, state, "transfer_exact", args)

    def test_whole_stack_slot_order_and_required_server_corroboration(self):
        item = "minecraft:iron_ingot"
        chest = (None,) * 27
        player = ((item, 5),) + (None,) * 35
        metadata = {"menu_id": 8, "server_inventory_tick": 40,
                    "menu_slot_centers": tuple((i + 3, 10) for i in range(63))}
        before = replace(self.state, reading=replace(self.state.reading, screen="coffre"), metadata=metadata,
                         open_chest=self.block, chest_slots=chest, player_slots=player)
        args = {"quantity": 5, "item": item, "direction": "deposit"}
        action = plan_observed(self.config, before, "transfer_exact", args)
        self.assertEqual(transfer_slot(action, before), metadata["menu_slot_centers"][54])
        for source in (replace(before, player_slots=((item, 6),) + player[1:]),
                       replace(before, chest_slots=((item, 63),) * 27),
                       replace(before, metadata={**metadata, "server_inventory_tick": None})):
            with self.assertRaises(Uncertain):
                transfer_slot(action, source)
        after = replace(before, chest_slots=((item, 5),) + chest[1:], player_slots=(None,) * 36)
        with self.assertRaises(Uncertain):
            verify_observed(self.config, before, after, action)
        verify_observed(self.config, before, replace(after, metadata={**metadata, "server_inventory_tick": 41}), action)

    def test_receipt_limits_actions_to_tested_parameters_and_process(self):
        frame = replace(self.state, metadata={"hwnd": 23, "pid": 800, "integrated": True, "focused": True})
        desktop, reader = Mock(), Mock()
        desktop.client_box.return_value = (0, 0, *frame.size)
        reader.observe.return_value = frame
        action = plan_observed(self.config, frame, "look", {"dx": 2, "dy": 0})
        proofs = [{"name": "look", "action": as_json(asdict(action)), "args": {"dx": 2, "dy": 0}}]
        backend = ForgeControl(reader, desktop, {"hwnd": 23, "pid": 800}, proofs)
        self.assertEqual(backend.capabilities, ("look",))
        backend.guard()
        backend.validate(action, frame)
        with self.assertRaises(Uncertain):
            backend.validate(replace(action, delta=(4, 0)), frame)
        reader.observe.return_value = replace(frame, metadata={**frame.metadata, "pid": 900})
        with self.assertRaises(Uncertain):
            backend.guard()


if __name__ == "__main__":
    unittest.main()
