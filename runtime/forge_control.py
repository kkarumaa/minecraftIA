"""Operator-confirmed Win32 actions bound to an integrated Forge connection."""

import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from runtime.forge_observation import ForgeObserver
from runtime.minecraft_control import STOP_FILE, Windows, run_action

from minecraftia.engine import MAX_AGE, Engine, same_evidence
from minecraftia.observation import Observer
from minecraftia.state import Uncertain

TRIAL_ACTIONS = ("walk", "look", "open", "close", "sleep", "transfer_exact")


def transfer_slot(action, before):
    """Restrict the Win32 backend to a single whole-stack quick move."""
    centers = before.metadata.get("menu_slot_centers")
    if not centers or before.metadata.get("server_inventory_tick") is None:
        raise Uncertain("Une lecture serveur des deux inventaires et la géométrie des cases sont nécessaires.")
    taking = action.direction == "take"
    source, destination = ((before.chest_slots, before.player_slots) if taking
                           else (before.player_slots, before.chest_slots))
    if None not in destination:
        raise Uncertain("Une case de destination vide est nécessaire pour garantir la place.")
    try:
        slot = source.index((action.item, action.quantity))
    except ValueError as exc:
        raise Uncertain("Ce backend exige une pile source entière de la quantité demandée.") from exc
    if not taking:
        # Vanilla ChestMenu appends main slots 9..35, followed by hotbar 0..8.
        slot = len(before.chest_slots) + (slot - 9) % 36
    return centers[slot]


class ForgeControl:
    qualification = "operator_trial"

    def __init__(self, reader, desktop, target, proofs=None):
        self.reader, self.desktop, self.target = reader, desktop, target
        self.proofs = proofs
        if proofs is None:
            self.capabilities = TRIAL_ACTIONS
        else:
            self.capabilities = tuple(name for name in TRIAL_ACTIONS if any(p["name"] == name for p in proofs))
            self.qualification = "operator_confirmed_same_session"
            self.confirm_proposal = self.approve

    def capability_limits(self, name):
        limits = {"confirmation": "F9", "backend": "forge_win32"}
        if self.proofs is not None:
            limits["qualified"] = [{"args": p["args"], "target": p["action"]["target"]}
                                   for p in self.proofs if p["name"] == name]
        if name == "transfer_exact":
            limits["stack"] = "Pile source entière, destination avec une case vide, coffre standard."
        return limits

    def observe(self):
        frame = self.reader.observe()
        meta = frame.metadata
        if (not meta["integrated"] or meta["hwnd"] != self.target["hwnd"] or meta["pid"] != self.target["pid"]):
            raise Uncertain("PID, HWND et serveur intégré doivent désigner le client sélectionné.")
        return frame

    def guard(self):
        self.desktop.guard(self.target)
        frame = self.observe()
        left, top, right, bottom = self.desktop.client_box(self.target)
        if not frame.metadata["focused"] or frame.size != (right - left, bottom - top):
            raise Uncertain("Vérifier le focus et la géométrie native du client sélectionné.")

    def validate(self, action, before):
        if action.label == "transfer_exact":
            transfer_slot(action, before)
        if self.proofs is not None and not any(
                proof["action"] == as_json(asdict(action)) for proof in self.proofs):
            raise Uncertain("Ces paramètres et cette cible ne figurent pas dans les essais confirmés.")

    def approve(self, name, args):
        print(f"Vérifiez dans le jeu la proposition {name} {args}, le chemin et la cible. "
              "Confirmez par F9, ou arrêtez par F8.", file=sys.stderr, flush=True)
        Observer(self.desktop, self.target, None).confirm_foreground()

    def execute(self, action, before):
        self.guard()
        if not same_evidence(before, self.observe()):
            raise Uncertain("L’état a changé juste avant l’entrée.")
        if action.label == "transfer_exact":
            action = replace(action, keys=("shift",), buttons=("left",), point=transfer_slot(action, before))
        target = dict(self.target, input_box=self.desktop.client_box(self.target),
                      input_deadline=before.captured_at + MAX_AGE)
        backend = self

        class Inputs:
            def __getattr__(self, name):
                return getattr(backend.desktop, name)

            def preflight(self, guarded, keys, buttons):
                backend.desktop.preflight(guarded, keys, buttons)
                if not same_evidence(before, backend.observe()):
                    raise Uncertain("La proposition a changé pendant la préparation de l’entrée.")

            def button(self, name, pressed):
                if pressed and not same_evidence(before, backend.observe()):
                    raise Uncertain("Cible ou menu modifié avant le clic.")
                backend.desktop.button(name, pressed)

        run_action(Inputs(), target, action)
        # Poll for a frame captured after the final release, including a short
        # settling period. Never accept a cached tick from before the action.
        released = time.monotonic()
        while time.monotonic() - released < 1.5:
            self.desktop.guard(self.target)
            frame = self.observe()
            if frame.captured_at >= released + 0.20 and frame.reading.stationary:
                return
            time.sleep(0.02)
        raise Uncertain("Aucun tick immobile observé après le relâchement.")


def as_json(value):
    return json.loads(json.dumps(value, allow_nan=False))


def _journal(stream, row):
    stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


@contextmanager
def bound_control(config, telemetry, session_id, hwnd, receipt=None):
    if not session_id or type(hwnd) is not int or hwnd <= 0:
        raise Uncertain("Indiquer explicitement le HWND et la connexion de l’instance de qualification.")
    desktop = Windows()
    lock = desktop.lock()
    try:
        desktop.check_stop()
        target = desktop.choose(hwnd)
        reader = ForgeObserver(telemetry, session_id=session_id)
        proof = None
        if receipt is not None:
            with Path(receipt).open(encoding="utf-8") as source:
                rows = [json.loads(line) for line in source]
            if (not rows or rows[0] != trial_header(config, telemetry, session_id, target)
                    or rows[-1].get("event") != "closed"):
                raise Uncertain("Le bilan de qualification complet de cette configuration et connexion est requis.")
            proof = [row for row in rows if row.get("event") == "verified"]
            if not proof:
                raise Uncertain("Aucune action qualifiée dans ce bilan.")
        backend = ForgeControl(reader, desktop, target, proof)
        backend.observe()
        yield backend
    finally:
        desktop.unlock(lock)


def trial_header(config, telemetry, session_id, target):
    return as_json({"event": "start", "version": 1, "session_id": session_id, "hwnd": target["hwnd"],
                    "pid": target["pid"], "telemetry": str(Path(telemetry).resolve()), "config": asdict(config)})


def qualify_game(*, config, telemetry, session_id, hwnd, reports):
    """Qualify single actions. Emit a receipt only after an unambiguous end."""
    with bound_control(config, telemetry, session_id, hwnd) as backend:
        print("Vérifiez que le monde est un monde de test isolé, l’attaque désaffectée, le trajet "
              "inspecté et les touches conformes au guide Windows.")
        if input("Saisir QUALIFIER pour armer cette instance > ").strip() != "QUALIFIER":
            raise Uncertain("Qualification annulée avant l’envoi.")
        reports = Path(reports)
        reports.mkdir(parents=True, exist_ok=True)
        path = reports / f"forge-trial-{uuid4().hex}.jsonl"
        engine = Engine(config, backend)
        verified = []
        print('Saisir une proposition JSON, par exemple {"name":"look","args":{"dx":2,"dy":0}}, ou quit.')
        print(f"Journal de qualification {path}")
        with path.open("x", encoding="utf-8") as log:
            _journal(log, trial_header(config, telemetry, session_id, backend.target))
            while True:
                line = input("Action > ").strip()
                if line == "quit":
                    _journal(log, {"event": "closed"})
                    return {"receipt": str(path), "confirmed": verified}
                try:
                    proposal = json.loads(line)
                    if (not isinstance(proposal, dict) or set(proposal) != {"name", "args"}
                            or proposal["name"] not in TRIAL_ACTIONS or not isinstance(proposal["args"], dict)):
                        raise ValueError("Proposition JSON attendue avec name et args.")
                except ValueError as exc:
                    print(str(exc))
                    continue
                name, args = proposal["name"], proposal["args"]
                backend.approve(name, args)
                before = engine.observe()
                attempt = {}
                # Rappel exécuté pendant engine.propose, dans la même itération : la capture est voulue.
                def prepared(frame, action):
                    attempt.update(action=asdict(action), name=name, args=args, tick=frame.tick)  # noqa: B023
                    _journal(log, {"event": "prepared", **attempt, "before": frame.public()})  # noqa: B023
                result = engine.propose(name, args, before, before_execute=prepared)
                if result["status"] == "confirmed":
                    _journal(log, {"event": "verified", **attempt, "after": result["observation"]})
                    verified.append(proposal)
                    print("Effet confirmé.")
                else:
                    _journal(log, {"event": result["status"], "proposal": proposal, "result": result})
                    print(result)
                    if result["status"] == "uncertain":
                        STOP_FILE.touch()
                        return {"receipt": str(path), "status": "uncertain", "reason": result["reason"]}
