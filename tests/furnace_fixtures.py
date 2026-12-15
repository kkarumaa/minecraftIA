"""Four simulé du lot E8.3 : un ``MenuGame`` dont les cases d'entrée, de combustible et de sortie évoluent avec
l'horloge simulée, flèche et flamme dessinées comme le client 1.20.6 (``gauge_fixtures``) et lues par masque de forme.

``FurnaceGame`` modélise la cuisson vanilla par ticks (20 par seconde) : un combustible est consommé à l'allumage
(la case se vide si c'était le dernier), brûle ``FUEL_TICKS`` ticks, la cuisson dure ``cooking_ticks`` ticks par objet
(``speed`` < 1 la ralentit), l'entrée perd un objet et la sortie en gagne un à chaque fin de cuisson ; Maj + clic sur la
sortie la range dans l'inventaire du joueur (fusion, puis première case vide). Aucune entrée réelle."""

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import crafting_fixtures as cf
from minecraftia.crafting_plan import FUEL_TICKS
from minecraftia.recipes import RecipeBook
from minecraftia.screen_observation import Interface

RAW_IRON, IRON_INGOT, COAL, CHARCOAL = "minecraft:raw_iron", "minecraft:iron_ingot", "minecraft:coal", \
    "minecraft:charcoal"
COOKABLE = {RAW_IRON: IRON_INGOT, "minecraft:oak_log": CHARCOAL}
FURNACE_ITEMS = (RAW_IRON, CHARCOAL)
INPUT, FUEL, OUTPUT = 0, 1, 2
FLAME_STEPS = 13  # rangées du masque de la flamme (``gauge_fixtures.flame_rows``)
ARROW_STEPS = 22  # colonnes du masque de la flèche


def smelting_book(cooking_time=200):
    """``RecipeBook`` de cuisson (format 1.20.6) : fer brut et bûche de chêne."""
    book = RecipeBook()
    for item, product in COOKABLE.items():
        name = product.split(":")[1]
        document = {"type": "minecraft:smelting", "ingredient": {"item": item}, "result": {"id": product},
                    "cookingtime": cooking_time, "experience": 0.7}
        book.add_member(f"data/minecraft/recipes/{name}_from_smelting.json", json.dumps(document).encode())
    return book


class FurnaceGame(cf.MenuGame):
    """Four simulé : ``cooking_ticks`` par objet, ``speed`` (1 : comme annoncé), ``burn`` : table des combustibles."""

    def __init__(self, source, kind=Interface.FURNACE, *, cooking_ticks=200, speed=1.0, burn=None, **options):
        self.cooking_ticks, self.speed = cooking_ticks, speed
        self.burn = dict(FUEL_TICKS if burn is None else burn)
        self.burn_left = self.burn_total = 0
        self.cook = 0.0
        self.last = source.clock()
        self.remainder = 0.0
        super().__init__(source, kind, **options)
        source.on_grab = lambda _source, _n: self.sync()
        self.draw()

    # -- temps ----------------------------------------------------------------------------------------

    def sync(self):
        """Fait avancer le four jusqu'à l'instant simulé courant et met à jour la scène."""
        now = self.source.clock()
        self.remainder += (now - self.last) * 20
        self.last = now
        ticks = int(self.remainder)
        self.remainder -= ticks
        for _ in range(ticks):
            self.tick()
        self.draw()

    def accepts(self, slots):
        cell = slots[INPUT]
        if cell is None or cell[0] not in COOKABLE:
            return False
        out = slots[OUTPUT]
        return out is None or (out[0] == COOKABLE[cell[0]] and out[1] < self.cap(out[0]))

    def tick(self):
        slots = self.source.slots
        if self.burn_left == 0 and self.accepts(slots) and slots[FUEL] is not None \
                and slots[FUEL][0] in self.burn:
            item, count = slots[FUEL]
            self.burn_left = self.burn_total = self.burn[item]
            slots[FUEL] = (item, count - 1) if count > 1 else None
        if self.burn_left > 0:
            self.burn_left -= 1
            if self.accepts(slots):
                self.cook += self.speed
                if self.cook >= self.cooking_ticks:
                    self.cook = 0.0
                    item, count = slots[INPUT]
                    slots[INPUT] = (item, count - 1) if count > 1 else None
                    out = slots[OUTPUT]
                    slots[OUTPUT] = (COOKABLE[item], (out[1] if out else 0) + 1)
            else:
                self.cook = max(0.0, self.cook - 2)
        elif self.cook:
            self.cook = max(0.0, self.cook - 2)

    # -- rendu ----------------------------------------------------------------------------------------

    def gauges(self):
        arrow = round(self.cook / self.cooking_ticks * ARROW_STEPS) / ARROW_STEPS if self.cook else 0.0
        flame = (min(FLAME_STEPS, math.ceil(self.burn_left / self.burn_total * FLAME_STEPS)) / FLAME_STEPS
                 if self.burn_left else 0.0)
        return arrow, flame

    def draw(self):
        self.source.gauges = self.gauges()

    # -- règles ---------------------------------------------------------------------------------------

    def click(self, index, right):
        if index == OUTPUT and self.shift and not right:
            cell = self.source.slots[OUTPUT]
            if cell is not None:
                self.source.slots[OUTPUT] = self.deposit(cell)
                self.effects.append(("shift", index, cell))
            return None
        if index == OUTPUT and self.source.carried is not None:
            return None  # la sortie ne reçoit rien
        return super().click(index, right)

    def __call__(self, event):
        self.sync()
        super().__call__(event)
        self.sync()

    def external_take(self):
        """L'opérateur vide le four à la main (hors du circuit testé) : entrée, combustible et sortie."""
        for slot in (INPUT, FUEL, OUTPUT):
            self.source.slots[slot] = None
        self.burn_left = 0
        self.cook = 0.0
        self.draw()
