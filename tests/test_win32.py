import unittest

from runtime.minecraft_control import ControlError, Windows, motion_steps, perform


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeBackend:
    release = Windows.release

    def __init__(self, clock):
        self.clock = clock
        self.stop_at = None
        self.stop_reason = None
        self.fail_on = None
        self.events = []

    def guard(self, target):
        if self.stop_at is not None and self.clock.now >= self.stop_at:
            raise ControlError(self.stop_reason)

    def preflight(self, target, keys, buttons):
        self.guard(target)

    def record(self, *event):
        self.events.append(event)
        if event == self.fail_on:
            raise ControlError("Envoi incertain")

    def key(self, name, pressed):
        self.record("key", name, pressed)

    def button(self, name, pressed):
        self.record("button", name, pressed)

    def move(self, dx, dy):
        if dx or dy:
            self.record("move", dx, dy)


class PerformTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.backend = FakeBackend(self.clock)

    def test_motion_steps_preserve_signed_totals(self):
        deltas = list(motion_steps(-17, 8, 6))
        self.assertEqual(len(deltas), 6)
        self.assertEqual(tuple(map(sum, zip(*deltas, strict=True))), (-17, 8))

    def test_normal_action_releases_inputs_in_reverse_order(self):
        ownership = [0, 0, 0]
        result = perform(
            self.backend, {}, ["w", "a"], ["right"], 0.04, dx=-2, dy=3,
            clock=self.clock, ownership=ownership,
        )
        self.assertEqual(self.backend.events[:3], [
            ("key", "w", True), ("key", "a", True), ("button", "right", True),
        ])
        self.assertEqual(self.backend.events[-3:], [
            ("button", "right", False), ("key", "a", False), ("key", "w", False),
        ])
        self.assertEqual(result["elapsed_seconds"], 0.04)
        self.assertEqual(result["mouse_delta"], [-2, 3])
        self.assertEqual(ownership, [0, 0, 0])

    def test_stop_and_focus_loss_abort_and_release(self):
        for reason in ("Arrêt demandé", "Fenêtre hors premier plan"):
            with self.subTest(reason=reason):
                clock = FakeClock()
                backend = FakeBackend(clock)
                backend.stop_at = 0.02
                backend.stop_reason = reason
                with self.assertRaisesRegex(ControlError, reason):
                    perform(backend, {}, ["w"], ["right"], 0.10, dx=100, clock=clock)
                self.assertAlmostEqual(clock.now, 0.02)
                self.assertEqual(backend.events[-2:], [
                    ("button", "right", False), ("key", "w", False),
                ])
                motion = [event[1] for event in backend.events if event[0] == "move"]
                self.assertEqual(sum(motion), 20)

    def test_stop_before_action_sends_no_input(self):
        self.backend.stop_at = 0.0
        self.backend.stop_reason = "Arrêt demandé"
        with self.assertRaisesRegex(ControlError, "Arrêt demandé"):
            perform(self.backend, {}, ["w"], [], 0.10, clock=self.clock)
        self.assertEqual(self.backend.events, [])

    def test_failed_press_is_released_without_starting_motion(self):
        self.backend.fail_on = ("button", "right", True)
        ownership = [0, 0]
        with self.assertRaisesRegex(ControlError, "Envoi incertain"):
            perform(
                self.backend, {}, ["w"], ["right"], 0.1, dx=40,
                clock=self.clock, ownership=ownership,
            )
        self.assertEqual(self.backend.events, [
            ("key", "w", True), ("button", "right", True),
            ("button", "right", False), ("key", "w", False),
        ])
        self.assertEqual(ownership, [0, 0])

    def test_failed_release_keeps_ownership_and_releases_other_inputs(self):
        self.backend.fail_on = ("button", "right", False)
        ownership = [0, 0]
        with self.assertRaisesRegex(ControlError, "Could not release"):
            perform(
                self.backend, {}, ["w"], ["right"], 0.02,
                clock=self.clock, ownership=ownership,
            )
        self.assertEqual(self.backend.events[-2:], [
            ("button", "right", False), ("key", "w", False),
        ])
        self.assertEqual(ownership, [0, 1])


if __name__ == "__main__":
    unittest.main()
