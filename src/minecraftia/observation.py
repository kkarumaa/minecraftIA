"""Native screenshots associated with one foreground window and observation."""

import time
from dataclasses import dataclass
from pathlib import Path

from .state import Uncertain


@dataclass(frozen=True)
class Snapshot:
    image: object
    box: tuple
    path: Path
    captured_at: float

    @property
    def size(self):
        return self.image.size

    def patch(self, point):
        return self.image.patch(*point)


class Observer:
    def __init__(self, desktop, target, folder):
        self.desktop = desktop
        self.target = target
        self.folder = folder
        self.index = 0

    def confirm_foreground(self, timeout=30):
        """Require a fresh F9 press/release on the selected game, with no auto-focus."""
        deadline = time.monotonic() + timeout
        ready = pressed = False
        while time.monotonic() < deadline:
            self.desktop.check_stop()
            down = self.desktop.down(0x78)
            try:
                self.desktop.guard_window(self.target)
            except RuntimeError:
                if pressed:
                    raise
                ready = False
            else:
                if not down:
                    if pressed:
                        return
                    ready = True
                elif ready:
                    pressed = True
            time.sleep(0.01)
        raise Uncertain("Aucune confirmation F9 devant la fenêtre sélectionnée.")

    def snapshot(self):
        box = self.desktop.client_box(self.target)
        captured_at = time.monotonic()
        image = self.desktop.frame(self.target)
        if (image.size != (box[2] - box[0], box[3] - box[1])
                or self.desktop.client_box(self.target) != box
                or image.uniform()):
            raise Uncertain("Capture vide ou fenêtre déplacée pendant la capture.")
        self.index += 1
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{self.index:03d}.png"
        image.save(path)
        return Snapshot(image, box, path, captured_at)

    def settle(self, seconds=0.4):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.desktop.guard(self.target)
            time.sleep(0.01)
