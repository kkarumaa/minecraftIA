"""Banc de simulation du lot E8.2 : un menu (établi, grille 2 x 2, four ou coffre) dont les clics suivent les règles de
pose du jeu, derrière un ``HoverSource`` (images synthétiques lues par le vrai lecteur) et un ``FakeDesktop``.

Aucune entrée réelle. ``MenuGame`` modélise : clic gauche (saisie, pose, fusion, échange), clic droit (moitié, un
objet), Maj + clic gauche sur la case résultat (fabrique tout ce que la grille permet, produits rangés dans les cases du
joueur) et sur une case de la grille (retour dans l'inventaire du joueur). ``lost`` : rangs (à partir de 1) des appuis
de bouton qui n'ont aucun effet (clic perdu) ; ``on_press`` : rappel après chaque appui."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import screen_fixtures as fx
from minecraftia.menu_roles import ROLES
from minecraftia.recipes import Ingredient, Recipe
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_input import LEFT_BUTTON, RIGHT_BUTTON
from minecraftia.screen_observation import Interface

IRON, CHEST, HOPPER = "minecraft:iron_ingot", "minecraft:chest", "minecraft:hopper"
LOG, PLANKS, STICK = "minecraft:oak_log", "minecraft:oak_planks", "minecraft:stick"
EXTRA_ITEMS = (CHEST, HOPPER, LOG, PLANKS)
SHIFT = 0x2A


def ingredient(item):
    return Ingredient(items=(item,))


HOPPER_RECIPE = Recipe("minecraft:hopper", "shaped",
                       (ingredient(IRON), None, ingredient(IRON),
                        ingredient(IRON), ingredient(CHEST), ingredient(IRON),
                        None, ingredient(IRON), None), HOPPER, 1, 3, 3)
CHEST_RECIPE = Recipe("minecraft:chest", "shaped",
                      (*(ingredient(PLANKS),) * 3, ingredient(PLANKS), None, ingredient(PLANKS),
                       *(ingredient(PLANKS),) * 3), CHEST, 1, 3, 3)
PLANKS_RECIPE = Recipe("minecraft:oak_planks", "shapeless", (ingredient(LOG),), PLANKS, 4)
STICK_RECIPE = Recipe("minecraft:stick", "shaped", (ingredient(PLANKS), ingredient(PLANKS)), STICK, 4, 1, 2)
RECIPES = (HOPPER_RECIPE, CHEST_RECIPE, PLANKS_RECIPE, STICK_RECIPE)


def match(recipes, grid, width):
    """``(objet, quantité)`` produit par ``grid`` (liste de ``width`` x ``width`` objets ou ``None``) ou ``None``."""
    cells = [(i // width, i % width, item) for i, item in enumerate(grid) if item]
    if not cells:
        return None
    for recipe in recipes:
        if recipe.kind == "shapeless":
            wanted = sorted(next(iter(c.items)) for c in recipe.cells)
            if wanted == sorted(item for _, _, item in cells):
                return recipe.result, recipe.result_count
            continue
        top, left = min(r for r, _, _ in cells), min(c for _, c, _ in cells)
        bottom, right = max(r for r, _, _ in cells), max(c for _, c, _ in cells)
        if (bottom - top + 1, right - left + 1) != (recipe.height, recipe.width):
            continue
        shape = {(r - top, c - left): item for r, c, item in cells}
        wanted = {(r, c): next(iter(recipe.cells[r * recipe.width + c].items))
                  for r in range(recipe.height) for c in range(recipe.width)
                  if recipe.cells[r * recipe.width + c] is not None}
        if shape == wanted:
            return recipe.result, recipe.result_count
    return None


class MenuGame:
    """Jeu simulé derrière ``source`` (un ``HoverSource`` de même ``kind``)."""

    def __init__(self, source, kind, *, recipes=RECIPES, lost=(), stack_limit=64, on_press=None, room=True):
        self.source, self.kind, self.recipes, self.lost = source, kind, recipes, set(lost)
        self.stack_limit, self.on_press, self.room = stack_limit, on_press, room
        self.shift, self.presses, self.effects = False, 0, []
        roles = ROLES.get(kind)
        crafting = kind in (Interface.CRAFTING, Interface.INVENTORY)
        self.grid, self.result_slot = (roles["craft"], 0) if crafting else ((), None)
        self.width = 3 if kind is Interface.CRAFTING else 2
        size = len(source.centers)
        self.player = ((*roles["player_main"], *roles["player_hotbar"]) if roles is not None
                       else tuple(range(size - 36, size)))
        source.world, source.hide_in_world = False, True
        source.cursor = CursorState(True, source.park)
        self.update()

    # -- entrées --------------------------------------------------------------------------------------

    def __call__(self, event):
        source, kind = self.source, event[0]
        if kind == "point":
            source.cursor = CursorState(True, (event[1], event[2]))
        elif kind == "key" and event[1] == SHIFT:
            self.shift = event[2] is True
        elif kind == "button" and event[2] is True and event[1] in (LEFT_BUTTON, RIGHT_BUTTON):
            self.presses += 1
            if self.on_press is not None:
                self.on_press(self, self.presses, event)
            if self.presses in self.lost:
                return
            index = source.hovered()
            if index is not None:
                self.click(index, event[1] == RIGHT_BUTTON)
                self.update()

    # -- règles ---------------------------------------------------------------------------------------

    def cap(self, item):
        return self.stack_limit if not isinstance(self.stack_limit, dict) else self.stack_limit.get(item, 64)

    def click(self, index, right):
        slots, source = self.source.slots, self.source
        cell, carried = slots[index], source.carried
        if index == self.result_slot:
            if self.shift and not right and cell is not None:
                return self.quick_craft()
            if not right and carried is None and cell is not None:
                source.carried = cell
                self.consume()
            return
        if self.shift and not right:
            if cell is not None and index in self.grid:
                slots[index] = self.deposit(cell)
                self.effects.append(("shift", index, cell))
            return
        if not right:
            if carried is None:
                slots[index], source.carried = None, cell
            elif cell is None:
                slots[index], source.carried = carried, None
            elif cell[0] == carried[0]:
                moved = min(carried[1], max(0, self.cap(cell[0]) - cell[1]))
                slots[index] = (cell[0], cell[1] + moved)
                source.carried = (carried[0], carried[1] - moved) if carried[1] - moved else None
            else:
                slots[index], source.carried = carried, cell
            self.effects.append(("left", index))
            return
        if carried is None:
            if cell is not None:
                half = (cell[1] + 1) // 2
                slots[index] = (cell[0], cell[1] - half) if cell[1] - half else None
                source.carried = (cell[0], half)
        elif cell is None:
            slots[index] = (carried[0], 1)
            source.carried = (carried[0], carried[1] - 1) if carried[1] > 1 else None
        elif cell[0] == carried[0] and cell[1] < self.cap(cell[0]):
            slots[index] = (cell[0], cell[1] + 1)
            source.carried = (carried[0], carried[1] - 1) if carried[1] > 1 else None
        else:
            slots[index], source.carried = carried, cell
        self.effects.append(("right", index))

    def deposit(self, stack):
        """Range ``stack`` dans les cases du joueur (fusion puis première case vide) ; rend le reste (ou ``None``)."""
        slots, item, left = self.source.slots, stack[0], stack[1]
        for index in self.player:
            cell = slots[index]
            if left and cell is not None and cell[0] == item and cell[1] < self.cap(item):
                added = min(self.cap(item) - cell[1], left)
                slots[index], left = (item, cell[1] + added), left - added
        for index in self.player:
            if left and slots[index] is None:
                added = min(self.cap(item), left)
                slots[index], left = (item, added), left - added
        return (item, left) if left else None

    def consume(self):
        slots = self.source.slots
        for index in self.grid:
            cell = slots[index]
            if cell is not None:
                slots[index] = (cell[0], cell[1] - 1) if cell[1] > 1 else None
        self.effects.append(("craft",))
        self.update()

    def quick_craft(self):
        slots = self.source.slots
        while slots[self.result_slot] is not None:
            product = slots[self.result_slot]
            if not self.room and all(slots[i] is not None for i in self.player):
                break
            if self.deposit(product) is not None:
                break
            self.consume()

    def update(self):
        slots = self.source.slots
        if self.result_slot is not None:
            slots[self.result_slot] = match(self.recipes, [slots[i][0] if slots[i] else None for i in self.grid],
                                            self.width)


def build_bench(kind="crafting", *, inventory=None, items=(), silhouettes=None, decor=False, game_class=None,
                gauges=False, **game_options):
    """Banc complet : ``(control, source, game, desktop, log)``. ``inventory`` : ``{indice: (objet, quantité)}`` ;
    ``items`` : icônes supplémentaires connues du lecteur ; ``silhouettes`` : ``"drawn"`` (silhouettes des cases vides
    d'armure et de seconde main dessinées, lecteur d'icônes qui ne les connaît pas) ou ``"read"`` (dessinées et
    reconnues) ; ``decor`` : décor et liseré du fond du client vanilla dessinés. ``game_class`` : jeu simulé (par défaut
    ``MenuGame``) ; ``gauges`` : flèche et flamme du four dessinées comme le client 1.20.6 et lues par masque de forme
    (E8.3 : lecteur d'icônes à jauges, couleurs vanilla de la flèche)."""
    from runtime.screen_control import ScreenControl, ScreenInputs

    from minecraftia.screen_adapter import ScreenAdapter
    from test_screen_control import QWERTY, SPEC, TARGET

    clock, log, tripped = fx.FakeClock(100.0), [], []
    source = fx.HoverSource(clock, SPEC, log=log, kind=kind)
    total = len(source.centers)
    source.slots = [None] * total
    for index, stack in (inventory or {}).items():
        source.slots[index] = stack
    icons = fx.fictive_icon_reader(QWERTY, items=(*fx.FICTIVE_ITEMS, *EXTRA_ITEMS, *items))
    if silhouettes is not None:
        source.silhouettes = fx.fictive_silhouettes()
        if silhouettes == "read":
            icons = fx.with_silhouettes(icons)
    source.decor = decor
    config_options = {}
    if gauges:
        from gauge_fixtures import gauge_set
        from minecraftia.screen_identity import CompositeIconReader
        from minecraftia.screen_layout import SlotStyle
        from minecraftia.screen_menus import MenuStyle
        from minecraftia.screen_text import TextStyle
        icons = CompositeIconReader(icons.geometry, learned=icons, gauges=gauge_set())
        source.gauges = (0.0, 0.0)
        config_options["menu_style"] = MenuStyle(slot=SlotStyle(overdraw=(fx.SHADOW,)),
                                                 count=TextStyle(color=fx.TEXT, shadow=fx.SHADOW))
    adapter = ScreenAdapter(source, QWERTY, fx.reader_config(QWERTY, icons=icons, **config_options), clock=clock,
                            sleep=clock.advance, burst_gap=0.002, session_prefix="scr-batch")
    desktop = fx.FakeDesktop(clock, log=log)
    game = (game_class or MenuGame)(source, kind if isinstance(kind, Interface) else
                    {"crafting": Interface.CRAFTING, "inventory": Interface.INVENTORY,
                     "furnace": Interface.FURNACE, "chest27": Interface.CHEST}[kind], **game_options)
    desktop.on_input = game
    inputs = ScreenInputs(desktop, TARGET, source, clock=clock, sleep=clock.advance, wall=clock,
                          trip_stop=lambda: tripped.append(True))
    control = ScreenControl(adapter, inputs)
    return control, source, game, desktop, log
