"""Provider-independent state and one-action contract."""

import math
import re
import time
from dataclasses import asdict, dataclass, replace

from .interactions import near, plan, verify
from .navigation import ORIGIN_ERROR, POSITION_ERROR, Action, bed_distance, check_state, verify_motion
from .state import Reading, Uncertain, vector
from .transaction import transact

VERSION = 1
MAX_AGE = 1.5
ITEM = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
BLOCK = {"type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3}


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


RULES = {
    "walk": ("Avancer brièvement dans la vue de jeu.", {"ms": integer(50, 120)}),
    "look": ("Ajuster brièvement la caméra.", {"dx": integer(-12, 12), "dy": integer(-12, 12)}),
    "navigate": ("Faire un pas vers un bloc connu sur le trajet dégagé du backend.", {"target": BLOCK}),
    "target": ("Viser un bloc connu et à portée.", {"target": BLOCK}),
    "open": ("Ouvrir de jour le coffre autorisé effectivement visé.", {}),
    "close": ("Quitter le coffre avec le curseur vide.", {}),
    "sleep": ("Utiliser de nuit le lit autorisé et effectivement visé.", {}),
    "transfer_exact": ("Transférer une quantité exacte et vérifier les deux inventaires.", {
        "direction": {"type": "string", "enum": ["take", "deposit"]},
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
        "quantity": integer(1, 2304),
    }),
}

ACTION_EVIDENCE = {
    "walk": ("Phase connue, vue de jeu, trajet dégagé et marge du pas. De nuit, direction du lit.",
             "Déplacement vers l’avant dans la marge, caméra stable, joueur arrêté."),
    "look": ("Vue de jeu, deltas non nuls dans les limites et hors butée.",
             "Position stable, variation des angles dans le sens demandé."),
    "navigate": ("Bloc autorisé, trajet dégagé et marge du pas. Un coffre exige le jour.",
                 "Un pas horizontal d’au plus un bloc dans la direction du bloc, dans la zone."),
    "target": ("Bloc autorisé à portée en vue de jeu. Un coffre exige le jour.",
               "Position stable, coordonnées et type du bloc visé confirmés."),
    "open": ("Jour, vue de jeu, mains vides et coffre autorisé effectivement visé à portée.",
             "Position et caméra stables, menu du même coffre."),
    "close": ("Menu de coffre, curseur vide.", "Position et caméra stables, retour en vue de jeu."),
    "sleep": ("Nuit, mains vides, lit autorisé visé à portée avec marge de réveil.",
              "Sommeil ou cycle sommeil/réveil observé dans la marge du lit."),
    "transfer_exact": ("Jour, coffre autorisé identifié à portée, curseur vide, stocks et place vérifiés.",
                       "Même menu, curseur vide, variations opposées exactes des deux inventaires."),
}


class Stopped(Uncertain):
    """The backend stop latch is set."""


def refused_before_input(error):
    """Vrai si ``error`` (levée par ``backend.execute``) prouve qu'**aucune entrée n'a été émise** : un refus de plan ou
    de garde (``InputRefused``) ou un plan interrompu avant sa première entrée (``InputAborted`` dont ``emitted`` est
    faux). L'action est alors refusée, sans incertitude ni état en attente. Une entrée émise, même partiellement
    (``emitted`` vrai), reste incertaine : l'effet possible est réconcilié par une observation distincte.

    Import tardif : ``screen_input`` importe ce module."""
    from .screen_input import InputRefused

    return isinstance(error, InputRefused) and getattr(error, "emitted", False) is False


@dataclass(frozen=True)
class Observation:
    session_id: str
    tick: int
    reading: Reading
    captured_at: float
    size: tuple = (360, 240)
    target_type: str | None = None
    open_chest: tuple | None = None
    chest_slots: tuple | None = None
    player_slots: tuple | None = None
    cursor_empty: bool = False
    known_stocks: dict | None = None
    metadata: dict | None = None

    def public(self):
        state = asdict(self)
        del state["captured_at"]
        if self.known_stocks is not None:
            state["known_stocks"] = [
                {"chest": block, "items": items} for block, items in self.known_stocks.items()
            ]
        return state


def counts(slots):
    if slots is None:
        raise Uncertain("Les emplacements de l’inventaire sont inconnus.")
    total = {}
    for slot in slots:
        if slot is not None:
            if (not isinstance(slot, (tuple, list)) or len(slot) != 2 or not isinstance(slot[0], str)
                    or not ITEM.fullmatch(slot[0]) or type(slot[1]) is not int or slot[1] <= 0):
                raise Uncertain("Un emplacement d’inventaire est illisible.")
            item, count = slot
            total[item] = total.get(item, 0) + count
    return total


def parameters(name, args):
    specs = RULES[name][1]
    if not isinstance(args, dict) or args.keys() != specs.keys():
        raise Uncertain("Paramètres obligatoires ou clés inattendues.")
    for key, spec in specs.items():
        value = args[key]
        if spec["type"] == "integer":
            valid = type(value) is int and spec["minimum"] <= value <= spec["maximum"]
        elif spec["type"] == "array":
            valid = all(type(part) is int for part in vector(value, 3))
        else:
            valid = isinstance(value, str) and (
                value in spec["enum"] if "enum" in spec else bool(ITEM.fullmatch(value))
            )
        if not valid:
            raise Uncertain(f"Paramètre invalide : {key}.")
    return args


def block_center(block):
    return tuple(value + 0.5 for value in block)


def plan_observed(config, state, name, args):
    reading = state.reading
    check_state(config, reading)
    if (state.metadata or {}).get("focused") is False:
        raise Uncertain("La fenêtre de jeu a perdu le focus.")
    if name in {"navigate", "target"}:
        target = tuple(args["target"])
        if (reading.screen != "jeu" or target not in (*config.chests, config.bed)
                or config.require_day and reading.phase != "jour" and target != config.bed):
            raise Uncertain("Ce bloc ne peut pas être approché ou visé dans ce contexte.")
        if name == "target" and not near(reading, target):
            raise Uncertain("Bloc hors de portée.")
        if name == "navigate" and (
            not config.zone.contains(reading.position, config.zone.travel + ORIGIN_ERROR + POSITION_ERROR)
            or target == config.bed and bed_distance(config, reading.position) <= 2
        ):
            raise Uncertain("Marge insuffisante pour un pas.")
        return Action(name, target=target)
    if name == "transfer_exact":
        partner = (state.metadata or {}).get("open_chest_partner")
        if (reading.screen != "coffre" or config.require_day and reading.phase != "jour" or not state.cursor_empty
                or state.open_chest not in config.chests or partner is not None and partner not in config.chests
                or not any(near(reading, block) for block in (state.open_chest, partner) if block is not None)):
            raise Uncertain("Le transfert exige un coffre autorisé à portée, de jour, et un curseur vide.")
        chest, player = counts(state.chest_slots), counts(state.player_slots)
        source = chest if args["direction"] == "take" else player
        if source.get(args["item"], 0) < args["quantity"]:
            raise Uncertain("Stock source insuffisant.")
        return Action(name, target=state.open_chest, **args)
    if name in {"open", "sleep"} and state.target_type != {"open": "chest", "sleep": "bed"}[name]:
        raise Uncertain("Le type du bloc visé doit être confirmé.")
    if name == "open":
        partner = (state.metadata or {}).get("target_chest_partner")
        if partner is not None and partner not in config.chests:
            raise Uncertain("Les deux moitiés du double coffre doivent être autorisées.")
    if name == "close" and not state.cursor_empty:
        raise Uncertain("La fermeture exige un curseur vide.")
    line = " ".join((name, *(str(args[key]) for key in RULES[name][1])))
    action = plan(config, reading, line, state.size)
    return replace(action, target=reading.target) if name in {"open", "sleep"} else action


def verify_observed(config, before, after, action):
    old, new = before.reading, after.reading
    old_meta, new_meta = before.metadata or {}, after.metadata or {}
    if (before.size != after.size or new_meta.get("focused") is False
            or any(old_meta.get(k) != new_meta.get(k) for k in ("window", "pid", "hwnd"))):
        raise Uncertain("La fenêtre de jeu a changé ou perdu le focus.")
    check_state(config, new)
    if action.label == "navigate":
        dx, dz = (end - start for start, end in zip(old.position[::2], new.position[::2], strict=True))
        distance = math.hypot(dx, dz)
        tx, tz = block_center(action.target)[::2]
        vx, vz = tx - old.position[0], tz - old.position[2]
        remaining = math.hypot(vx, vz)
        if (new.screen != "jeu" or abs(new.position[1] - old.position[1]) > POSITION_ERROR
                or not POSITION_ERROR < distance <= min(1, config.zone.travel, remaining)
                or dx * vx + dz * vz < 0.95 * distance * remaining):
            raise Uncertain("Le pas observé ne correspond pas au trajet prévu.")
    elif action.label == "target":
        expected = "bed" if action.target == config.bed else "chest"
        if (new.screen != "jeu" or new.target != action.target or after.target_type != expected
                or math.dist(old.position, new.position) > POSITION_ERROR):
            raise Uncertain("La cible attendue n’est pas confirmée.")
    elif action.label == "transfer_exact":
        verify_motion(config, old, new, action)
        if (new.screen != "coffre" or before.open_chest != after.open_chest or not after.cursor_empty
                or any(old_meta.get(k) != new_meta.get(k) for k in ("menu_id", "open_chest_partner"))):
            raise Uncertain("Le coffre a changé ou le curseur contient un objet.")
        if old_meta.get("server_inventory_tick") is not None:
            server_tick = new_meta.get("server_inventory_tick")
            if server_tick is None or server_tick <= old_meta["server_inventory_tick"]:
                raise Uncertain("Les deux inventaires attendent une nouvelle preuve du serveur intégré.")
        delta = action.quantity if action.direction == "deposit" else -action.quantity
        for earlier, later, change in (
            (before.chest_slots, after.chest_slots, delta),
            (before.player_slots, after.player_slots, -delta),
        ):
            expected = counts(earlier)
            expected[action.item] = expected.get(action.item, 0) + change
            if expected[action.item] == 0:
                del expected[action.item]
            if counts(later) != expected:
                raise Uncertain("Les deux inventaires ne confirment pas le transfert exact.")
    else:
        wake = "reveil" if new_meta.get("sleep_and_wake_confirmed") is True else ""
        verify(config, old, new, action, wake)
        if action.label == "open":
            expected = {action.target, old_meta.get("target_chest_partner")}
            observed = {after.open_chest, new_meta.get("open_chest_partner")}
            if expected != observed or after.open_chest is None:
                raise Uncertain("L’identité du coffre ouvert n’est pas confirmée.")


def same_evidence(first, second):
    fields = ("session_id", "size", "target_type", "open_chest",
              "chest_slots", "player_slots", "cursor_empty")
    old_meta, new_meta = first.metadata or {}, second.metadata or {}
    # World time advances while the player stands still. A new tick is usable
    # only while the phase and every other action-relevant reading still agree.
    reading = first.reading if first.tick == second.tick else replace(first.reading, day_tick=second.reading.day_tick)
    return (reading == second.reading and all(getattr(first, field) == getattr(second, field) for field in fields)
            and all(old_meta.get(key) == new_meta.get(key)
                    for key in ("window", "focused", "hwnd", "pid", "integrated", "menu_id", "menu_revision",
                                "target_chest_partner", "open_chest_partner", "menu_slot_centers")))


class Engine:
    """Owns the original session, observation ordering and uncertain action latch."""

    def __init__(self, config, backend):
        self.config = config
        self.backend = backend
        self.latest = None
        self.pending = None
        self.started = False
        self.mission_checkpoints = {}

    def permits(self, name):
        if name not in RULES or name not in self.backend.capabilities:
            return False
        if name == "sleep":
            return self.config.bed is not None
        if name in {"open", "transfer_exact"}:
            return bool(self.config.chests)
        if name in {"target", "navigate"}:
            return self.config.bed is not None or bool(self.config.chests)
        return True

    def capabilities(self):
        limits = getattr(self.backend, "capability_limits", None)
        return [
            {"name": name, "description": description,
             "preconditions": ACTION_EVIDENCE[name][0], "evidence": ACTION_EVIDENCE[name][1],
             "reconcile": "Relire un tick distinct et revérifier l’effet avant toute nouvelle entrée.",
             "qualification": getattr(self.backend, "qualification", "backend_declared"),
             **({"limits": limits(name)} if limits is not None else {}),
             "parameters": {"type": "object", "properties": specs,
                            "required": list(specs), "additionalProperties": False}}
            for name, (description, specs) in RULES.items() if self.permits(name)
        ]

    def observe(self):
        # Sans effet en attente, un backend peut préparer sa lecture par une entrée d'entretien bornée (ScreenControl :
        # stationnement du pointeur d'un coffre ouvert). Jamais pendant ou après une action non prouvée.
        idle = getattr(self.backend, "observe_idle", None) if self.pending is None else None
        state = (idle or self.backend.observe)()
        if (not isinstance(state, Observation) or not isinstance(state.session_id, str)
                or not state.session_id or type(state.tick) is not int or state.tick < 0
                or not 0 <= time.monotonic() - state.captured_at <= MAX_AGE):
            raise Uncertain("Observation absente, périmée ou invalide.")
        if self.latest is not None and (
            state.session_id != self.latest.session_id or state.tick < self.latest.tick
            or state.tick == self.latest.tick and not same_evidence(state, self.latest)
        ):
            raise Uncertain("La session ou la séquence des observations a changé.")
        self.latest = state
        if not self.started and self.capabilities():
            check_state(self.config, state.reading)
            if (state.reading.screen not in ("jeu", "coffre")
                    or math.dist(state.reading.position, self.config.zone.origin) > ORIGIN_ERROR):
                raise Uncertain("Le démarrage exige la vue de jeu à l’origine configurée.")
            if state.reading.screen == "jeu":  # coffre déjà ouvert : lecture rendue, démarrage après le retour en jeu
                self.started = True
        return state

    def state(self):
        return {"observation": self.observe().public(), "suspended": self.pending is not None}

    def confirm(self, before, action):
        after = self.observe()
        if after.tick <= before.tick or after.captured_at < before.captured_at:
            raise Uncertain("Aucune observation distincte après l’action.")
        verify_observed(self.config, before, after, action)
        return after.public()

    def propose(self, name, args, observation, *, before_execute=None):
        def authorize():
            if self.pending is not None:
                raise Uncertain("Réconcilier l’effet incertain avant toute autre action.")
            if not isinstance(name, str) or not self.permits(name):
                raise Uncertain("Capacité indisponible dans cette session.")
            self.backend.guard()
            if (not isinstance(observation, Observation)
                    or observation != self.latest
                    or not 0 <= time.monotonic() - observation.captured_at <= MAX_AGE):
                raise Uncertain("Une lecture récente de la session est nécessaire.")
            before = self.observe()
            if not same_evidence(observation, before):
                raise Uncertain("L’état a changé depuis la proposition.")
            action = plan_observed(self.config, before, name, parameters(name, args))
            validate = getattr(self.backend, "validate", None)
            if validate is not None:
                validate(action, before)
            approve = getattr(self.backend, "confirm_proposal", None)
            if approve is not None:
                approve(name, args)
                fresh = self.observe()
                if not same_evidence(before, fresh):
                    raise Uncertain("L’état a changé pendant la confirmation de la proposition.")
                before = fresh
            self.backend.guard()
            if before_execute is not None:
                before_execute(before, action)
                self.backend.guard()
                fresh = self.observe()
                if not same_evidence(before, fresh):
                    raise Uncertain("L’état a changé pendant l’enregistrement de la proposition.")
                before = fresh  # même preuve, lecture plus récente : c’est elle dont l’âge borne l’envoi
            if time.monotonic() - before.captured_at > MAX_AGE:
                raise Uncertain("La lecture a expiré avant l’envoi.")
            return before, action

        refusals = []

        def execute(prepared):
            before, action = prepared
            self.pending = prepared
            try:
                self.backend.execute(action, before)
            except Exception as error:
                if refused_before_input(error):  # rien n'a été émis : ni incertitude ni état en attente
                    self.pending = None
                    refusals.append(error)
                raise

        outcome = transact(authorize, execute, lambda prepared, _: self.confirm(*prepared))
        if outcome.status == "confirmed":
            self.pending = None
            return {"status": "confirmed", "observation": outcome.value}
        if isinstance(outcome.error, KeyboardInterrupt):
            raise outcome.error
        if outcome.status == "uncertain" and any(outcome.error is error for error in refusals):
            return {"status": "refused", "reason": str(outcome.error),
                    "code": "stopped" if isinstance(outcome.error, Stopped) else "precondition"}
        return {"status": outcome.status, "reason": str(outcome.error),
                "code": "stopped" if isinstance(outcome.error, Stopped) else
                "effect_unverified" if outcome.status == "uncertain" else "precondition"}

    def reconcile(self):
        if self.pending is None:
            return {"status": "refused", "reason": "Aucun effet en attente."}
        try:
            prepare = getattr(self.backend, "before_reconcile", None)
            if prepare is not None:  # lecture et stationnement du pointeur seulement : jamais de renvoi
                prepare()
            observation = self.confirm(*self.pending)
        except (ValueError, RuntimeError, OSError) as exc:
            return {"status": "uncertain", "reason": str(exc)}
        self.pending = None
        released = getattr(self.backend, "after_reconcile", None)
        if released is not None:  # la preuve des deux inventaires libère aussi l'attente propre au backend
            released()
        return {"status": "confirmed", "observation": observation}
