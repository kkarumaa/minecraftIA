"""Interactive operator-reviewed session. Each command produces at most one action."""

import json
import math
from dataclasses import asdict
from datetime import UTC, datetime

from .interactions import plan, verify
from .navigation import ORIGIN_ERROR, POSITION_ERROR, check_state
from .observation import Observer
from .state import Reading, Uncertain
from .transaction import transact


class CommandRefused(ValueError):
    """The operator can correct the proposal while keeping the observation."""


def read(snapshot):
    print(f"Capture native {snapshot.path}. Revenez au terminal pour saisir la lecture.")
    print("X Y Z LACET TANGAGE DIMENSION PHASE jeu|coffre|lit immobile vides|occupees [BLOC_X BLOC_Y BLOC_Z]")
    print("PHASE = jour ou nuit, éventuellement avec @TICK si fourni par un affichage du monde.")
    return Reading.parse(input("Lecture (ou ? si incertaine) > "))


def record(log, event, **fields):
    entry = {"time": datetime.now(UTC).isoformat(), "event": event, **fields}
    print(json.dumps(entry, ensure_ascii=False), file=log, flush=True)


def transfer_intent(action):
    if action.point is None:
        return None
    source = "coffre" if action.label == "take" else "inventaire joueur"
    print(f"Vérifiez que {action.point} désigne le centre de la pile dans {source}, curseur vide.")
    words = input("Objet (identifiant) et quantité à transférer > ").split()
    if len(words) != 2 or not words[1].isdigit() or int(words[1]) <= 0:
        raise Uncertain("Identifiant ou quantité de transfert manquants.")
    return words[0], int(words[1])


def transfer_result(intent):
    print("Sur les captures, vérifiez la diminution à la source et l’augmentation à destination.")
    words = input("Objet, diminution à la source, augmentation à destination > ").split()
    if (len(words) != 3 or words[0] != intent[0] or not words[1].isdigit() or not words[2].isdigit()
            or int(words[1]) != intent[1] or int(words[2]) != intent[1]):
        raise Uncertain("Le contenu des deux inventaires ne confirme pas le transfert demandé.")
    return " ".join(words)


def confirmed_before(observer, snapshot, reading, action):
    print(f"Action {action.label}. Revenez au jeu. F9 uniquement si la lecture correspond toujours à l’écran,")
    print("que la zone et le chemin sont sûrs, et que le joueur est à l’arrêt. Laissez ensuite le jeu au premier plan.")
    if action.label in {"open", "sleep"}:
        print("Confirmez aussi les deux mains vides et le type exact du bloc visé dans F3.")
    if action.point is not None:
        print("Confirmez aussi le même coffre, la bonne pile, la destination et le curseur vide.")
    print(f"Lecture à confirmer {reading}")
    observer.confirm_foreground()
    live = observer.snapshot()
    if live.box != snapshot.box:
        raise Uncertain("La géométrie de la fenêtre a changé depuis la lecture.")
    if action.point is not None and snapshot.patch(action.point) != live.patch(action.point):
        raise Uncertain("L’image de la case a changé depuis la lecture.")
    return live


def assisted_step(desktop, target, config, observer, log, execute, shot, before, line):
    def authorize():
        try:
            action = plan(config, before, line, shot.size)
            intent = transfer_intent(action)
        except ValueError as exc:
            raise CommandRefused(str(exc)) from exc
        live = confirmed_before(observer, shot, before, action)
        record(log, "action_prepared", action=asdict(action), capture=str(live.path), intent=intent)
        guarded_target = dict(target, input_box=live.box, input_deadline=live.captured_at + 1.5)
        desktop.guard(guarded_target)
        return live, guarded_target, action, intent

    def send(prepared):
        _, guarded_target, action, _ = prepared
        return execute(desktop, guarded_target, action)

    def confirm(prepared, sent):
        live, _, action, intent = prepared
        observer.settle(0.8 if action.label == "sleep" else 0.4)
        after_shot = observer.snapshot()
        record(log, "input_sent", control=sent, capture=str(after_shot.path))
        after = read(after_shot)
        if after_shot.box != live.box:
            raise Uncertain("La fenêtre a bougé pendant l’action.")
        result = ""
        if intent:
            if after_shot.patch(action.point) == live.patch(action.point):
                raise Uncertain("L’image de la case source n’a pas changé.")
            result = transfer_result(intent)
        if action.label == "sleep" and after.screen == "jeu" and after.phase == "jour":
            result = input("Confirmez le sommeil et le réveil observés (reveil) > ").strip()
        verify(config, before, after, action, result)
        record(log, "verified", state=asdict(after), result=result, capture=str(after_shot.path))
        return after_shot, after

    return transact(authorize, send, confirm)


def session(desktop, target, config, captures, log, execute, request_stop, resume=False):
    observer = Observer(desktop, target, captures)
    try:
        desktop.check_stop()
        print("Affichez F3. Revenez dans le jeu, vérifiez l’immobilité, puis appuyez sur F9 pour observer.")
        observer.confirm_foreground()
        shot = observer.snapshot()
        before = read(shot)
        check_state(config, before)
        if before.screen != "jeu" or (not resume and math.dist(before.position, config.zone.origin) > ORIGIN_ERROR):
            raise Uncertain("Démarrage hors vue de jeu ou hors de la position de départ configurée.")
        record(log, "observation", capture=str(shot.path), state=asdict(before), resume=resume)
        while before.screen != "lit":
            line = input(
                "observe | walk MS | look DX DY | open | take X Y | deposit X Y | close | sleep | quit > "
            ).strip()
            if line == "quit":
                return
            if line == "observe":
                print("Revenez devant la même vue et appuyez sur F9 pour reprendre une capture.")
                observer.confirm_foreground()
                shot = observer.snapshot()
                updated = read(shot)
                check_state(config, updated)
                if updated.screen != before.screen or math.dist(updated.position, before.position) > POSITION_ERROR:
                    raise Uncertain("La vue ou la position a changé sans action vérifiée.")
                before = updated
                record(log, "observation", capture=str(shot.path), state=asdict(before))
                continue
            outcome = assisted_step(desktop, target, config, observer, log, execute, shot, before, line)
            if outcome.error is not None:
                record(log, "action_result", status=outcome.status)
                if isinstance(outcome.error, CommandRefused):
                    print(f"Commande refusée sans entrée. {outcome.error}")
                    continue
                raise outcome.error
            shot, before = outcome.value
            print("Action vérifiée.")
        print("Sommeil confirmé. Session terminée.")
    except (Exception, KeyboardInterrupt) as exc:
        request_stop()
        record(log, "stopped", reason=str(exc) or "Interruption")
        raise
