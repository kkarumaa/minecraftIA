"""Environnement de l'exécuteur de buts sur le backend écran (E8.5 lot 1, simulation seulement).

``ScreenGoalEnv`` relie ``minecraftia.goals.run_goal`` à un ``Engine`` et à son ``ScreenControl`` : les pas partent par
``Engine.propose(..., internal=True)`` (même circuit de validation que le catalogue), les lectures de menu par la
lecture complète curseur garé de ``runtime.screen_batch.Batch`` (aucun clic), l'attente est une suite de pauses gardées
(F8, fichier d'arrêt, garde de la fenêtre) sans aucune entrée. Rien n'est renvoyé : le moteur garde l'effet incertain.
"""

from __future__ import annotations

import time

from runtime.minecraft_control import ControlError
from runtime.screen_batch import Batch
from runtime.screen_inventory import read_player

from minecraftia.block_place import support_use
from minecraftia.boat import boat_kind
from minecraftia.boat_chest import item_may_hold
from minecraftia.bucket import FILLED
from minecraftia.crafting_actions import player_slots
from minecraftia.effects import WATER_BREATHING
from minecraftia.engine import REUSE_AGE, WALK_ZONE_MARGIN, Stopped, UnidentifiedStack, inventory_view
from minecraftia.fishing import cast_cells
from minecraftia.goals import Inventory, Outcome, read_again
from minecraftia.lava_bridge import item_refusal as bridge_item_refusal
from minecraftia.pillar import item_refusal
from minecraftia.screen_input import InputRefused
from minecraftia.smelting import job_restore
from minecraftia.state import Uncertain
from minecraftia.water_map import WATER, fluid_kind

WAIT_SLICE = 0.25  # s entre deux gardes pendant une attente


def _cell(slot):
    """Case normalisée : ``None``, ``(objet, quantité)`` ou ``False`` (non lue ou non identifiée)."""
    if slot is None:
        return None
    if isinstance(slot, UnidentifiedStack) or slot is False:
        return False
    return tuple(slot)


class ScreenGoalEnv:
    """``GoalEnv`` du backend écran : ``engine`` (``Engine`` ou ``LearningEngine`` de la session) et son ``control``.

    ``performer`` (E8.5 lot 2) : ``(nom, args, observation) -> résultat du moteur`` ; sans lui, le pas est proposé
    directement au moteur ; avec lui, la session de la manageuse le fait passer par le journal durable (une requête
    ``<sous-mission>#<n>`` par pas, même circuit de validation). ``wall`` : heure Unix (reprise d'une cuisson)."""

    def __init__(self, engine, control, performer=None, wall=time.time):
        self.engine, self.control = engine, control
        self.config = engine.config
        self.performer, self.wall = performer, wall

    # -- données de session ----------------------------------------------------------------------------

    @property
    def book(self):
        return self.control._recipes()  # InputRefused si aucun livre n'est branché : la session le dit

    @property
    def version(self):
        return self.control._client_version()

    @property
    def stacks(self):
        """Tailles de pile apprises de la session (``StackKnowledge``), ou ``None`` si le backend n'en porte pas."""
        return getattr(self.control, "stacks", None)

    @property
    def opened(self):
        return self.engine.opened

    def day(self):
        estimate = getattr(self.control, "day_estimate", None)
        return None if estimate is None else estimate()

    def day_mode(self):
        """Mode du monde connu de l'horloge du jeu : ``solo`` (pause qui arrête le temps), ``serveur`` ou ``inconnu``
        (``DayClock.pause_stops_time``, issu de la configuration de session). Jamais deviné ; lecture seule."""
        mode = getattr(getattr(self.control, "day_clock", None), "mode", None)
        return mode if mode in ("solo", "serveur") else "inconnu"

    def sync_day(self):
        """Lit l'heure exacte du jeu en solo (``ScreenControl.sync_day_from_save`` : Échap, ``level.dat``, sortie de
        pause), un pas borné depuis la vue de jeu. Rend ``DaySync`` ; ``Stopped`` à l'arrêt d'urgence."""
        try:
            return self.control.sync_day_from_save()
        except ControlError as error:
            raise Stopped(str(error)) from error

    def now(self):
        return self.control.inputs.clock()

    def check_stop(self):
        """F8 ou fichier d'arrêt : ``Stopped`` (le but s'arrête, rien n'est repris). Aucune entrée."""
        try:
            self.control.inputs.desktop.check_stop()
        except ControlError as error:
            raise Stopped(str(error)) from error

    def smelt_job(self):
        """Cuisson mémorisée par la session (``SmeltJob``), ou ``None``."""
        return self.control.smelt_job

    def restore_job(self, snapshot):
        """Rétablit la cuisson d'un instantané (``smelting.job_snapshot``) après un redémarrage : la tâche en mémoire
        est
        gardée si c'est la même, refusée si c'en est une autre. Le four lui-même est relu ensuite (``smelt_status``)."""
        job = self.control.smelt_job
        if job is not None:
            if (job.item, job.product, job.count) != (snapshot.get("item"), snapshot.get("product"),
                                                     snapshot.get("count")):
                raise Uncertain("Une autre cuisson est déjà mémorisée dans cette session.")
            return
        self.control.smelt_job = job_restore(snapshot, self.now(), self.wall())

    # -- lectures ---------------------------------------------------------------------------------------

    def observe(self, age=None):
        """Lecture du but : la dernière lecture du moteur si elle est neuve (``Engine.recent`` : moins de
        ``REUSE_AGE`` s, aucune exécution, aucune entrée ni attente depuis), sinon une lecture neuve. Un but qui attend
        un changement passe par ``wait``, après quoi la lecture est toujours neuve."""
        recent = getattr(self.engine, "recent", None)
        state = (recent() if age is None else recent(age)) if callable(recent) else None
        return state if state is not None else self.engine.observe()

    def inventory(self):
        """Contenu du menu ouvert : coffre (observation du moteur), établi ou four (lecture complète garée)."""
        state = self.engine.observe()
        if state.menu_kind == "chest":
            chest = tuple(_cell(slot) for slot in inventory_view(state, "chest"))
            player = tuple(_cell(slot) for slot in inventory_view(state, "player"))
            self.learn(chest + player)
            return Inventory("chest", chest, player)
        if state.menu_kind not in ("crafting", "furnace"):
            raise Uncertain("Aucun coffre, établi ou four ouvert : inventaire illisible.")
        try:
            _, view = Batch(self.control, "inventory").read_parked()
        except InputRefused as error:
            raise Uncertain(f"Lecture du menu impossible : {error}") from error
        size = len(view.contents)
        mine = set(player_slots(view.kind, size))
        return Inventory(view.kind.value, tuple(_cell(view.contents[i]) for i in range(size) if i not in mine),
                         tuple(_cell(view.contents[i]) for i in sorted(mine)))

    def read_player(self, source):
        """Port ``PlayerInventoryReader`` (docs/monde-ramasser.md R2) : ``"full"`` ouvre le menu du joueur par
        ``key.inventory``, le lit et le referme, prouvés (``runtime.screen_inventory``) ; ``"hotbar"`` lève
        ``Uncertain`` (``hotbar_unavailable``). Rend une ``PlayerReading``."""
        self._forget_recent()  # le menu du joueur s'ouvre et se ferme : aucune lecture antérieure n'est réutilisée
        reading = read_player(self.control, source, getattr(self, "seen_inventory", None))
        if reading.source == "full":
            self.seen_inventory = reading  # même oubliée comme référence, elle dit quelles cases sont nouvelles
            self.control.last_inventory = reading  # référence d'une série de ramassages (R2 bis)
        return reading

    def known_inventory(self):
        """Dernière lecture complète valide de l'inventaire du joueur, ou ``None`` si une action qui change les
        quantités a eu lieu depuis (``ScreenControl.execute``). Sert de référence à ``collect_drops`` sans rouvrir le
        menu."""
        return getattr(self.control, "last_inventory", None)

    def forget_inventory(self):
        """Oublie la référence : un gain prouvé par la barre rapide la rend caduque."""
        self.control.last_inventory = None

    def learn_drop(self, at, gain, *, nothing=False):
        """Objet obtenu appris d'une preuve d'inventaire (QB3b) : relaie à ``ScreenControl.learn_drop``."""
        learn = getattr(self.control, "learn_drop", None)
        return learn(at, gain, nothing=nothing) if callable(learn) else None

    # -- récolte (docs/monde-recolter.md) ------------------------------------------------------------------

    @property
    def breaking(self):
        """Permissions de cassage de la session (``BreakPermissions``), ou ``None`` : aucun cassage permis."""
        return getattr(self.control, "breaking", None)

    @property
    def block_tags(self):
        """``(bloc, tag) -> bool | None`` des tags du client (permissions par tag), ou ``None``."""
        return getattr(self.control, "block_tags", None)

    @property
    def break_reach(self):
        """Portée du cassage (œil -> centre du bloc) du backend, ou ``None``."""
        limits = getattr(self.control, "break_limits", None)
        return getattr(limits, "reach", None)

    def target_identity(self):
        """``(bloc visé, identifiant)`` d'une lecture réduite, sans entrée, ou ``None`` (``ScreenControl``)."""
        return self.control.target_identity()

    def scan_offered(self):
        """``scan_area`` offert au but : capacité interne permise par le moteur."""
        return self.engine.permits("scan_area", internal=True)

    def leaf_distance(self, block):
        """``(distance, instant)`` lue sur la feuille ``block`` (propriété ``distance`` du jeu), ou ``None``."""
        return self.control.leaf_distances.get(tuple(block))

    def prepare_next(self, block, held=False):
        """Bloc que le prochain ``break_block`` visera dès son cassage prouvé (regard seul), ou ``None``. ``held`` : ce
        regard peut partir « Attaquer » encore tenu (``ScreenControl._held_turn``)."""
        self.control.turn_held = held and block is not None
        self.control.next_aim = None if block is None else tuple(block)

    def break_key(self, at):
        """Clé (version, bloc, objet tenu) du cassage confirmé en ``at`` (``ScreenControl.break_contexts``), ou
        ``None`` : sert à n'apprendre l'objet obtenu d'une série que si tous ses blocs partagent la même clé."""
        context = getattr(self.control, "break_contexts", {}).get(tuple(at))
        return None if context is None else context.get("key")

    def learn(self, cells):
        """Borne basse des tailles de pile d'après des cases lues (le coffre lu par le moteur ; les menus d'établi et de
        four sont appris par ``Batch.read_parked``)."""
        if self.stacks is not None:
            self.stacks.observe(self.version, cells)

    def query(self, name):
        try:
            return Outcome("info", data=self.engine.query(name))
        except Stopped:
            raise
        except Uncertain as error:
            return Outcome("refused", str(error), getattr(error, "code", ""))

    # -- pas ---------------------------------------------------------------------------------------------

    @property
    def terrain(self):
        """Carte du terrain de la session (``ScreenControl.terrain``) : itinéraire de l'approche (DP2)."""
        return getattr(self.control, "terrain", None)

    def walk_offered(self):
        """``walk_segment`` offert au but (N3 du déplacement) : capacité interne permise par le moteur."""
        return self.engine.permits("walk_segment", internal=True)

    def step_offered(self):
        """``step_segment`` (marche d'un bloc) offert au but : capacité interne permise par le moteur."""
        return self.engine.permits("step_segment", internal=True)

    # -- nage (docs/eau-et-bateaux.md, A4) ------------------------------------------------------------------

    reconciler = None  # posé par la session : réconciliation du dernier pas par sa requête durable

    @property
    def fluids(self):
        """Carte des fluides de la session (``ScreenControl.fluids``), ou ``None`` : backend sans lecture des
        fluides, dont les trajets restent ceux d'avant."""
        return getattr(self.control, "fluids", None)

    @property
    def entry_banks(self):
        return tuple(getattr(self.control, "entry_banks", ()))

    def swim_offered(self):
        """Les quatre capacités de la nage sont offertes : entrer sans pouvoir sortir ni flotter n'est jamais permis."""
        return all(self.engine.permits(name, internal=True)
                   for name in ("enter_water", "swim_segment", "leave_water", "stay_afloat"))

    def can_walk(self):
        """La session exécute-t-elle ``walk_segment`` ? Distinct de ``walk_offered``, faux dès que le joueur bouge, donc
        toujours dans l'eau : un trajet se choisit aussi à la nage, avant de savoir la marche offerte à l'arrivée."""
        return "walk_segment" in getattr(self.control, "internal", ())

    def look_afloat_offered(self):
        """Observation depuis la surface offerte : sans elle, aucune berge inconnue n'est cherchée à la nage."""
        return self.engine.permits("look_afloat", internal=True)

    def reconcile(self):
        """Réconcilie le dernier pas incertain par une simple relecture, sans aucune entrée ni renvoi."""
        result = self.engine.reconcile() if self.reconciler is None else self.reconciler()
        if result.get("status") != "uncertain" and getattr(self.engine, "pending", None) is not None:
            result = self.engine.reconcile()  # effet mis de côté pendant une fuite (B2) : relu à son tour
        return Outcome(result.get("status", "uncertain"), str(result.get("reason", "")), str(result.get("code", "")),
                       {key: result[key] for key in ("swim", "boat", "fire", "bucket")
                        if isinstance(result.get(key), dict)})

    # -- lave et eaux difficiles (docs/eau-et-bateaux.md, B3) -----------------------------------------------------

    def on_fire(self):
        """Contact avec la lave ou le feu, prouvé ou retenu, qui passe avant tout pas du but (``fire_first``). Une
        lecture, aucune entrée. Lecture impossible : faux, le pas suivant du but en rendra le motif."""
        alert = getattr(self.control, "fire_alert", None)
        if not callable(alert) or "escape_fire" not in getattr(self.control, "internal", ()):
            return False
        try:
            return isinstance(alert(self.observe(), "walk_segment"), str)
        except Stopped:
            raise
        except Uncertain:
            return False

    def passage_blocks(self):
        """``(objet, nombre, refus)`` de la plus grande pile de blocs qu'un passage sur la lave peut employer, ou le
        motif (texte) : permission ``placing`` absente, pose non offerte, aucun bloc. ``refus(case)`` : motif de la
        permission pour une case, ou ``None``. Les poses passent ensuite toutes par ``place_block``."""
        placing = getattr(self.control, "placing", None)
        if placing is None:
            return "placing_not_permitted"
        if not (self.engine.permits("place_block", internal=True) and self.can_walk()
                and "hold_item" in getattr(self.control, "internal", ())):
            return "placing_not_offered"
        sneak = getattr(self.control, "sneak_refusal", None)  # jugé ici : avant tout pas du passage
        code = sneak() if callable(sneak) else "sneak_mode_unknown"
        if code is not None:
            return code
        read = getattr(self.control.observer, "last_read", None)
        hotbar = getattr(read, "hotbar", None)
        stacks = [(slot.item.value, slot.count.value) for slot in getattr(hotbar, "slots", ())
                  if slot.item.ok and slot.item.value is not None and slot.count.ok]
        stacks += [tuple(cell) for cell in getattr(self.known_inventory(), "slots", ()) if cell]
        usable = [(count, item) for item, count in stacks if type(count) is int and count > 0
                  and bridge_item_refusal(item) is None and support_use(item, placing) == "plain"
                  and placing.permits_item(item, self.block_tags)]
        if not usable:
            return "no_blocks"
        count, item = max(usable)
        return item, count, placing.refusal

    def fall_seconds(self):
        """Durée admise dans une chute d'eau, ou ``None`` si ``follow_fall`` n'est pas offert."""
        if not self.engine.permits("follow_fall", internal=True):
            return None
        return self.control.water_settings.max_dive_seconds

    def rapids_offered(self, name):
        """Capacité d'eau difficile (B1) offerte par le moteur."""
        return self.engine.permits(name, internal=True)

    # -- bateau (docs/eau-et-bateaux.md, A6) ------------------------------------------------------------------

    @property
    def boat(self):
        """Bateau posé et prouvé par cette session (``SessionBoat``), ou ``None``. Un bateau d'un processus précédent
        n'y est jamais : il n'appartient plus à la session."""
        return getattr(self.control, "boat", None)

    def boat_offered(self):
        """Les cinq capacités du bateau et ``hold_item`` sont exécutées par la session : poser un bateau sans pouvoir
        en descendre ni le reprendre n'est jamais permis."""
        return (all(self.engine.permits(name, internal=True)
                    for name in ("place_boat", "board_boat", "sail_segment", "leave_boat", "recover_boat"))
                and "hold_item" in getattr(self.control, "internal", ()))

    def rider_offered(self):
        """Relire le passager du bateau est offert (C5) ; sinon sa présence reste inconnue et le bateau est laissé."""
        return self.engine.permits("check_rider", internal=True)

    def boat_carried(self):
        """Bateau lu dans la barre rapide, ou dans le dernier inventaire complet encore valable ; sinon ``None``."""
        read = getattr(self.control.observer, "last_read", None)
        hotbar = getattr(read, "hotbar", None)
        items = [slot.item.value for slot in getattr(hotbar, "slots", ()) if slot.item.ok]
        known = self.known_inventory()
        items += [cell[0] for cell in getattr(known, "slots", ()) if cell]
        # Sans coffre d'abord : un trajet laisse sur place un bateau dont le coffre n'est pas prouvé vide (C4).
        return min((item for item in items if boat_kind(item) is not None), key=item_may_hold, default=None)

    def _qualified(self, *names):
        """Actions du catalogue que la session exécute. Jugé hors de l'écran courant : ``close`` n'est offert que sous
        un menu, et rien ne s'ouvre qui ne puisse être refermé."""
        qualified = getattr(self.control, "qualified", None)
        return qualified is None or set(names) <= set(qualified)

    def boat_chest_offered(self):
        """Ouvrir le coffre du bateau est offert, et le refermer aussi (C6) ; sinon le bateau est laissé."""
        return self.engine.permits("open_boat_chest", internal=True) and self._qualified("close")

    def craft_offered(self):
        """Le but ``craft`` peut être mené pendant un trajet (C6) : établi déclaré, visé, ouvert, employé, refermé."""
        return (bool(self.config.crafting_tables) and "craft" in getattr(self.control, "internal", ())
                and self._qualified("target", "open", "close"))

    def boat_materials(self):
        """Piles **lues** du joueur : dernier inventaire complet encore valable, sinon barre rapide ; ``None`` si rien
        n'est lu. Case non lue : ``False``. Aucun menu n'est ouvert pour cela."""
        known = self.known_inventory()
        if known is not None:
            return tuple(None if cell is None else tuple(cell) if cell and type(cell[1]) is int else False
                         for cell in known.slots)
        hotbar = getattr(getattr(self.control.observer, "last_read", None), "hotbar", None)
        if hotbar is None:
            return None
        return tuple(False if not slot.item.ok else None if slot.item.value is None
                     else (slot.item.value, slot.count.value)
                     if slot.count.ok and type(slot.count.value) is int and slot.count.value > 0 else False
                     for slot in hotbar.slots)

    # -- pêche (docs/eau-et-bateaux.md, C3) ------------------------------------------------------------------

    def fish_offered(self):
        self.observe()  # l'offre se juge sur une lecture : sans elle, rien n'est offert
        return self.engine.permits("fish_once", internal=True)

    def fish_report(self):
        """Compte rendu du dernier lancer (``ScreenControl.last_fish``), ou ``None``."""
        return getattr(self.control, "last_fish", None)

    def fish_water_aimed(self):
        """Une lecture neuve montre-t-elle de l'eau sur la ligne de fluide visé ? Aucune entrée."""
        self._forget_recent()
        self.engine.observe()
        read = getattr(self.control.observer, "last_read", None)
        fluid = getattr(getattr(read, "f3", None), "target_fluid", None)
        return bool(fluid is not None and fluid.ok and fluid.value and fluid_kind(fluid.value[1]) == WATER)

    def fish_water_cells(self):
        """Cases d'eau vues à portée de lancer, dans la zone de la session (``fishing.cast_cells``)."""
        position = self.observe().reading.position
        if position is None:
            raise Uncertain("Position illisible : aucune case d'eau choisie.")
        zone = getattr(self.config, "zone", None)
        contains = None if zone is None else (lambda point: zone.contains(point, WALK_ZONE_MARGIN))
        return cast_cells(self.control.fluids, position, contains)

    def bucket_offered(self):
        """Les deux capacités du seau, ``hold_item`` et ``scan_area`` sont exécutées par la session (but ``bucket``)."""
        return (all(self.engine.permits(name, internal=True) for name in ("fill_bucket", "empty_bucket"))
                and {"hold_item", "scan_area"} <= set(getattr(self.control, "internal", ())))

    def water_bucket(self):
        """Un seau d'eau est-il lu dans la barre rapide, ou dans le dernier inventaire complet encore valable ? (C2)"""
        hotbar = getattr(getattr(self.control.observer, "last_read", None), "hotbar", None)
        items = [slot.item.value for slot in getattr(hotbar, "slots", ()) if slot.item.ok]
        items += [cell[0] for cell in getattr(self.known_inventory(), "slots", ()) if cell]
        return FILLED[WATER] in items

    # -- monument (docs/eau-et-bateaux.md, D5) ----------------------------------------------------------------

    @property
    def fighting(self):
        """Permission de combat de la session (``FightPermissions``), ou ``None`` : aucun coup permis."""
        return getattr(self.control, "fighting", None)

    def monument_offered(self):
        """Trajet au monument, effets, potion, nage, objet tenu et cassage : tout est exécuté par la session."""
        return (self.swim_offered() and all(self.engine.permits(name, internal=True)
                                            for name in ("raid_monument", "read_effects", "drink_potion"))
                and "hold_item" in getattr(self.control, "internal", ()) and self._qualified("break_block"))

    def bucket_held(self, observation):
        """Objet tenu lu avec ``observation`` (``ScreenControl.held_item``), ou ``None``."""
        return self.control.held_item(observation)

    # -- épaves et ruines (docs/eau-et-bateaux.md, D4) -----------------------------------------------

    def dive_seconds(self):
        """Durée admise sous l'eau à l'air ordinaire (``water.max_dive_seconds``)."""
        return self.control.water_settings.max_dive_seconds

    def breathing_left(self):
        """Secondes de respiration aquatique d'après la dernière lecture de l'inventaire, ou ``None``. Sert à décider
        d'une potion ; seul le trajet immergé, qui relit l'icône, prouve l'effet."""
        found = self.control.effects.durations.get(WATER_BREATHING)
        return None if found is None else max(0.0, found[0] - (self.now() - found[1]))

    def empty_slot(self):
        """Première case de la barre rapide **lue** vide, ou ``None``."""
        hotbar = getattr(getattr(self.control.observer, "last_read", None), "hotbar", None)
        return next((index for index, slot in enumerate(getattr(hotbar, "slots", ()))
                     if slot.item.ok and slot.item.value is None), None)

    def pillar_offered(self, item):
        """Pilier offert au but avec ``item`` (docs/monde-recolter.md) : permissions ``placing`` et ``breaking``."""
        return (all(self.engine.permits(name, internal=True) for name in ("pillar_up", "pillar_down"))
                and item_refusal(item, None, self.control.placing, self.block_tags) is None)

    def propose(self, name, args):
        """Un pas proposé au moteur sur une observation neuve ; jamais renvoyé. ``batch`` : détail du lot du backend."""
        internal = name in ("craft", "smelt", "collect")
        if internal:
            self.control.last_batch = None
        # Avant toute entrée ; vu en jeu : une trame illisible arrêtait la nage. La lecture doit rester réutilisable
        # jusqu'à l'envoi : expirée entre les deux, le moteur relisait un nageur qui glisse encore, et refusait le pas.
        observation = read_again(lambda: self.observe(REUSE_AGE / 2), self.wait)
        # Fuir la lave alors qu'un pas reste incertain : la mémoire durable n'admet qu'une requête non résolue. La fuite
        # part donc directement au moteur, qui met cet effet de côté (B2) ; ``reconcile`` le clôt ensuite.
        urgent = name == "escape_fire" and getattr(self.engine, "pending", None) is not None
        if self.performer is None or urgent:
            result = self.engine.propose(name, args, observation, internal=True)
        else:
            result = self.performer(name, args, observation)
        data = {}
        batch = self.control.last_batch if internal else None
        if batch is not None:
            data["batch"] = batch.to_dict()
        if isinstance(result.get("break"), dict):  # champ additif ``break`` de ``break_block`` (but ``harvest``)
            data["break"] = result["break"]
        if isinstance(result.get("swim"), dict):  # compte rendu de la nage, ``in_water`` compris
            data["swim"] = result["swim"]
        if isinstance(result.get("boat"), dict):  # compte rendu du bateau, ``in_boat`` compris
            data["boat"] = result["boat"]
        if isinstance(result.get("bucket"), dict):
            data["bucket"] = result["bucket"]
        if isinstance(result.get("fire"), dict):  # compte rendu de la réaction au feu
            data["fire"] = result["fire"]
        if isinstance(result.get("potion"), dict):  # effets lus dans l'inventaire et leur durée (D1)
            data["potion"] = result["potion"]
        return Outcome(result.get("status", "refused"), str(result.get("reason", "")), str(result.get("code", "")),
                       data)

    def _forget_recent(self):
        note = getattr(self.engine, "note_inputs", None)
        if callable(note):
            note()

    def wait(self, seconds):
        """Attente **sans entrée**, par tranches gardées : F8, fichier d'arrêt et garde de la fenêtre à chaque tour."""
        self._forget_recent()  # après une attente, le but veut voir l'état changé : lecture neuve
        desktop, clock = self.control.inputs.desktop, self.control.inputs.clock
        end = clock() + seconds
        while True:
            try:
                desktop.check_stop()
            except ControlError as error:  # F8 ou fichier d'arrêt : fin du but, rien n'est repris
                raise Stopped(str(error)) from error
            self.control.guard()
            left = end - clock()
            if left <= 0:
                return
            self.control._pause(min(WAIT_SLICE, left))


__all__ = ["ScreenGoalEnv"]
