"""Backend d'exécution par écran : squelette exécutable (lot E6.1, sections 2.2 à 2.4, 6.2 et N9/N10 de
docs/execution-ecran.md).

Couche de plateforme du backend ``ScreenControl`` : elle rejoue sous garde les ``InputPlan`` purs de
``minecraftia.screen_input`` et ne décide aucune action (les règles sont dans ``minecraftia.screen_actions``).

- ``ScreenInputs`` exécute un plan étape par étape : touches par scancode, boutons, déplacement relatif,
  déplacement absolu du curseur, attentes. Garde avant **chaque** étape (F8 et fichier d'arrêt, fenêtre, premier
  plan, rectangle client) ; ``Windows.focus`` avant la première entrée seulement, jamais pendant un plan (N10) ;
  trame de confirmation ``require_fresh`` juste avant la première entrée ; relâchement de tout ce qui est tenu après
  tout échec, partiel ou par exception (``held_after`` et ``release_steps``) ; une entrée dont l'envoi est incertain
  est comptée comme tenue.
- ``SessionMonitor`` (N9) : **un** processus de surveillance pour la session, qui relâche les entrées acquises si le
  processus principal disparaît, si F8 est pressé ou si un plan dépasse sa durée. ``run_action`` et le mode assisté de
  ``minecraft_control`` restent inchangés. Sa boucle (``monitor_loop``) est pure et testable sans processus.
- ``ScreenControl`` compose le ``ScreenObserver`` (``observe``, ``guard``, ``context``… délégués) et ajoute
  ``validate``, ``execute``, ``maintain`` et ``capabilities`` (masque d'observation ∩ actions qualifiées). Dans ce
  lot, ``execute`` et ``maintain`` n'exécutent que des plans fournis ; ``maintain_once`` (E6.2) y ajoute la boucle
  d'entretien interne (pause, F3, stationnement) et son journal en mémoire. E6.3 y ajoute ``click_slot`` (garde du
  clic de menu par ``ClickSequencer``, non exposé comme capacité) et ``look_by`` (regard en un mouvement vérifié par
  F3, calibration ``AimCalibration`` enregistrable dans un profil local ignoré). E6.4 y ajoute ``open``, ``close`` et
  ``look`` par le planificateur du profil (``make_planner``, actions de ``qualified``), ainsi que ``pickup_slot`` et
  ``place_slot`` : clic gardé, stationnement du pointeur, puis preuve par lectures distinctes (``verify_pickup``,
  ``verify_place``, ``reconcile``), sans jamais de renvoi. E6.5 y ajoute ``transfer_slot`` (Maj + clic gardé d'une pile
  entière, ``verify_transfer``) et l'exécution du ``transfer_exact`` du catalogue par ``Engine.propose``.
  ``ScreenObserver.execute`` refuse toujours :
  ``mc.py observe`` est inchangé.

Une entrée émise, même partiellement, appelle ``after_input(..., ended_at=fin réelle)`` (``maintain``) : la tentative
est consommée et la preuve ne vaut que pour des trames postérieures à cette fin.
"""

import json
import math
import multiprocessing as MP
import os
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from runtime.client_files import GAME_SUBDIRS, locate_options
from runtime.minecraft_control import STOP_FILE, ControlError, Windows
from runtime.screen_boat import BOAT_CAPABILITIES, boat_proven, reopen_boat, run_boat
from runtime.screen_boat_chest import CHEST_CAPABILITIES, boat_report, chest_proven, note_action, run_chest
from runtime.screen_boat_rider import RIDER_CAPABILITIES, run_rider
from runtime.screen_breath_trip import BREATH_CAPABILITIES, run_breath_trip
from runtime.screen_bucket import BUCKET_CAPABILITIES, bucket_proven, run_bucket
from runtime.screen_cave import CAVE_CAPABILITIES, run_cave
from runtime.screen_dive import run_dive
from runtime.screen_effects import look_fatigue
from runtime.screen_fire import (
    FIRE_CAPABILITIES,
    fire_alert,
    fire_douses,
    fire_proven,
    reopen_fire,
    run_fire,
    watch_fire,
)
from runtime.screen_fishing import FISH_CAPABILITIES, fish_offered, fish_proven, fish_request, run_fish
from runtime.screen_immersed import run_immersed_fight
from runtime.screen_inspect import check_inspect, inspect_block
from runtime.screen_monument import MONUMENT_CAPABILITIES, run_monument
from runtime.screen_observer import build_screen_observer
from runtime.screen_pillar import pillar_down, pillar_proven, pillar_up
from runtime.screen_rapids import ICE_BREAKERS, RAPIDS_CAPABILITIES, rapids_proven, run_rapids
from runtime.screen_sail import SAIL_CAPABILITIES, run_sail, sail_proven
from runtime.screen_source import DesktopApi
from runtime.screen_survey import survey
from runtime.screen_swim import SWIM_CAPABILITIES, feed_fluids, note_eye_fluid, reopen_swim, run_swim, swim_proven
from runtime.screen_tracker import ScreenTracker
from runtime.screen_walk import ScreenWalker
from runtime.screen_water_combat import fights_in_water, refuse_unseen_water, run_water_fight, water_fight_proven
from runtime.screen_wreck import WRECK_CAPABILITIES, run_loot

from minecraftia.block_break import (
    DEFAULT_BREAK_LIMITS,
    GAME_VIEW,
    BreakMonitor,
    BreakRefused,
    BreakResult,
    FinalReading,
    check_break,
    held_name,
    prove_break,
    tool_change,
)
from minecraftia.block_place import PlaceAbsent, PlaceRefused, PlaceSettings, held_from_hotbar, place_block
from minecraftia.block_tools import drops_with, tool_for_block
from minecraftia.boat import DEFAULT_BOAT_LIMITS
from minecraftia.break_timing import BreakTimes, DropKnowledge, break_key
from minecraftia.bucket import DEFAULT_BUCKET_LIMITS
from minecraftia.collect_drops import REFERENCE_MAX_AGE
from minecraftia.combat import (
    FightMachine,
    FightResult,
    Sight,
    choose_weapon,
    fight_limits,
    hit_interval,
    reacquire_plan,
)
from minecraftia.day_clock import finishes_before_night, sleep_advice
from minecraftia.day_sync import decide_pause_enter
from minecraftia.effects import EffectBook
from minecraftia.engine import (
    REUSE_AGE,
    RULES,
    TARGET_FIELDS,
    TARGET_RETRIES,
    TARGET_RETRY_DELAY,
    WATER_FIGHT,
    Engine,
    Observation,
    Stopped,
    UnidentifiedStack,
    anonymous_blockers,
    inventory_view,
    same_evidence,
)
from minecraftia.explore import scan_plan
from minecraftia.footing import ice_under, landing_refusal, slide_refusal
from minecraftia.hotbar import HOTBAR_MENU_OFFSET, HoldIntent, HoldPlan, hotbar_cells, hotbar_summary, plan_hold
from minecraftia.immersed_combat import ImmersedOffer
from minecraftia.interactions import sleep_blocker
from minecraftia.lava import FireMemory
from minecraftia.lava_bridge import edge_refusal
from minecraftia.level_time import LevelTimeError, read_level_time, written_levels
from minecraftia.menu_roles import slot_state
from minecraftia.navigation import POSITION_ERROR, Action, angle_difference
from minecraftia.potions import POTION_CAPABILITIES
from minecraftia.precise_wait import SHORT_WAIT, PreciseWait
from minecraftia.route import drop_clear
from minecraftia.sail import DEFAULT_SAIL_LIMITS
from minecraftia.screen_actions import (
    Decision,
    Effect,
    Expectation,
    MaintenanceState,
    Next,
    action_limits,
    after_input,
    arm_stack,
    decide_f3_open,
    decide_park,
    decide_pause_exit,
    make_planner,
    masked_place_parking,
    observe_state,
    prepare_stack,
    prepare_transfer,
    reconcile,
    resolve_transfer_source,
    slot_contents,
    verify_f3_open,
    verify_parked,
    verify_pause_exit,
    verify_pickup,
    verify_place,
    verify_place_parking,
    verify_transfer,
)
from minecraftia.screen_aim import (
    DEFAULT_AIM_LIMITS,
    AimCalibration,
    after_look_input,
    decide_move,
    f3_orientation,
    mouse_prime,
    usable_calibration,
    verify_look,
    wrap_yaw,
)
from minecraftia.screen_click import ClickSequencer, TooltipPending
from minecraftia.screen_contracts import Rect
from minecraftia.screen_f3 import f3_reader, scan_f3
from minecraftia.screen_icons import (
    TOOLTIP_STYLE,
    ConfirmStatus,
    confirm_item_name,
    has_tooltip_frame,
    learn_from_hover,
    read_hover_tooltip,
    select_hovers,
)
from minecraftia.screen_identity import needs_tooltip_confirmation
from minecraftia.screen_input import (
    DEFAULT_FIXED_KEYS,
    DEFAULT_LIMITS,
    InputPlan,
    InputRefused,
    StepKind,
    release_steps,
    require_fresh,
    resolve_binding,
    validate_plan,
)
from minecraftia.screen_observation import TICKS_PER_SECOND, Field, Interface, Source, jsonable
from minecraftia.screen_phase import RAISED_PITCH
from minecraftia.screen_profile import is_mouse_code
from minecraftia.screen_reader import ScreenRead
from minecraftia.screen_target import (
    PITCH_LIMIT,
    TargetRefused,
    aim_angles,
    aim_at_block,
    reachable_angles,
)
from minecraftia.screen_text import TemplateGlyphReader
from minecraftia.screen_track import track_layout
from minecraftia.screen_walk import DEFAULT_CALIBRATION, SNEAKING, check_rise, choose_mode, heading
from minecraftia.slow_break import MESSAGES, TOO_LONG, Slowness, expected_seconds, slow_refusal
from minecraftia.stack_sizes import StackKnowledge
from minecraftia.state import FocusLost, IdentityConfig, Uncertain
from minecraftia.survival import (
    ATTACK_PRESS_SECONDS,
    ATTACK_SETTLE,
    DEFAULT_SURVIVAL,
    EAT_SECONDS,
    EAT_SETTLE,
    AttackResult,
    SurvivalLimits,
    SurvivalRefused,
    check_attack,
    eat_check,
    points,
    prove_attack,
    prove_eat,
    vitals_of,
)
from minecraftia.swim import DEFAULT_SWIM_LIMITS, head_out, surface_level
from minecraftia.terrain import SOLID, STANDING_EYE, TerrainMap, floor_level
from minecraftia.travel import walker_view
from minecraftia.water_config import DEFAULT_WATER
from minecraftia.water_map import EMPTY_FLUID, LAVA, WATER, FluidMap, water_known

SLOTS = 16  # entrées simultanément tenues au plus (Maj + clic : 2)
WAIT_STEP = 0.01  # s, pas de garde pendant une attente : réaction à F8 en moins de 100 ms
DEADLINE_MARGIN = 2.0  # s, délai de grâce du moniteur au-delà de la durée du plan (comme run_action)
OVERRUN = 0.5  # s, dépassement toléré de la durée déclarée du plan avant abandon
MONITOR_POLL = 0.02  # s, période de surveillance du moniteur
MONITOR_START_TIMEOUT = 10.0  # s, démarrage d'un processus spawn
JOURNAL_MAX = 1000  # entrées conservées en mémoire pour la consultation (les plus anciennes sont oubliées)
MAX_REREADS = 3  # relectures au plus après une entrée d'entretien (deux absences concordantes suffisent à suspendre)
REREAD_DELAY = 0.2  # s entre deux relectures de preuve (au-delà de la latence mesurée ; à qualifier)
RAW_STEP_COUNTS = 96  # counts de souris par sous-pas d'un regard quand l'entrée brute est active (24 sinon)
QUICK_PROOF = 0.3  # s au plus pour prouver une rotation par lectures réduites
SURVEY_SECONDS = 12.0  # s au plus pour un balayage de cases (``scan_area`` avec ``targets``)
COMPOSED_AGE = 2.5  # s : âge maximal de la vraie lecture complète sous une lecture réduite adoptée (``_adopt``)
LONG_BREAK = 0.45  # s : appui assez long pour une lecture complète pendant l'appui et une preuve avant relâchement
TURN_PROOF = 0.08  # s de lectures réduites après l'appui avant de tourner vers le bloc suivant (solo, à qualifier)
HELD_TURN = 0.2  # s après le cassage vu : fin au plus tard d'un regard « Attaquer » tenu (attente du jeu : 0,25 s)
FATIGUE_EVERY = 0.25  # s entre deux relectures de l'icône de fatigue pendant un appui, hors de l'eau (à qualifier)
HELD_TURN_COST = (1.2, 0.005)  # durée réelle d'un mouvement : facteur de sa durée déclarée, puis s en plus (mesurés)
NOT_BEFORE_MARGIN = 0.02  # s au-delà de l'instant de preuve (time.monotonic : pas de 15,6 ms sous Windows)
MAINTENANCE_ACTIONS = ("pause_exit", "f3_open", "park")  # ordre de décision : pause, puis F3, puis stationnement
LOOK_SETTLE = 0.05  # s, entre la fin d'une impulsion de regard et la lecture qui la prouve (à qualifier)
HOTBAR_SETTLE = 0.05  # s, entre le relâchement de key.hotbar.N et la lecture qui prouve la case choisie (à qualifier)
INVENTORY_SETTLE = 0.15  # s, entre key.inventory et la lecture qui prouve l'inventaire ouvert (hold_item, à qualifier)
HOLD_CLOSE_SETTLE = 0.10  # s, entre Échap et la lecture qui prouve le retour en vue de jeu (hold_item, à qualifier)
OPEN_SETTLE = 0.15  # s, estimation de trois ticks de 50 ms pour stabiliser le rendu, à mesurer en jeu
MAX_OPEN_SETTLE = 0.50  # s, borne du délai explicite avant la rafale qui prouve une ouverture
MISSION_HOVER_BUDGET = 12  # survols d'apprentissage au plus par mission (ID4, I5) ; réarmé par reset_hover_budget
LEARNING_MODES = ("auto", "hover")  # ``screen.identity.mode`` qui autorisent l'apprentissage par survol
CONFIRM_REASONS = {ConfirmStatus.MISMATCH: "tooltip_mismatch", ConfirmStatus.TOOLTIP_UNREADABLE: "tooltip_unreadable",
                   ConfirmStatus.NAME_UNKNOWN: "tooltip_name_unknown",
                   ConfirmStatus.NAME_AMBIGUOUS: "tooltip_name_ambiguous"}
F8_VK = 0x77
# Actions du moteur que la session exécute (essai opérateur). ``target`` (E8.5 lot 3) : visée d'un bloc déclaré par le
# regard déjà qualifié ; simulation seulement. ``place_block`` (docs/monde-poser.md) : simulation seulement, offert
# seulement quand la session porte une permission ``placing`` (``ScreenControl.placing``).
SESSION_QUALIFIED = ("open", "close", "transfer_exact", "target", "place_block")
# Session d'opérateur seulement (E8.4) : ``sleep`` s'y ajoute ; ``json`` et ``mcp --screen`` gardent SESSION_QUALIFIED.
OPERATOR_QUALIFIED = (*SESSION_QUALIFIED, "sleep")
# Capacités internes de sous-mission (E8.5 lot 1) : exécutées par ``ScreenControl`` à la demande du moteur
# (``Engine.propose(..., internal=True)``), jamais au catalogue de la manageuse. ``craft``, ``smelt``, ``collect`` :
# simulation seulement ; ``walk_segment`` (déplacement, N2) : essayé en jeu par le moteur (execution-ecran.md 10.88).
# ``select_hotbar`` (docs/monde-barre-rapide.md, lot C) : simulation seulement.
# ``hold_item`` (lot D) : simulation seulement, de même.
# ``scan_area`` (lot B du déplacement, balayage du regard sur place) : simulation seulement.
# ``inspect_block`` (docs/monde-construire.md, B7) : simulation seulement, regard et lecture réduite.
# ``eat`` et ``attack_entity`` (docs/monde-survie.md, lot B) : simulation seulement ; ``attack_entity`` n'est
# offert qu'avec une permission ``fighting`` (``ScreenControl.fighting``). ``fight_entity`` (lot C, combat enchaîné) :
# simulation seulement, même permission.
INTERNAL_QUALIFIED = ("craft", "smelt", "collect", "smelt_status", "walk_segment", "step_segment", "select_hotbar",
                      "hold_item", "scan_area", "inspect_block", "eat", "attack_entity", "fight_entity",
                      "pillar_up", "pillar_down", *SWIM_CAPABILITIES,  # nage (A2) : simulation seulement
                      *BOAT_CAPABILITIES, *SAIL_CAPABILITIES)  # bateau (A5, A6) : simulation seulement
# Eaux difficiles (docs/eau-et-bateaux.md, B1) : simulation seulement ; offertes et prouvées comme la nage.
INTERNAL_QUALIFIED += RAPIDS_CAPABILITIES
INTERNAL_QUALIFIED += CAVE_CAPABILITIES  # grottes noyées (D3) : simulation seulement ; de même
INTERNAL_QUALIFIED += BREATH_CAPABILITIES  # trajet sous respiration aquatique (D7) : simulation seulement ; de même
INTERNAL_QUALIFIED += MONUMENT_CAPABILITIES  # monument (D5) : simulation seulement ; change l'inventaire
INTERNAL_QUALIFIED += WRECK_CAPABILITIES  # coffre immergé (D4) : simulation seulement ; étape d'un trajet de D7
WATER_CAPABILITIES = (SWIM_CAPABILITIES + RAPIDS_CAPABILITIES + CAVE_CAPABILITIES + BREATH_CAPABILITIES
                      + MONUMENT_CAPABILITIES + WRECK_CAPABILITIES)
# Pilier (docs/monde-recolter.md) : simulation seulement ; offert avec les permissions ``placing`` et ``breaking``.
PILLAR_CAPABILITIES = ("pillar_up", "pillar_down")
# Tronçon de marche (docs/deplacement.md, N2) : regard tourné vers l'arrivée et baissé vers le sol (chaque lecture
# réduite est alors une sonde du terrain devant le joueur, 10.86).
WALK_PITCH = 35.0
# Balayage à l'arrêt contre un obstacle (DP2) : écarts de lacet autour du tronçon, d'un côté puis de l'autre, et
# tangage légèrement baissé (le rayon reste à hauteur du corps sur quelques blocs) ; une sonde par direction.
# Six directions (10.91) : dix directions plus rasantes apprennent plus de cases mais ne réduisent pas les heurts et
# coûtent 7 s au lieu de 4,7 s par balayage.
SWEEP_OFFSETS = (-30.0, -55.0, -80.0, 30.0, 55.0, 80.0)
SWEEP_PITCH = 12.0
LEDGE_REACH = (0.3, 0.6, 0.9, 1.2)  # blocs devant les pieds, le long du tronçon : colonne où le bord retient
# Capacités qui ne changent pas les quantités de l'inventaire : la référence d'une série de ramassages survit.
INVENTORY_NEUTRAL = frozenset({"walk", "look", "navigate", "target", "open", "close", "sleep", "walk_segment",
                               "step_segment", "select_hotbar", "hold_item", "break_block", "scan_area",
                               "inspect_block", "pillar_up", "pillar_down", *WATER_CAPABILITIES}) - ICE_BREAKERS \
    - frozenset(MONUMENT_CAPABILITIES + WRECK_CAPABILITIES)
# Feu et lave (docs/eau-et-bateaux.md, B2) : simulation seulement ; interne, sans effet sur l'inventaire.
INTERNAL_QUALIFIED += FIRE_CAPABILITIES
INTERNAL_QUALIFIED += CHEST_CAPABILITIES  # coffre d'un bateau (C4) : simulation seulement
INTERNAL_QUALIFIED += RIDER_CAPABILITIES  # passagers d'un bateau (C5) : simulation seulement
INTERNAL_QUALIFIED += BUCKET_CAPABILITIES  # seau (docs/eau-et-bateaux.md, C1) : simulation seulement ; interne
INVENTORY_NEUTRAL |= frozenset(FIRE_CAPABILITIES)
WALK_CAPABILITIES = ("walk_segment", "step_segment")
# Pêche (docs/eau-et-bateaux.md, C3) : simulation seulement ; change l'inventaire.
INTERNAL_QUALIFIED += FISH_CAPABILITIES
INTERNAL_QUALIFIED += POTION_CAPABILITIES  # potions et effets (D1) : simulation seulement ; interne
# Balayage du regard sur place (lot B du déplacement) : offert comme la marche (champs de la vue de jeu lus), borné en
# durée (``SCAN_MAX_SECONDS``, à qualifier) ; ``SCAN_HITS_KEPT`` blocs et fluides vus gardés au journal du balayage.
SCAN_CAPABILITIES = ("scan_area",)
SCAN_MAX_SECONDS = 90.0
WATER_AIM = 0.2  # degrés : écart admis d'un regard qui lit les fluides
SCAN_HITS_KEPT = 200
SLEEP_WAIT = 30.0  # s d'attente du réveil après un coucher prouvé (lit ≈ 5 s, puis WAKE_CONFIRM), lectures seules
SLEEP_POLL = 0.25  # s entre deux lectures pendant cette attente (continuité du lecteur de phase : au plus 1 s)
SKY_BUDGET = 15.0  # s : durée totale bornée du regard levé de ``sleep`` (lever, lire le ciel, revenir), E8.4
SKY_READ_BEFORE = 8.0  # s : au-delà, le ciel n'est plus lu (retour immédiat) ; durée trop exposée au danger
LEVEL_WAIT = 3.0  # s : attente bornée de l'écriture de level.dat après la mise en pause (mesure 10.94 : < 1 s)
LEVEL_POLL = 0.1  # s entre deux examens du dossier saves/
MTIME_TOLERANCE = 0.05  # s : finesse supposée des dates de fichier ; élargit la borne haute de l'heure lue
LEVEL_SLACK = 2  # ticks : imprécision d'instant de l'écriture, de part et d'autre de DayTime (à qualifier)
ARM_WORD = "ARMER"
SESSION_QUALIFICATION = {
    "maintain": "qualifiée en direct (pause, F3, stationnement : sections 10 et 10.1 de docs/execution-ecran.md)",
    "look": "qualifié en direct (section 10.2)",
    "pickup": "clic gardé qualifié en direct (10.3) ; preuve d'effet par relecture : simulation seulement",
    "place": "clic gardé qualifié en direct (10.3) ; preuve d'effet par relecture : simulation seulement",
    "open": "simulation seulement : à qualifier en direct",
    "close": "simulation seulement : à qualifier en direct",
    "target": "simulation seulement (lot E8.5 lot 3) : à qualifier en direct (visée du centre d'un bloc déclaré à "
              "portée par le regard, preuve par le bloc visé de F3 ; aucun déplacement)",
    "sleep": "simulation seulement (lot E8.4) : à qualifier en direct (regard levé pour lire le ciel, retour sur le "
             "lit, clic droit sur le lit, écran du lit, réveil)",
    "time": "simulation seulement (lot E8.4) : lecture, aucune entrée (heure du jeu estimée, temps avant la nuit)",
    "transfer": "simulation seulement : à qualifier en direct (Maj + clic gardé, pile entière ; "
                "transfer_exact du catalogue de même)",
    "split": "simulation seulement (lot E8.2) : à qualifier en direct (prise partielle, clics droits)",
    "craft": "simulation seulement (lot E8.2) : à qualifier en direct (fabrication rapide, établi et grille 2 x 2)",
    "smelt": "simulation seulement (lot E8.3) : à qualifier en direct (chargement du four, flèche et flamme)",
    "smelt_status": "simulation seulement (lot E8.3) : lecture, aucune entrée",
    "collect": "simulation seulement (lot E8.3) : à qualifier en direct (Maj + clic sur la sortie du four)",
    "place_block": "simulation seulement (docs/monde-poser.md) : à qualifier en direct (visée de la face d'un appui, "
                   "une impulsion « utiliser », preuve par le bloc visé et la quantité tenue)",
    "select_hotbar": "simulation seulement (lot C) : à qualifier en direct (key.hotbar.N du profil, délai "
                     "HOTBAR_SETTLE, repère de sélection relu, rangée des chiffres AZERTY)",
    "break_block": "simulation seulement (lot C du cassage) : à qualifier en direct (appui maintenu de key.attack, "
                   "bloc visé relu par F3, temps appris, délai de stabilisation, serveur)",
    "hold_item": "simulation seulement (lot D) : à qualifier en direct (key.inventory du profil, INVENTORY_SETTLE, "
                 "prise et pose de la pile entière dans l'inventaire du joueur, Échap, HOLD_CLOSE_SETTLE, identité "
                 "des objets de la barre en vue de jeu, tags des jars)",
    "eat": "simulation seulement (survie, lot B) : à qualifier en direct (key.use du profil maintenu EAT_SECONDS, "
           "faim lue en hausse et quantité tenue réduite de un, EAT_SETTLE)",
    "drink_potion": "simulation seulement (D1) : à qualifier en direct (panneau des effets et couleurs de la durée, "
                    "infobulle de la potion, DRINK_SECONDS, icône vue sous F3)",
    "read_effects": "simulation seulement (D1) : à qualifier en direct (panneau des effets, infobulle des pièces "
                    "d'armure enchantées)",
    "fish_once": "simulation seulement (C3) : à qualifier en direct (cadence de la bande du bouchon, couleur et "
                 "mouvement du bouchon, barre de durabilité, key.use)",
    "attack_entity": "simulation seulement (survie, lot B) : à qualifier en direct (ligne « Targeted Entity » de F3, "
                     "un clic court de key.attack, ATTACK_SETTLE, entité visée relue)",
    "fight_entity": "simulation seulement (survie, lot C) : à qualifier en direct (coups enchaînés vérifiés un à un, "
                    "HIT_INTERVAL, réacquisition par petits regards, choix de l'arme par hold_item)",
    "inspect_block": "simulation seulement (B7) : à qualifier en direct (rotation vers le centre de la case, lecture "
                     "réduite distincte, portée de F3, reducedDebugInfo)",
    "scan_area": "simulation seulement (lot B du déplacement) : à qualifier en direct (regards par look_by, lecture "
                 "réduite après chaque regard, fluide visé, durée d'un regard)",
    "hover": "survol et lecture de Coal qualifiés en direct (vanilla 1.20.6, échelle 4, section 10.26)",
    "learn": "simulation seulement (lot ID4) : à qualifier en direct (apprentissage borné par survol)",
}
# Niveau de qualification de l'exécution par capacité du catalogue, exposé à la manageuse (``context.observation.
# execution``) : « direct » = qualifié dans Minecraft par le chemin du catalogue (Engine.propose) ; « simulation » = en
# simulation seulement, ou un composant qualifié en direct mais pas le chemin complet ; « none » = non exécutable.
# Aucune coordonnée ni aucun chemin : seulement des références de section de docs/execution-ecran.md.
QUALIFIED_CLIENTS = ("Minecraft Java 1.20.6 vanilla solo et Forge 1.20.1 solo, monde de qualification isolé ; "
                     "aucun serveur multijoueur ni autre client qualifié")
EXECUTION_QUALIFICATION = {
    "open": ("direct", "docs/execution-ecran.md 10.13, 10.14",
             "Ouverture du coffre visé, par Engine.propose ; qualifiée en direct (" + QUALIFIED_CLIENTS + ")."),
    "close": ("direct", "docs/execution-ecran.md 10.13, 10.14",
              "Fermeture du coffre, par Engine.propose ; qualifiée en direct (" + QUALIFIED_CLIENTS + ")."),
    "transfer_exact": ("direct", "docs/execution-ecran.md 10.16, 10.19, 10.20",
                       "Maj + clic gardé d'une pile entière d'un objet identifié, par Engine.propose ; dépôt et "
                       "reprise qualifiés en direct par json et mcp (" + QUALIFIED_CLIENTS + " ; "
                       "objet plat identifié par gabarit, échelle 4 ; objet de mod identifié par empreinte apprise "
                       "sur Forge 1.20.1). Pile entière uniquement : une quantité "
                       "différente de la pile est refusée avant toute entrée. Piles non identifiées "
                       "voisines (lot ID3) : "
                       "tolérées seulement si elles ne peuvent pas être l'objet demandé, sinon refus item_unidentified "
                       "avant toute entrée ; simulation seulement, à qualifier en direct."),
}
EXECUTION_QUALIFICATION["place_block"] = (
    "simulation", "docs/monde-poser.md",
    "Pose de l'objet tenu contre la face d'un appui plein, par Engine.propose ; simulation seulement. Exige la "
    "permission placing de la session et l'objet tenu lu dans la barre rapide (case choisie, objet identifié et "
    "quantité) : sinon refus held_unknown sans entrée.")
NOT_EXECUTABLE = "Non exécutable par ce backend : aucune entrée qualifiée pour cette capacité du catalogue."
STOP_PREFIX = "Stopped"  # message de ``Windows.check_stop`` : « Stopped: F8 or stop file. »

_DOWNS = {StepKind.KEY_DOWN, StepKind.BUTTON_DOWN}
_UPS = {StepKind.KEY_UP, StepKind.BUTTON_UP}


# ---------------------------------------------------------------------------------------------------
# Erreurs et comptes rendus
# ---------------------------------------------------------------------------------------------------

class InputAborted(InputRefused):
    """Plan interrompu ou refusé. ``emitted`` : au moins une entrée a été tentée (l'effet est alors possible) ;
    ``completed`` : étapes terminées ; ``ended_at`` : fin réelle (monotonic), après relâchement ; ``released`` et
    ``release_errors`` : ce qui a été relâché et ce qui a échoué. ``code`` : ``stopped``, ``stale_input``,
    ``focus_failed``, ``focus_lost``, ``send_failed``, ``observation_failed``, ``release_failed``, ``error``…"""

    def __init__(self, code, message, *, emitted, completed, ended_at, released=(), release_errors=()):
        super().__init__(code, message)
        self.emitted, self.completed, self.ended_at = emitted, completed, ended_at
        self.released, self.release_errors = tuple(released), tuple(release_errors)


class InputStopped(InputAborted, Stopped):
    """Arrêt d'urgence (F8, fichier d'arrêt) : le moteur le range sous le code ``stopped``."""


@dataclass(frozen=True)
class InputReport:
    label: str
    completed: int
    started_at: float
    ended_at: float
    frame_seq: int
    frame_age: float  # s, âge de la trame de confirmation au moment de la première entrée


@dataclass(frozen=True)
class MaintenanceResult:
    status: str  # "none" (aucune entrée) ou "done" ; une entrée interrompue lève ``InputAborted``
    reason: str
    label: str = ""
    ended_at: float | None = None


@dataclass(frozen=True)
class MaintenanceEntry:
    """Ligne du journal d'entretien (en mémoire, sérialisable) : décision, entrée émise, vérification ou arrêt."""

    index: int
    at: float  # monotonic de l'observateur
    # decision | input | verification | read_failed | focus | focus_failed | focus_skipped | aborted | suspended
    # | resumed
    kind: str
    action: str
    reason: str
    detail: str = ""
    act: bool | None = None
    read_seq: int | None = None
    effect: str | None = None
    next: str | None = None
    data: dict | None = None  # preuves scalaires d'un refus (clé absente quand il n'y en a pas)

    def to_dict(self):
        entry = asdict(self)
        if entry["data"] is None:
            del entry["data"]
        return entry


@dataclass(frozen=True)
class MaintenanceCycle:
    """Issue d'un appel à ``maintain_once`` : ``none`` (rien à faire), ``waiting`` (tentative en attente de preuve,
    rien envoyé), ``resolved`` (effet prouvé), ``unresolved`` (borne de relectures atteinte, jamais de renvoi),
    ``refused`` (entrée refusée avant tout envoi) ou ``suspended`` (entretien suspendu, la manageuse en est informée).
    """

    status: str
    action: str = ""
    reason: str = ""
    effect: str | None = None
    rereads: int = 0
    decisions: tuple = ()  # ((action, a agi, motif), ...) dans l'ordre d'évaluation


@dataclass(frozen=True)
class DaySync:
    """Issue de ``ScreenControl.sync_day_from_save`` : ``synced`` (base ``level_dat`` adoptée), ``refused`` (aucune
    entrée émise) ou ``failed`` (Échap émis, aucune base adoptée). ``paused`` : menu de pause laissé ouvert (``True``),
    fermé (``False``) ou état non établi (``None``) ; ``True`` ou ``None`` est à signaler à la manageuse ou au joueur.
    ``estimate`` : ``DayEstimate`` après l'appel (inconnue sans base)."""

    status: str
    code: str
    reason: str
    estimate: object = None
    day_time: int | None = None
    paused: bool | None = False
    escapes: int = 0

    def to_dict(self):
        return {"status": self.status, "code": self.code, "reason": self.reason, "day_time": self.day_time,
                "paused": self.paused, "escapes": self.escapes,
                "day": None if self.estimate is None else self.estimate.to_dict()}


@dataclass(frozen=True)
class LookResult:
    """Issue de ``look_by`` : ``aligned`` (dans la tolérance, éventuellement sans aucune entrée), ``unaligned`` (le
    mouvement et ses corrections n'ont pas amené le regard dans la tolérance), ``refused`` (aucune entrée à cause de
    ``reason``), ``unverified`` (un mouvement a été émis mais sa rotation n'est pas prouvée : aucune autre entrée,
    relire), ``interrupted`` (entrée interrompue). ``impulses`` : mouvements émis (mesure, mouvement unique,
    corrections) ; ``rotations`` : rotation observée après chacun."""

    status: str
    reason: str
    impulses: int = 0
    orientation: tuple | None = None  # dernier (lacet, tangage) lu par F3
    remaining: tuple | None = None  # (lacet, tangage) restant, degrés
    rotations: tuple = ()  # rotation observée après chaque impulsion
    gain: str = ""  # estimated | measured


@dataclass(frozen=True)
class StackResult:
    """Issue de ``pickup_slot``, ``place_slot`` et ``reconcile_stack`` : ``done`` (effet prouvé par une lecture
    distincte, curseur garé), ``refused`` (aucune entrée : précondition ou garde), ``absent`` (l'état d'avant est
    relu deux fois : le clic n'a rien produit, jamais renvoyé), ``suspended`` (état autre ou divergent : l'opérateur
    tranche), ``unresolved`` (preuve non concluante dans la borne de relectures : ``reconcile_stack`` relit, sans
    entrée) ou ``none`` (rien en attente). Une entrée interrompue lève ``InputAborted`` et laisse la tentative en
    attente."""

    status: str
    reason: str
    action: str = ""
    slot: int | None = None
    effect: str | None = None
    rereads: int = 0


class StackPending:
    """Dernier clic de case émis et sa preuve : tant qu'il n'est pas prouvé, aucun autre clic (jamais de renvoi)."""

    def __init__(self, expectation, before=None):
        self.expectation, self.checks = expectation, []
        self.before = before
        self.masked_parking_attempted = False
        self.parking_proof = None


@dataclass(frozen=True)
class HoverResult:
    """Issue de ``hover_slot`` (lot ID4) : ``done`` (infobulle lue, pointeur regardé et relu) ou ``refused`` (motif
    dans ``reason``). ``tooltip`` : champ du nom lu (illisible si le cadre n'est pas repéré) ; ``read`` : la lecture
    complète curseur garé qui **suit** le survol. Aucun bouton n'est jamais pressé."""

    status: str
    reason: str
    slot: int | None = None
    tooltip: object = None
    detail: str = ""
    read: object = field(default=None, repr=False, compare=False)

    def to_dict(self):
        name = getattr(self.tooltip, "value", None) if getattr(self.tooltip, "ok", False) else None
        return {"status": self.status, "reason": self.reason, "slot": self.slot, "name": name, "detail": self.detail}


@dataclass(frozen=True)
class LearnReport:
    """Issue de ``learn_by_hover`` : ``attempts`` (case, statut) pour chaque survol tenté, ``learned`` (case,
    identifiant) pour chaque empreinte persistée, ``budget_left`` : survols restants pour la mission."""

    status: str  # "done" (au moins un survol tenté ou rien à apprendre) ou "refused"
    reason: str
    attempts: tuple = ()
    learned: tuple = ()
    budget_left: int = 0

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "attempts": [list(a) for a in self.attempts],
                "learned": [list(item) for item in self.learned], "budget_left": self.budget_left}


@dataclass(frozen=True)
class ClickRecord:
    """Dernier clic émis (même partiellement) : la preuve de son effet vient d'une lecture distincte."""

    attempt: object
    completed: bool


def load_aim(path):
    """Calibration du regard enregistrée (profil local ignoré) ; ``None`` si absente ou illisible : réestimer."""
    if path is None:
        return None
    try:
        return AimCalibration.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, InputRefused):
        return None


def save_aim(path, calibration):
    """Écrit la calibration (remplacement atomique) ; sans ``path``, rien n'est écrit."""
    if path is None:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(calibration.to_dict(), indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temp, path)


# ---------------------------------------------------------------------------------------------------
# Entrées tenues, partagées avec le moniteur
# ---------------------------------------------------------------------------------------------------

class Holds:
    """Codes acquis par la session et échéance du plan en cours. En production, ``slots`` et ``deadline`` sont des
    objets partagés entre processus (``RawArray``, ``RawValue``) ; en test, une liste et un espace de noms."""

    def __init__(self, slots=None, deadline=None):
        self.slots = [0] * SLOTS if slots is None else slots
        self.deadline = SimpleNamespace(value=0.0) if deadline is None else deadline

    def claim(self, code):
        """Inscrit ``code`` **avant** son envoi : une entrée d'envoi incertain reste à relâcher."""
        free = None
        for index, value in enumerate(self.slots):
            if value == code:
                return
            if value == 0 and free is None:
                free = index
        if free is None:
            raise ControlError("Too many inputs held at once.")
        self.slots[free] = code

    def clear(self, code):
        for index, value in enumerate(self.slots):
            if value == code:
                self.slots[index] = 0

    def owned(self):
        return tuple(sorted({value for value in self.slots if value}))

    def arm(self, until):
        self.deadline.value = float(until)

    def disarm(self):
        self.deadline.value = 0.0

    def expired(self, now):
        until = self.deadline.value
        return until > 0 and now > until


def release_codes(desktop, codes, on_released=None):
    """Relâche ``codes`` (boutons d'abord, puis touches) sans garde ni arrêt : ``(relâchés, erreurs)``. Un échec
    n'empêche pas de relâcher les autres."""
    released, errors = [], []
    for step in release_steps(codes):
        try:
            if step.kind is StepKind.BUTTON_UP:
                desktop.button_code(step.code, False)
            else:
                desktop.key_code(step.code, False)
        except Exception as exc:  # tout échec est consigné, le relâchement continue
            errors.append(f"{step.code:#x}: {exc}")
        else:
            released.append(step.code)
            if on_released is not None:
                on_released(step.code)
    return tuple(released), tuple(errors)


# ---------------------------------------------------------------------------------------------------
# Moniteur de relâchement de la session (N9)
# ---------------------------------------------------------------------------------------------------

def monitor_loop(holds, channel, *, f8_down, release, trip_stop, clock=time.time, sleep=time.sleep,
                 poll=MONITOR_POLL, ready=None):
    """Surveillance indépendante du processus principal ; rend la raison de sortie.

    - ``channel`` (extrémité de lecture d'un ``Pipe``) : ``EOFError`` ou ``OSError`` = le processus principal a
      disparu ⇒ arrêt d'urgence, relâchement de tout, fin ; le message ``"close"`` relâche ce qui reste et termine ;
    - ``f8_down()`` : F8 pressé ⇒ arrêt d'urgence et relâchement de ce qui est tenu (une fois par pression) ;
    - ``holds.expired(clock())`` : un plan a dépassé son échéance ⇒ arrêt d'urgence et relâchement.
    ``release(codes)`` rend ``(relâchés, erreurs)`` ; ``trip_stop()`` pose le fichier d'arrêt."""
    if ready is not None:
        ready.set()
    f8_seen = False
    while True:
        reason = None
        try:
            while channel.poll(0):
                if channel.recv() == "close":
                    reason = "closed"
                    break
        except (EOFError, OSError):
            reason = "main_exited"
        if reason is None:
            f8 = bool(f8_down())
            if f8 and not f8_seen:
                reason = "f8"
            elif f8 and holds.owned():  # F8 maintenu : une entrée acquise entre-temps est relâchée aussi
                release(holds.owned())
            f8_seen = f8
        if reason is None and holds.expired(clock()):
            reason = "deadline"
        if reason is not None:
            if reason != "closed":
                trip_stop()
            owned = holds.owned()
            if owned:
                released, errors = release(owned)
                for code in released:
                    holds.clear(code)
                if errors:
                    print("Monitor cleanup: " + "; ".join(errors), file=sys.stderr)
            if reason in ("closed", "main_exited"):
                return reason
            holds.disarm()
        sleep(poll)


def run_monitor(reader, slots, deadline, ready, poll):
    """Point d'entrée du processus de surveillance (spawn) : le seul endroit où le moniteur touche Windows."""
    desktop = Windows()
    try:
        monitor_loop(Holds(slots, deadline), reader, f8_down=lambda: desktop.down(F8_VK),
                     release=lambda codes: release_codes(desktop, codes), trip_stop=STOP_FILE.touch, ready=ready,
                     poll=poll)
    finally:
        reader.close()


class SessionMonitor:
    """Un processus de surveillance par session (N9). ``start`` le crée une fois (le coût du démarrage ``spawn`` est
    payé hors des actions) ; ``healthy`` doit rester vrai pour que ``ScreenInputs`` émette quoi que ce soit."""

    def __init__(self, *, poll=MONITOR_POLL, start_timeout=MONITOR_START_TIMEOUT, context=None, entry=run_monitor):
        self.poll, self.start_timeout, self.entry = poll, start_timeout, entry
        self.context = MP.get_context("spawn") if context is None else context
        self.process, self.writer, self._holds = None, None, None

    @property
    def holds(self):
        if self._holds is None:
            raise ControlError("The release monitor is not started.")
        return self._holds

    def start(self):
        if self.process is not None:
            return
        ctx = self.context
        reader, writer = ctx.Pipe(duplex=False)
        slots, deadline, ready = ctx.RawArray("i", SLOTS), ctx.RawValue("d", 0.0), ctx.Event()
        process = ctx.Process(target=self.entry, args=(reader, slots, deadline, ready, self.poll), daemon=True)
        try:
            process.start()
        except BaseException:
            reader.close()
            writer.close()
            raise
        reader.close()
        if not ready.wait(self.start_timeout) or not process.is_alive():
            writer.close()
            process.terminate()
            process.join(1.0)
            raise ControlError("The release monitor did not start.")
        self.process, self.writer, self._holds = process, writer, Holds(slots, deadline)

    def healthy(self):
        return self.process is not None and self.process.is_alive()

    def close(self):
        process, writer = self.process, self.writer
        if process is None:
            return
        self.process = self.writer = None
        try:
            writer.send("close")
        except (BrokenPipeError, EOFError, OSError):
            pass
        finally:
            writer.close()
        process.join(3.0)
        if process.is_alive():
            process.terminate()
            process.join(1.0)
        if process.exitcode != 0:
            STOP_FILE.touch()
            raise ControlError("Input cleanup could not be confirmed.")


# ---------------------------------------------------------------------------------------------------
# Exécution d'un plan
# ---------------------------------------------------------------------------------------------------

class _Run:
    """État d'une exécution : où elle en est, pour classer l'échec et savoir quoi relâcher."""

    def __init__(self):
        self.completed, self.emitted, self.attempted, self.phase = 0, False, None, "preflight"
        self.frame_seq, self.frame_age, self.started_at = -1, 0.0, None


class EatAbsent(Uncertain):
    """Repas sans effet prouvé (faim et quantité tenue inchangées) : échec connu, rien en attente (``effect_absent``
    lu par ``Engine``, comme une pose sans effet)."""

    code = "eat_absent"
    effect_absent = True


class ScreenInputs:
    """Exécute des ``InputPlan`` sur la fenêtre ``target`` par l'adaptateur ``desktop`` (``Windows`` ou une
    simulation de même interface : ``guard``, ``focus``, ``client_box``, ``key_code``, ``button_code``, ``move``,
    ``point``, facultativement ``held_modifiers``). ``source`` (``FrameSource``) fournit la trame de confirmation.
    ``monitor`` (``SessionMonitor`` ou équivalent) partage les entrées tenues ; sans lui, le relâchement ne repose que
    sur le ``finally`` du processus."""

    def __init__(self, desktop, target, source, *, monitor=None, limits=DEFAULT_LIMITS, clock=time.monotonic,
                 sleep=time.sleep, wall=time.time, trip_stop=STOP_FILE.touch, precise=None):
        if not hasattr(source, "grab") or not isinstance(target, dict) or "hwnd" not in target:
            raise Uncertain("Entrées par écran : source de trames et fenêtre cible requises.")
        self.desktop, self.target, self.source, self.monitor, self.limits = desktop, target, source, monitor, limits
        self.clock, self.sleep, self.wall, self.trip_stop = clock, sleep, wall, trip_stop
        # Attentes du plan sur une horloge fine : ``time.monotonic`` a un pas de 15,6 ms sous Windows, qui rallongeait
        # chaque attente de 10 ou 20 ms (``precise_wait``). Horloge et sommeil injectés (simulation) : horloge du plan
        # et sommeil seul, sans attente active.
        real = clock is time.monotonic and sleep is time.sleep
        self.precise = precise if precise is not None else PreciseWait(
            time.perf_counter if real else clock, sleep, active=real)
        self._fine = time.perf_counter if real else clock
        self._local = Holds()
        self._busy = threading.Lock()
        self._holding = None  # ``(état, fenêtre, codes)`` pendant l'appel de ``step`` d'un maintien surveillé
        self.last_input_end = None  # horloge ``clock`` à la fin du dernier plan ou maintien (émis ou non)

    @property
    def holds(self):
        return self._local if self.monitor is None else self.monitor.holds

    def run(self, plan, *, frames=None, focus_first=False, confirm=None, capture=True):
        """Exécute ``plan`` ; rend un ``InputReport`` ou lève ``InputAborted`` (``InputStopped`` pour F8) après avoir
        relâché toutes les entrées. ``frames`` : trames concordantes d'un plan de clic de menu (``require_fresh``).
        ``confirm(frame)`` (facultatif) examine la trame de confirmation prise par ce plan, avant la première entrée :
        s'il lève ``InputRefused``, rien n'est émis (garde du clic, E6.3).

        ``capture=False`` (lots E8.2, entre deux visites d'un même lot) : **aucune capture** ni confirmation d'écran ;
        seule la garde de l'exécuteur joue, avant **chaque** étape (arrêt d'urgence F8, fenêtre cible la même et au
        premier plan, rectangle client inchangé, délai du plan). La fraîcheur d'une trame n'est alors pas exigée :
        l'appelant l'a établie à la dernière confirmation et borne le délai écoulé depuis. Incompatible avec
        ``confirm`` (qui examine une trame)."""
        if not capture and confirm is not None:
            raise InputRefused("invalid_plan", "Sans capture, aucune trame de confirmation à examiner.")
        validate_plan(plan, self.limits)
        if confirm is not None and not callable(confirm):
            raise InputRefused("invalid_plan", "Contrôle de la trame de confirmation invalide.")
        if not self._busy.acquire(blocking=False):
            raise InputRefused("busy", "Un plan d'entrées est déjà en cours d'exécution.")
        try:
            return self._run(plan, frames, focus_first, confirm, capture)
        finally:
            self.last_input_end = self.clock()
            self._busy.release()

    def _run(self, plan, frames, focus_first, confirm=None, capture=True):
        state, failure = _Run(), None
        try:
            holds = self.holds
        except ControlError as exc:
            raise InputAborted("monitor_down", "Le moniteur de relâchement n'est pas démarré : aucune entrée.",
                               emitted=False, completed=0, ended_at=self.clock()) from exc
        try:
            self._preflight(state, focus_first)
            target = dict(self.target, input_box=self.desktop.client_box(self.target))
            frame = None
            if capture:
                state.phase = "confirm"
                frame = self.source.grab()
                state.frame_seq = frame.seq
                if confirm is not None:
                    state.phase = "confirm_check"
                    confirm(frame)
            holds.arm(self.wall() + plan.max_seconds + DEADLINE_MARGIN)
            state.started_at = self.clock()
            last = len(plan.steps) - 1
            for index, step in enumerate(plan.steps):
                self._guard(state, target)
                if index == 0:
                    if frame is not None:
                        state.frame_age = self.clock() - frame.captured_at
                        require_fresh(plan.scope, state.frame_age, self.limits, frames=frames)
                elif self.clock() - state.started_at > plan.max_seconds + OVERRUN:
                    raise InputRefused("plan_timeout", "Le plan d'entrées a dépassé sa durée déclarée.")
                self._step(step, target, state, holds, last=index == last)
                state.completed, state.attempted = index + 1, None
        except BaseException as exc:  # tout est relâché avant de relever l'erreur
            failure = exc
        to_release = set(plan.held_after(state.completed)) | set(holds.owned())
        if state.attempted is not None:
            to_release.add(state.attempted)
        released, errors = release_codes(self.desktop, to_release, holds.clear) if to_release else ((), ())
        ended_at = self.clock()
        if errors:  # relâchement incertain : arrêt d'urgence, et le moniteur garde l'échéance armée
            try:
                self.trip_stop()
            except OSError:
                pass
        else:
            holds.disarm()
        if failure is None and not errors:
            return InputReport(plan.label, state.completed, state.started_at, ended_at, state.frame_seq,
                               state.frame_age)
        if isinstance(failure, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise failure
        raise self._abort(failure, errors, state, ended_at, released) from failure

    def hold_during(self, codes, step, *, max_seconds, label="hold", focus_first=False):
        """Maintien surveillé (marche continue, docs/deplacement.md DP4 ; cassage d'un bloc, docs/monde-casser.md C4) :
        ``codes`` : touches du clavier ou boutons de souris (codes de ``screen_profile``). Presse ``codes`` dans
        l'ordre, puis appelle
        ``step()`` en boucle, garde de la fenêtre et de l'arrêt d'urgence avant chaque appel. ``step`` rend l'ensemble
        des codes à **garder** tenus (un sous-ensemble des codes tenus ; les autres sont relâchés aussitôt) ou ``None``
        pour finir. Durée bornée par ``max_seconds`` (échéance du moniteur armée en plus). Tout est relâché à la fin
        comme après un échec ; rend un ``InputReport`` ou lève ``InputAborted``."""
        codes = tuple(codes)
        if (not codes or len(set(codes)) != len(codes) or not all(type(code) is int and code > 0 for code in codes)
                or not callable(step) or type(max_seconds) not in (int, float) or not 0 < max_seconds <= 60):
            raise InputRefused("invalid_plan", "Maintien surveillé invalide.")
        if not self._busy.acquire(blocking=False):
            raise InputRefused("busy", "Un plan d'entrées est déjà en cours d'exécution.")
        try:
            return self._hold_during(codes, step, max_seconds, label, focus_first)
        finally:
            self.last_input_end = self.clock()
            self._busy.release()

    def move_held(self, plan, *, until):
        """Mouvement **relatif de la souris seulement**, émis depuis ``step`` d'un maintien surveillé, entrées tenues :
        même validation de plan et même garde (fenêtre, focus, arrêt) avant chaque sous-pas. ``until`` (horloge
        ``clock``) : plus aucun sous-pas dès cet instant. Rend ``(entier, fin)`` ; hors d'un maintien : refus."""
        if self._holding is None:
            raise InputRefused("not_holding", "Mouvement tenu demandé hors d'un maintien surveillé.")
        validate_plan(plan, self.limits)
        if any(step.kind is not StepKind.MOVE_REL for step in plan.steps):
            raise InputRefused("invalid_plan", "Pendant un maintien, seul un mouvement relatif est admis.")
        state, target, holds = self._holding
        for step in plan.steps:
            if self.clock() >= until:
                return False, self.clock()
            self._guard(state, target)
            self._step(step, target, state, holds)
        state.phase = "step"
        return True, self.clock()

    def wait_guarded(self, seconds, *, emitted):
        """Attente **sans aucune entrée** entre deux maintiens d'une même demande, avec la garde du plan (arrêt
        d'urgence, fenêtre, focus) avant et après. ``emitted`` : la demande a déjà agi. ``InputAborted`` sinon."""
        state = _Run()
        state.emitted, state.phase = emitted, "guard"
        try:
            self._wait(seconds, state, dict(self.target, input_box=self.desktop.client_box(self.target)))
        except Exception as exc:
            raise self._abort(exc, (), state, self.clock(), ()) from exc

    def _send_code(self, code, pressed):
        """Touche du clavier ou bouton de souris (``key.attack`` peut être l'un ou l'autre) selon le code."""
        if is_mouse_code(code):
            self.desktop.button_code(code, pressed)
        else:
            self.desktop.key_code(code, pressed)

    def _hold_during(self, codes, step, max_seconds, label, focus_first):
        state, failure, held = _Run(), None, []
        try:
            holds = self.holds
        except ControlError as exc:
            raise InputAborted("monitor_down", "Le moniteur de relâchement n'est pas démarré : aucune entrée.",
                               emitted=False, completed=0, ended_at=self.clock()) from exc
        try:
            self._preflight(state, focus_first)
            target = dict(self.target, input_box=self.desktop.client_box(self.target))
            holds.arm(self.wall() + max_seconds + DEADLINE_MARGIN)
            state.started_at = self.clock()
            for code in codes:
                self._guard(state, target)
                state.phase = "send"
                holds.claim(code)
                state.attempted, state.emitted = code, True
                self._send_code(code, True)
                held.append(code)
                state.attempted = None
            state.completed = len(codes)
            while True:
                self._guard(state, target)
                if self.clock() - state.started_at > max_seconds + OVERRUN:
                    raise InputRefused("plan_timeout", "Le maintien surveillé a dépassé sa durée.")
                state.phase = "step"
                self._holding = state, target, holds
                try:
                    keep = step()
                finally:
                    self._holding = None
                if keep is None:
                    break
                keep = set(keep)
                if not keep <= set(held):
                    raise InputRefused("invalid_plan", "Le maintien ne peut pas presser de nouvelle touche.")
                for code in [code for code in held if code not in keep]:
                    state.phase = "send"
                    self._send_code(code, False)
                    holds.clear(code)
                    held.remove(code)
        except BaseException as exc:  # tout est relâché avant de relever l'erreur
            failure = exc
        to_release = set(held) | set(holds.owned())
        if state.attempted is not None:
            to_release.add(state.attempted)
        released, errors = release_codes(self.desktop, to_release, holds.clear) if to_release else ((), ())
        ended_at = self.clock()
        if errors:
            try:
                self.trip_stop()
            except OSError:
                pass
        else:
            holds.disarm()
        if failure is None and not errors:
            return InputReport(label, state.completed, state.started_at, ended_at, -1, 0.0)
        if isinstance(failure, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise failure
        if isinstance(failure, Uncertain) and not isinstance(failure, InputRefused) and state.phase == "step":
            code = "focus_lost" if isinstance(failure, FocusLost) else "observation_failed"
            failure = InputRefused(code, str(failure))
        raise self._abort(failure, errors, state, ended_at, released) from failure

    def _preflight(self, state, focus_first):
        self.desktop.check_stop()
        if self.monitor is not None and not self.monitor.healthy():
            raise InputRefused("monitor_down", "Le moniteur de relâchement n'est pas actif : aucune entrée.")
        modifiers = getattr(self.desktop, "held_modifiers", None)
        if modifiers is not None and modifiers():
            raise InputRefused("modifiers_held", "Relâcher Maj, Ctrl, Alt et Windows avant toute entrée.")
        if focus_first:  # N10 : seulement avant la première entrée, jamais pendant un plan
            state.phase = "focus"
            self.desktop.focus(self.target)

    def _guard(self, state, target):
        state.phase = "guard"
        self.desktop.guard(target)

    def _wait(self, seconds, state, target, *, guarded=False, final=True):
        """Attend ``seconds`` en gardant la fenêtre. ``guarded`` : l'appelant vient de garder, sans entrée depuis (la
        première garde serait un doublon). ``final`` faux : l'étape suivante garde aussitôt (pas de garde de fin en
        double). Une attente d'au plus ``SHORT_WAIT`` (appui, attente entre deux clics) se fait d'un bloc, précise ;
        l'arrêt d'urgence et le premier plan sont contrôlés avant et après (au plus ``SHORT_WAIT`` s sans garde).
        Une attente plus longue garde tous les ``WAIT_STEP`` s."""
        if seconds <= SHORT_WAIT:
            if not guarded:
                self._guard(state, target)
            self.precise(seconds)
            if final:
                self._guard(state, target)
            return
        deadline = self._fine() + seconds
        first = True
        while True:
            if not (first and guarded):
                self._guard(state, target)
            first = False
            remaining = deadline - self._fine()
            if remaining <= 0:
                return
            self.sleep(min(WAIT_STEP, remaining))
            if not final and self._fine() >= deadline:
                return

    def _step(self, step, target, state, holds, last=True):
        kind = step.kind
        if kind is StepKind.WAIT:
            self._wait(step.seconds, state, target, guarded=True, final=last)
            return
        state.phase = "send"
        if kind in _DOWNS:
            holds.claim(step.code)  # avant l'envoi : un envoi incertain reste à relâcher
            state.attempted, state.emitted = step.code, True
            self._send(step, True)
        elif kind in _UPS:
            state.emitted = True
            self._send(step, False)
            holds.clear(step.code)
        elif kind is StepKind.MOVE_REL:
            state.emitted = True
            self.desktop.move(step.dx, step.dy)
            self._wait(step.seconds, state, target)
        else:  # MOVE_TO
            state.emitted = True
            # La garde de la boucle précède ce déplacement et celle de l'étape suivante le suit : pas de doublon.
            options = {"guard_before": False, "guard_after": last}
            if step.seconds:  # stabilisation propre au plan (lots E8.2) ; sinon celle par défaut du contrôleur (50 ms)
                options["settle"] = step.seconds
            self.desktop.point(target, *step.point, **options)

    def _send(self, step, pressed):
        if step.kind in (StepKind.BUTTON_DOWN, StepKind.BUTTON_UP):
            self.desktop.button_code(step.code, pressed)
        else:
            self.desktop.key_code(step.code, pressed)

    @staticmethod
    def _abort(failure, errors, state, ended_at, released):
        extra = {"emitted": state.emitted, "completed": state.completed, "ended_at": ended_at,
                 "released": released, "release_errors": errors}
        if failure is None:
            return InputAborted("release_failed", "Relâchement incomplet : " + "; ".join(errors), **extra)
        message = str(failure) or type(failure).__name__
        if errors:
            message += " | relâchement incomplet : " + "; ".join(errors)
        if isinstance(failure, Stopped) or (isinstance(failure, ControlError) and message.startswith(STOP_PREFIX)):
            return InputStopped("stopped", message, **extra)
        if isinstance(failure, InputRefused):
            code = failure.code
        elif isinstance(failure, ControlError):
            code = {"focus": "focus_failed", "guard": "focus_lost", "send": "send_failed"}.get(state.phase, "error")
        elif isinstance(failure, FocusLost):  # une remontée après coupure n'est permise que focus gardé
            code = "focus_lost"
        elif isinstance(failure, Uncertain):
            code = "observation_failed"
        else:
            code = "error"
        return InputAborted(code, message, **extra)


class _PlaceTracker(ScreenTracker):
    """Lecture réduite de la pose (docs/monde-poser.md, QP2b) : comme ``ScreenTracker``, mais la bande comprend aussi
    les lignes de propriétés d'état du bloc visé (``track_layout(..., target_state=True)``), pour connaître la forme
    réelle d'un appui de forme partielle. Les autres suivis (marche, visée) gardent leur bande inchangée."""

    def calibrate(self):
        observer = self.observer
        profile, config = observer.profile, observer.config
        if not profile.gui_scale.ok:
            raise Uncertain("Lecture réduite impossible : échelle d'interface non validée.")
        captured = observer.source.grab()
        size = (captured.frame.width, captured.frame.height)
        if tuple(profile.resolution) != size:
            raise Uncertain("Lecture réduite impossible : profil calculé pour une autre taille de fenêtre.")
        scale = profile.gui_scale.value
        reader = f3_reader(config.font, scale, style=config.f3_style)
        scan = scan_f3(captured.frame, reader, config.f3_geometry, captured.captured_at)
        self.layout = track_layout(scan.texts, size, scale, fmt=config.f3_format, geometry=config.f3_geometry,
                                   target_state=True)
        self.reader = reader
        self.calibrations += 1
        return self.layout


# ---------------------------------------------------------------------------------------------------
# ScreenControl
# ---------------------------------------------------------------------------------------------------

class ScreenControl:
    """Backend d'``Engine`` : lit par un observateur écran et exécute des plans d'entrées sous garde.

    ``observer`` : ``ScreenObserver`` (ou ``ScreenAdapter``) ; ``inputs`` : ``ScreenInputs`` ; ``qualified`` : noms
    des actions que ce backend peut exécuter (vide dans ce lot : aucune capacité n'est offerte) ; ``planner`` :
    ``(action, observation) -> InputPlan`` ; ``settle`` : s de stabilisation générale ; ``open_settle`` : délai
    minimal propre à la preuve d'ouverture (à qualifier), compté depuis la fin de l'entrée."""

    qualification = "screen_operator_trial"

    def __init__(self, observer, inputs, *, qualified=(), planner=None, limits=DEFAULT_LIMITS, settle=0.0,
                 fixed=DEFAULT_FIXED_KEYS, policy=None, max_rereads=MAX_REREADS, reread_delay=REREAD_DELAY,
                 aim=None, aim_limits=DEFAULT_AIM_LIMITS, aim_path=None, look_settle=LOOK_SETTLE, prime_mouse=False,
                 open_settle=OPEN_SETTLE, hover_budget=None, internal=(), recipe_book=None, instance_dir=None,
                 breaking=None, drop_check=None, break_times=None, tags=None, break_limits=DEFAULT_BREAK_LIMITS,
                 drop_knowledge=None, fighting=None):
        if (not isinstance(inputs, ScreenInputs) or hover_budget is not None
                and (type(hover_budget) is not int or hover_budget < 0)
                or not hasattr(observer, "observe") or settle < 0
                or type(open_settle) not in (int, float) or not 0 <= open_settle <= MAX_OPEN_SETTLE
                or type(max_rereads) is not int or max_rereads < 1 or reread_delay < 0):
            raise Uncertain("ScreenControl : observateur, entrées et stabilisation valides requis.")
        # Cassage d'un bloc (docs/monde-casser.md) : ``break_block`` n'est exécutable que si la session l'autorise
        # (``breaking`` : ``BreakPermissions``, clé ``breaking`` de la configuration) ; sans elle, rien ne change.
        qualified = {*qualified, "break_block"} if breaking is not None else set(qualified) - {"break_block"}
        self.observer, self.inputs, self.qualified = observer, inputs, frozenset(qualified)
        # E8.5 lot 1 : capacités internes exécutables (``INTERNAL_QUALIFIED``) et livre de recettes de la session
        # (appelable sans argument, lu à la première utilisation ; même source que ``screen-session``).
        self.internal = frozenset(internal)
        self.recipe_book = recipe_book
        self.instance_dir = instance_dir  # ``screen.instance_dir`` : ``saves/`` (heure exacte)
        self._book = None
        self.limits, self.settle = limits, settle
        self.fixed, self.policy = fixed, policy
        # Sans planificateur fourni : ``open``, ``close`` et ``look`` selon le profil courant du client (E6.4) ; seules
        # les actions de ``qualified`` s'exécutent.
        self.planner = planner if planner is not None else make_planner(
            lambda: self.observer.profile, fixed=fixed, limits=limits)
        self.max_rereads, self.reread_delay = max_rereads, reread_delay
        self.maintenance = MaintenanceState()
        self.last_input = None
        self.journal = deque(maxlen=JOURNAL_MAX)  # entretien : décisions, entrées et vérifications (en mémoire)
        self.suspended = None  # motif ``action:code`` tant que l'entretien est suspendu
        self._park, self._checks, self._count = None, {}, 0
        self._lock = None
        self.aim, self.aim_limits, self.aim_path, self.look_settle = aim, aim_limits, aim_path, look_settle
        self.open_settle = open_settle
        # Amorce de la souris (10.103, constaté en direct) : après la fermeture d'un écran (inventaire, chat) ou au
        # début de la session, le client ignore le premier mouvement relatif (ou le fausse). ``prime_mouse`` : avant le
        # premier regard qui suit, un mouvement d'un count sans preuve attendue, puis une relecture de F3 sert de
        # départ. Une rotation de caméra ne modifie pas le monde : l'amorce ne duplique aucun effet.
        self.prime_mouse = prime_mouse
        self._mouse_primed_seq = None  # numéro de lecture après lequel la souris est amorcée (None : jamais)
        self._open_ended_at = None  # entrée d'ouverture émise, première rafale de preuve encore attendue
        self._open_label = "open"  # ``open`` ou ``sleep`` : l'action dont la preuve est attendue
        self.last_click = None  # ``ClickRecord`` du dernier clic émis
        self.last_look = None  # ``LookResult`` du dernier regard
        self.stack_pending = None  # ``StackPending`` : clic de case émis dont l'effet n'est pas encore prouvé
        self.carried = None  # ``(objet ou None, quantité)`` de la dernière pile prise et prouvée, jusqu'à sa pose
        self.last_stack = None  # ``StackResult`` de la dernière prise ou pose
        self.batch_pending = None  # ``screen_batch.BatchPending`` : lot de clics (E8.2) émis, effet non encore prouvé
        self.last_batch = None  # ``BatchResult`` du dernier lot (prise partielle ou fabrication)
        self.stacks = StackKnowledge()  # tailles de pile apprises par l'observation du jeu (processus, E8.5)
        self.smelt_job = None  # ``smelting.SmeltJob`` : cuisson en cours (E8.3), mémorisée dans la session seulement
        self.auto_park = False  # stationnement d'entretien avant la lecture d'un coffre ouvert (observe_idle)
        self.trace_dir = None  # dossier ignoré des PNG d'un refus de stationnement ; aucun par défaut
        # Survol d'identification (ID4) : budget d'apprentissage par mission, empreintes déjà tentées, dernier survol,
        # quantités pertinentes pour la sous-mission en cours (``None`` : aucun apprentissage automatique).
        # Budget : ``hover_budget`` explicite, sinon ``screen.identity.max_hover_per_mission`` (12 par défaut).
        self.hover_budget = self.hover_left = (self.identity_config.max_hover_per_mission if hover_budget is None
                                               else hover_budget)
        self.hover_attempted = set()
        self.last_hover = None
        self.last_refusal_detail = ""
        self.learn_quantities = None
        # Déplacement (N2) : carte du terrain de la session, suivi par lecture réduite, dernier tronçon.
        self.terrain = TerrainMap()
        self.walk_calibration = DEFAULT_CALIBRATION
        self._tracker = None
        self.last_walk, self.last_sweep = None, None
        # Balayage sur place (lot B) : dernier balayage et fluides visés lus (``{case: {"id", "scan"}}``, session
        # seulement : la carte du terrain ne porte pas de fluide).
        self.last_scan = None
        self.leaf_distances = {}  # feuille -> (``distance`` lue, instant) : ``runtime.screen_survey``
        self._surveyor = self._quick_reading = None
        self.fluid_hits = {}
        # Nage (docs/eau-et-bateaux.md, A2) : fluides vus et cases d'entrée de la session (jamais enregistrés), zone
        # donnée par ``Engine``, dernier compte rendu et sa position de preuve. ``swim_reader`` : lecteur de test.
        self.fluids, self.entry_banks, self.zone = FluidMap(), (), None
        self.session_config = None  # configuration donnée par ``Engine`` (D4)
        self.swim_limits, self.swim_reader = DEFAULT_SWIM_LIMITS, None
        self.water_settings = DEFAULT_WATER  # clé ``water`` de la session (A3 : durée maximale d'une plongée)
        self.last_swim = self.swim_final = None
        # Bateau (A5) : bateau posé et prouvé par la session, dernière demande et son compte rendu.
        self.boat = self.boater = self.last_boat = None
        self.boat_menu = None  # C4 : place du joueur à l'ouverture du coffre du bateau, tant que ce menu est le sien
        self.boat_limits, self.sail_limits = DEFAULT_BOAT_LIMITS, DEFAULT_SAIL_LIMITS
        # Feu et lave (B2) : dernier contact prouvé, compte rendu et position de preuve d'``escape_fire``,
        # dernière réaction sans issue (``screen_fire.GivenUp``).
        self.fire_memory, self.last_fire, self.fire_final, self.fire_given_up = FireMemory(), None, None, None
        # Seau (C1) : dernière demande et son compte rendu.
        self.bucketer = self.last_bucket = None
        self.bucket_limits = DEFAULT_BUCKET_LIMITS
        self.scans = 0
        # Poser un bloc (docs/monde-poser.md) : permission ``placing`` de la session (``None`` : capacité non offerte),
        # constantes « à qualifier » et dernier résultat prouvé.
        self.placing = None
        self.place_settings = PlaceSettings()
        self.last_place = None
        self._held_seen = {}  # objet tenu lu par numéro de lecture (preuve de la pose en réconciliation)
        self._place_held_before = None  # (cible, objet, Held) de la dernière pose émise (réconciliation)
        self.last_hotbar = None  # ``{"slot", "previous", "ended_at"}`` du dernier choix de case (lot C)
        self.hotbar_settle = HOTBAR_SETTLE
        self.breaking = breaking  # ``BreakPermissions`` ou ``None`` (lu par ``Engine.permits``)
        self.break_limits = break_limits
        self.break_times = break_times if break_times is not None else BreakTimes()
        self.drop_knowledge = drop_knowledge if drop_knowledge is not None else DropKnowledge()
        # bloc cassé -> {"key", "block"} : relie le gain prouvé d'un ramassage à (bloc, objet tenu)
        self.break_contexts = {}
        self._drop_check = drop_check  # ``(bloc, objet tenu) -> bool | None`` ; défaut : tags des jars du client
        self._drop_learned = False  # dernière conclusion de ``_drop`` tirée de l'appris (jamais bloquante)
        self._tags_value = None
        self.tag_source = tags  # source unique des tags (cassage, barre rapide) : appelable sans argument rendant des
        # ``BlockTags`` ; ``None`` : jars du client (``tag_files.cached``)
        # Cases posées et prouvées par ``pillar_up`` (seules cassables sous le joueur) ; dernier pas de pilier prouvé.
        self.pillar, self.last_pillar = {}, None
        self.turn_held = False  # ce regard peut partir « Attaquer » encore tenu (arbre seulement, ``_held_turn``)
        self.next_aim = None  # bloc à viser dès le cassage prouvé (``harvest``, voir ``_break_turn``)
        self._turn_reading = None  # lecture réduite qui a prouvé le cassage avant de tourner (``_break_track``)
        self.break_turned = False  # le dernier ``break_block`` a tourné la vue après sa preuve (``Engine.confirm``)
        self.proven_menu = None  # (lecture, vue) du menu après une prise partielle prouvée (``run_split``)
        self.last_inventory = None  # dernière ``PlayerReading`` complète valide (référence d'une série de ramassages)
        self.last_break = None  # ``BreakResult`` du dernier appui (``None`` : aucun, ou refus avant toute entrée)
        self.reverted_blocks = set()  # blocs revus après un cassage vu : plus aucune relance dans la session (C7)
        # Objet tenu (lot D) : dernier ``hold_item`` (``{"slot", "item", "ended_at", "proven"}``), source des tags
        # (appelable sans argument ; par défaut ``tag_files.cached`` sur ``instance_dir``, comme les recettes) et
        # acceptation de la main vide pour un bloc sans outil adapté (non exposée par les paramètres de la capacité).
        self.last_hold = None
        # Main vide pour un bloc sans outil (QB3, décision du 2026-12-18) : active par défaut ; ``plan_hold`` ne
        # l'accepte que si le bloc donne son objet à main nue d'après les tags et n'est pas incassable.
        self.hold_allow_empty_hand = True
        self.last_place_report = None  # compte rendu additif ``place`` de la dernière pose (posée ou échec prouvé)
        # Survie (docs/monde-survie.md, lot B) : permission ``fighting`` (``None`` : ``attack_entity`` non offert),
        # durée du repas (à qualifier), derniers résultats et lecture d'avant le repas (preuve en réconciliation).
        self.fighting = fighting
        self.eat_seconds = EAT_SECONDS
        self.last_eat = None  # ``EatResult`` du dernier repas
        self.last_attack = None  # ``AttackResult`` du dernier clic d'attaque
        self.last_fight = None  # ``FightResult`` du dernier combat enchaîné (lot C)
        self.fight_interval = None  # s de recharge imposée ; ``None`` : ``combat.hit_interval`` selon l'arme tenue
        self._eat_before = None  # ``(objet, constantes, objet tenu)`` lus avant le dernier maintien de key.use
        self.last_fish = None  # compte rendu du dernier lancer (C3)
        # Effets (D1) : durées et icônes prouvées, sprites du client (lus au premier besoin), dernière potion.
        self.effects, self.effect_icons, self.last_potion = EffectBook(), None, None
        # Combat immergé (D8) : ce que l'appelant offre pour le prochain ; ``sight_reader`` : lecteur de test.
        self.immersed_offer, self.sight_reader = ImmersedOffer(), None
        # Cassage ralenti (D8) : durées mesurées sous l'eau, pour la session seulement ; état du dernier cassage.
        self.wet_breaks, self._slow = BreakTimes(self.break_times.limits), Slowness()
        self.press_bound = None  # s : borne d'appui d'une étape de trajet immergé (D5) ; ``None`` : aucune en plus

    # -- cycle de vie ------------------------------------------------------------------------------------

    def start(self):
        """Prend le verrou d'entrées unique de la session et démarre le moniteur de relâchement."""
        desktop, monitor = self.inputs.desktop, self.inputs.monitor
        if self._lock is None and hasattr(desktop, "lock"):
            self._lock = desktop.lock()
        try:
            if monitor is not None and hasattr(monitor, "start"):
                monitor.start()
        except BaseException:
            self._unlock()
            raise
        return self

    def close(self):
        monitor = self.inputs.monitor
        try:
            if monitor is not None and hasattr(monitor, "close"):
                monitor.close()
        finally:
            self._unlock()

    def _unlock(self):
        lock, self._lock = self._lock, None
        if lock is not None:
            self.inputs.desktop.unlock(lock)

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()

    # -- contrat de backend de ``Engine`` ----------------------------------------------------------------

    @property
    def capabilities(self):
        """Capacités offertes par la dernière lecture **et** qualifiées pour l'exécution. ``break_block`` (si la session
        l'autorise) est offerte comme ``walk`` : champs de la vue de jeu lus, et de plus le bloc visé lu."""
        offered = self.observer.capabilities
        names = [name for name in offered if name in self.qualified and name != "break_block"]
        if "break_block" in self.qualified and self._break_offered(offered):
            names.append("break_block")
        return tuple(names)

    def _break_offered(self, offered):
        """Vue de jeu prouvée par la dernière lecture complète, champs de la vue de jeu offerts (``look`` : position,
        angles, dimension, immobilité) et bloc visé lu."""
        read = self.observer.last_read
        interface = None if read is None else read.observation.interface
        f3 = None if read is None else getattr(read, "f3", None)
        return ("look" in offered and interface is not None and interface.ok and interface.value is Interface.WORLD
                and f3 is not None and f3.target_block.ok)

    @property
    def internal_capabilities(self):
        """Capacités internes offertes : qualifiées pour cette session et un menu lu (``close`` offert par la dernière
        lecture : menu reconnu, curseur lu). Lues par ``Engine.permits(..., internal=True)``."""
        offered = self.observer.capabilities
        return tuple(name for name in INTERNAL_QUALIFIED if name in self.internal
                     and (self._hotbar_offered() if name in ("select_hotbar", "hold_item", "eat")
                          else self._attack_offered() if name in ("attack_entity", "fight_entity")
                          else fish_offered(self) if name in FISH_CAPABILITIES
                          else self._hotbar_offered() if name in POTION_CAPABILITIES
                          else "walk" in offered and self.placing is not None and self.breaking is not None
                          if name in PILLAR_CAPABILITIES
                          else "walk" in offered if name in WALK_CAPABILITIES + SCAN_CAPABILITIES
                          else self._swim_offered()
                          if name in WATER_CAPABILITIES + BOAT_CAPABILITIES + SAIL_CAPABILITIES + RIDER_CAPABILITIES
                          else self._swim_offered() if name in FIRE_CAPABILITIES  # immobilité non exigée non plus
                          else self._swim_offered() if name == CHEST_CAPABILITIES[0]  # le transfert : menu lu
                          else self._swim_offered() if name in BUCKET_CAPABILITIES  # exigée à la demande (C1)
                          else "look" in offered if name == "inspect_block" else "close" in offered))

    def _swim_offered(self):
        """Nage : vue de jeu prouvée par la dernière lecture et zone de la session connue. L'immobilité, qui retire la
        marche, n'est pas exigée."""
        read = self.observer.last_read
        interface = None if read is None else read.observation.interface
        return (self.zone is not None and interface is not None and interface.ok
                and interface.value is Interface.WORLD)

    def attach_zone(self, zone):
        """Zone de la session, donnée par ``Engine`` : surveillée à chaque lecture pendant la nage."""
        self.zone = zone

    def attach_config(self, config):
        """Configuration de la session, donnée par ``Engine`` : règles d'un coffre ouvert pendant un trajet immergé
        (``screen_wreck``), les mêmes que celles du moteur."""
        self.session_config = config

    def fights_in_water(self, state):
        """Un ``fight_entity`` demandé sur ``state`` se mène-t-il dans l'eau (D2) ? Lu par ``Engine`` au plan."""
        return fights_in_water(self, state.reading)

    def offer_immersed(self, out_at=None, retreat=None):
        """Avant un ``fight_entity`` avec ``immersed`` (D8) : dernière preuve d'air et retraite de l'appelant, pour ce
        combat seulement (``immersed_combat.ImmersedOffer``)."""
        self.immersed_offer = ImmersedOffer(out_at, retreat)

    def swim_report(self):
        """Champ additif ``swim`` : compte rendu de la dernière demande de nage, ``in_water`` compris."""
        return self.last_swim

    def boat_report(self):
        """Champ additif ``boat`` : compte rendu de la dernière demande de bateau, bateau de la session compris."""
        return boat_report(self)

    def bucket_report(self):
        """Champ additif ``bucket`` : compte rendu de la dernière demande de seau."""
        return self.last_bucket

    def fire_alert(self, state, name=None):
        """Cause prouvée qui donne à ``escape_fire`` la priorité sur l'action ``name`` (``lava`` ou ``fire``), lue par
        ``Engine`` avant toute autre action ; ``None`` sinon."""
        return fire_alert(self, state.reading, name)

    def fire_douses(self, state, name, args):
        """Demande que ``fire_first`` laisse passer parce qu'elle sert à éteindre le joueur au seau (C2)."""
        return fire_douses(self, state.reading, name, args)

    def fire_report(self):
        """Champ additif ``fire`` : compte rendu de la dernière réaction au feu ou à la lave."""
        return self.last_fire

    def _hotbar_offered(self):
        """``select_hotbar`` n'est offerte qu'en vue de jeu prouvée avec la case choisie lue (jamais sous un menu)."""
        read = self.observer.last_read
        interface = None if read is None else read.observation.interface
        hud = None if read is None else getattr(read, "hud", None)
        return (interface is not None and interface.ok and interface.value is Interface.WORLD
                and hud is not None and hud.selected.ok)

    def capability_limits(self, name):
        limits = dict(self.observer.capability_limits(name))
        limits["execution"] = ("ScreenControl : plans d'entrées du profil (ouverture et fermeture du coffre, regard) "
                               "et clic gardé de case (prise, pose, Maj + clic) ; actions qualifiées de la session "
                               "seulement")
        limits["executable"] = name in self.qualified
        limits.update(action_limits(name))
        if name == "break_block":
            limits.update(self.break_limit_summary())
        if name == "place_block":
            permission = self.placing
            limits["placing"] = None if permission is None else {
                "blocks": sorted(permission.blocks), "area": permission.area, "radius": permission.radius,
                "supports": sorted(permission.supports)}
            limits["place_limits"] = (
                "Appui plein voisin de la cible (ou bloc interactif admis, accroupi : Sneak du profil tenue pendant "
                "l'impulsion), face prouvée par le regard ; une seule impulsion « utiliser » ; orientation non "
                "choisie ; fluide et entités non détectés (effet absent ou fluide remplacé) ; bloc à gravité "
                "seulement sur la face du dessus ; effet absent prouvé = échec rendu (place_absent), effet incertain "
                "= attente, aucune seconde pose sans relecture.")
        return limits

    def observe(self):
        """Lecture rendue au moteur, inchangée : seul point de sortie, pour que ``watch_fire`` (B5) les voie toutes.
        L'eau où se trouve l'œil y est retenue (``note_eye_fluid``)."""
        state = self._observe()
        note_eye_fluid(self)
        return watch_fire(self, state)

    def _observe(self):
        if self._open_ended_at is None:
            return self.observer.observe()
        ended_at = self._open_ended_at
        not_before = ended_at + self.open_settle + NOT_BEFORE_MARGIN
        previous = self.observer.last_read
        try:
            return self.observer.observe(not_before=not_before)
        finally:
            read = self.observer.last_read
            if read is not None and read is not previous:
                self._open_ended_at = None
                first = read.observation.captured_at
                self._journal("verification", self._open_label, "first_proof_burst",
                              f"Délai avant la première trame : {first - ended_at:.3f} s ; "
                              f"stabilisation demandée (à qualifier) : {self.open_settle:.3f} s.",
                              at=first, read_seq=read.observation.seq)

    def proof_after(self):
        """Lecture de confirmation sans nouvelle capture : la dernière lecture complète, si elle a été prise après la
        fin du dernier plan ou maintien d'entrées et il y a au plus ``REUSE_AGE`` s (``Engine._observe_after``) ;
        ``None`` sinon, ou après une ouverture (stabilisation exigée), ou si les horloges diffèrent."""
        since = getattr(self.inputs, "last_input_end", None)
        observe_since = getattr(self.observer, "observe_since", None)
        if (since is None or observe_since is None or self._open_ended_at is not None
                or getattr(self.observer, "clock", None) is not self.inputs.clock):
            return None
        return watch_fire(self, observe_since(since, REUSE_AGE))

    def _look_proof(self):
        """``proof_after`` ou ``None`` si cette lecture n'est pas utilisable par le moteur (une lecture neuve suit)."""
        try:
            return self.proof_after()
        except Stopped:
            raise
        except Uncertain:
            return None

    def _fresh_report(self):
        """Dernière lecture complète prise après la dernière entrée et il y a au plus ``REUSE_AGE`` s : départ d'un
        regard sans nouvelle capture ; ``None`` sinon, hors vue de jeu ou avec un effet en attente."""
        report_since = getattr(self.observer, "report_since", None)
        if (report_since is None or self._open_ended_at is not None
                or getattr(self.observer, "clock", None) is not self.inputs.clock):
            return None
        read = report_since(getattr(self.inputs, "last_input_end", None), REUSE_AGE)
        return read if self._game_view(read) else None

    def observe_idle(self):
        """Lecture de ``Engine.observe`` sans effet en attente. Avec ``auto_park`` (désactivé par défaut ; activé par
        ``json``/``mcp --screen``, où aucun opérateur n'appelle l'entretien), un menu de coffre lu ouvert dont des cases
        sont cachées sous le curseur déclenche **un** stationnement d'entretien gardé et prouvé (``maintain_once``),
        puis une seconde lecture. Jamais en vue de jeu (un déplacement y tournerait la caméra), jamais suspendu ni
        avec un clic de case sans preuve. Journalisé."""
        try:
            state, error = self.observe(), None
        except Uncertain as failure:
            state, error = None, failure
        if not self._parking_wanted(self.observer.last_read):
            if error is None and self._learning_wanted(self.observer.last_read):
                report = self.learn_by_hover(self.learn_quantities)
                if report.attempts:  # la lecture d'avant les survols est périmée : lecture neuve pour le moteur
                    return self.observe()
            if error is not None:
                raise error
            return state
        self._journal("decision", "park", "auto_park_before_read",
                      "Menu de coffre lu avec des cases sous le curseur : stationnement avant la lecture.")
        self.maintain_once(only="park")
        return self.observe()

    def _parking_wanted(self, read):
        return (self.auto_park and read is not None and read.needs_parking and read.parking_point is not None
                and read.observation.interface.ok and read.observation.interface.value is Interface.CHEST
                and self.suspended is None and self.stack_pending is None)

    def observe_parked(self):
        return watch_fire(self, self.observer.observe_parked())

    def observe_report(self, park=None):
        return self.observer.observe_report(park)

    def context(self):
        return self.observer.context()

    def observation_context(self):
        """``context.observation`` de l'observateur, plus la clé additive ``execution`` (protocole v1) : pour chaque
        capacité du catalogue, si ce backend l'exécute, avec quel niveau de qualification, et l'état d'attente."""
        context = dict(self.observer.observation_context())
        offered = set(self.capabilities)
        if "break_block" in offered and "available" in context and "break_block" not in context["available"]:
            context["available"] = [*context["available"], "break_block"]
        capabilities = {}
        for name in RULES:
            if name == "break_block" and self.breaking is None:
                continue  # option de session : absente du contexte sans la clé ``breaking``
            executable = name in self.qualified
            entry = {"executable": executable, "offered": name in offered, "backend": "screen"}
            if executable:
                level, reference, detail = EXECUTION_QUALIFICATION.get(
                    name, ("simulation", None, "Qualification en direct non consignée."))
                entry["level"] = level
                if reference is not None:
                    entry["reference"] = reference
                entry["detail"] = detail
            else:
                entry.update(level="none", detail=NOT_EXECUTABLE)
            capabilities[name] = entry
        context["execution"] = {"backend": "screen", "qualification": self.qualification,
                                "suspended": self.suspended, "stack_pending": self.stack_pending is not None,
                                "capabilities": capabilities}
        return context

    def guard(self):
        self.observer.guard()

    def validate(self, action, before):
        """Refuse avant toute entrée une action sans plan qualifié ou dont le plan sort des bornes. Le
        ``transfer_exact`` du catalogue n'a pas de plan fixé d'avance : sa case source vient de l'observation."""
        if getattr(action, "label", None) in FIRE_CAPABILITIES:
            return  # prioritaire (B2) : aucun effet en attente ne retient la fuite ; ``run_fire`` porte ses refus
        if self.stack_pending is not None:  # un clic de case reste sans preuve : aucune autre entrée (jamais de renvoi)
            raise InputRefused("pending", "Un clic de case reste sans preuve : réconcilier d'abord, aucune entrée.")
        if getattr(action, "label", None) == "break_block":
            self._break_request(action)  # refus avant toute entrée ; les lectures et contrôles suivent à l'appui
            return
        if getattr(action, "label", None) == "inspect_block":
            self._inspect_request(action, before)
            return
        if getattr(action, "label", None) in INTERNAL_QUALIFIED:
            self._internal_request(action)  # refus avant toute entrée ; la lecture complète du lot refuse le reste
            return
        if getattr(action, "label", None) == "target":
            self._target_request(action, before)
            return
        if getattr(action, "label", None) == "place_block":
            self._place_request(action, before)
            return
        if getattr(action, "label", None) == "transfer_exact":
            self._transfer_source(action, before)
            return
        self._plan(action, before)

    def execute(self, action, before):
        """Exécute le plan de ``action`` ; lève ``InputAborted`` (``InputStopped`` pour F8) après relâchement.

        ``transfer_exact`` (E6.5) : Maj + clic gardé de la pile entière (``transfer_slot``), prouvé par relecture. Un
        refus sans entrée lève ``InputRefused`` (le moteur rend ``refused``) ; une entrée émise dont l'effet n'est pas
        prouvé lève ``Uncertain`` (effet en attente, jamais de renvoi)."""
        if getattr(action, "label", None) not in INVENTORY_NEUTRAL:
            self.last_inventory = None  # l'inventaire peut changer : la référence d'une série de ramassages tombe
        note_action(self, getattr(action, "label", None))
        if getattr(action, "label", None) in CHEST_CAPABILITIES:
            self._internal_request(action)
            run_chest(self, action, before)
            return
        if getattr(action, "label", None) == "walk_segment":
            self._walk(action, before)
            return
        if getattr(action, "label", None) == "break_block":
            self._break(action, before)
            return
        if getattr(action, "label", None) == "select_hotbar":
            self._select_hotbar(action, before)
            return
        if getattr(action, "label", None) == "hold_item":
            self._hold_item(action, before)
            return
        if getattr(action, "label", None) == "inspect_block":
            self._inspect_block(action, before)
            return
        if getattr(action, "label", None) == "step_segment":
            self._step(action, before)
            return
        if getattr(action, "label", None) == "eat":
            self._eat(action, before)
            return
        if getattr(action, "label", None) == "fish_once":
            run_fish(self, action, before)
            return
        if getattr(action, "label", None) in POTION_CAPABILITIES:
            from runtime.screen_potion import run_potion  # import tardif : ce module importe celui-ci

            run_potion(self, action, before)
            return
        if getattr(action, "label", None) == "attack_entity":
            self._attack(action, before)
            return
        if getattr(action, "label", None) == "fight_entity":
            if action.kind in WATER_FIGHT.values():  # joueur dans une eau vue (D2)
                run = run_immersed_fight if action.kind == WATER_FIGHT["immersed"] else run_water_fight  # D8 ou D2
                run(self, action, before)
                return
            refuse_unseen_water(self, before)
            self._fight(action, before)
            return
        if getattr(action, "label", None) == "scan_area":
            self._scan_area(action, before)
            return
        if getattr(action, "label", None) in RAPIDS_CAPABILITIES:
            self._internal_request(action)
            run_rapids(self, action, before)
            return
        if getattr(action, "label", None) in CAVE_CAPABILITIES:
            self._internal_request(action)
            run_cave(self, action, before)
            return
        if getattr(action, "label", None) in BREATH_CAPABILITIES:
            self._internal_request(action)
            run_breath_trip(self, action, before)
            return
        if getattr(action, "label", None) in MONUMENT_CAPABILITIES:
            self._internal_request(action)
            run_monument(self, action, before)
            return
        if getattr(action, "label", None) in WRECK_CAPABILITIES:
            self._internal_request(action)
            run_loot(self, action, before)
            return
        if getattr(action, "label", None) in FIRE_CAPABILITIES:
            run_fire(self, before)
            return
        if getattr(action, "label", None) in SWIM_CAPABILITIES:
            self._internal_request(action)
            (run_dive if action.label == "dive_to" else run_swim)(self, action, before)
            return
        if getattr(action, "label", None) in BOAT_CAPABILITIES:
            self._internal_request(action)
            run_boat(self, action, before)
            return
        if getattr(action, "label", None) in RIDER_CAPABILITIES:
            self._internal_request(action)
            run_rider(self, action, before)
            return
        if getattr(action, "label", None) in BUCKET_CAPABILITIES:
            self._internal_request(action)
            run_bucket(self, action, before)
            return
        if getattr(action, "label", None) in SAIL_CAPABILITIES:
            self._internal_request(action)
            run_sail(self, action, before)
            return
        if getattr(action, "label", None) in PILLAR_CAPABILITIES:
            self._internal_request(action)
            if self.stack_pending is not None or self.placing is None or self.breaking is None:
                raise InputRefused("not_permitted", "not_permitted : pilier sans permission ou effet en attente.")
            (pillar_up if action.label == "pillar_up" else pillar_down)(self, action, before)
            return
        if getattr(action, "label", None) in INTERNAL_QUALIFIED:
            self._execute_internal(action)
            return
        if getattr(action, "label", None) == "target":
            self._aim_block(action, before)
            return
        if getattr(action, "label", None) == "place_block":
            self._place_block(action, before)
            return
        if getattr(action, "label", None) == "transfer_exact":
            result = self._stack("transfer_exact", self._transfer_source(action, before), catalogue=(action, before))
            if result.status == "done":
                return
            if result.status == "refused":
                detail = f" {self.last_refusal_detail}" if self.last_refusal_detail else ""
                raise InputRefused(result.reason, f"Transfert refusé avant tout clic : {result.reason}.{detail}")
            raise Uncertain(f"Transfert non prouvé ({result.status} : {result.reason}) : relire sans renvoyer.")
        plan = self._plan(action, before)
        try:
            self.last_input = self.inputs.run(plan)
        except InputAborted as error:
            if action.label in ("open", "sleep") and error.emitted:
                self._track_open(error.ended_at, action.label)
            raise
        if action.label in ("open", "sleep"):
            self._track_open(self.last_input.ended_at, action.label)
        self._settle()

    # -- visée d'un bloc déclaré (E8.5 lot 3) ------------------------------------------------------------

    def _target_request(self, action, before):
        """Refus avant toute entrée de ``target`` : capacité non qualifiée, entretien suspendu ou lot en attente,
        bloc ou type absents, tangage hors de la butée, réglages de souris inconnus."""
        if "target" not in self.qualified:
            raise InputRefused("not_qualified", "Aucune exécution qualifiée pour target (ScreenControl).")
        if self.suspended is not None or self.batch_pending is not None:
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        if action.target is None or action.kind is None:
            raise InputRefused("invalid_plan", "Visée sans bloc déclaré ni type attendu.")
        angles = reachable_angles if action.kind == "breakable" else aim_angles
        _, pitch = angles(before.reading.position, action.target, before.reading.yaw)
        if abs(pitch) > PITCH_LIMIT:
            raise TargetRefused("pitch_limit", f"Le bloc est trop près de la verticale du regard ({pitch:.1f}°).")
        self.calibration()  # réglages de souris inconnus : InputRefused, avant toute entrée

    def _aim_block(self, action, before):
        """Tourne la vue vers le centre du bloc déclaré par ``look_by`` (même circuit : calibration, bornes, garde,
        relâchement) en un seul mouvement continu (demi-tour au plus) ; ``aim_at_block`` relit F3 après la rotation et
        corrige au plus ``TARGET_ADJUSTMENTS`` fois. Le moteur
        prouve ensuite l'effet par une observation distincte (``verify_observed``)."""
        self._target_request(action, before)
        limits = self.aim_limits
        # Bloc cassable (docs/monde-recolter.md) : aucun type de station à vérifier ; ``break_block`` vérifiera
        # l'identifiant lu par F3. La copie rendue à ``aim_at_block`` porte le type attendu, l'observation du moteur
        # n'est pas modifiée.
        breakable = action.kind == "breakable"

        def look_to(yaw, pitch):
            tracker = self._quick_tracker() if breakable else None
            if tracker is None:
                return self.look_by(to=(yaw, pitch))
            self._quick_reading = None
            look = self.look_by(to=(yaw, pitch), start=self._fresh_report(), quick=tracker)
            if look.status == "aligned":
                self._adopt(self._quick_reading)
            return look

        def journal(code, detail):
            self._journal("decision", "target", code, detail)
        seen = []

        def observe():
            # La lecture complète qui a prouvé la rotation montre aussi le bloc visé : une seule fois, puis relecture.
            state = None if seen else self._look_proof()
            seen.append(self._observe_target() if state is None else state)
            return replace(seen[-1], target_type=action.kind) if breakable else seen[-1]
        try:
            aimed = aim_at_block(action.target, action.kind, before, observe=observe, look_to=look_to,
                                 tolerance=limits.tolerance, journal=journal)
        except TargetRefused as refusal:
            if refusal.code == "target_obstructed" and seen:
                self._learn_obstruction(seen[-1].reading)
            if breakable:  # le motif stable en tête du message : le but ``harvest`` le lit dans la réponse du moteur
                raise TargetRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
            raise

        self._journal("verification", "target", "aimed",
                      f"Bloc visé relu par F3 après {aimed.impulses} mouvements et {aimed.adjustments} ajustements.")

    def _observe_target(self):
        """Lecture complète après un regard. Quand **seule** la ligne du bloc visé est illisible ou masquée (une bulle
        la recouvre quelques secondes), elle est relue sans aucune entrée, au plus ``TARGET_RETRIES`` fois, comme après
        une action du moteur (``Engine._observe_after``) ; tout autre défaut est levé tel quel."""
        for attempt in range(TARGET_RETRIES + 1):
            try:
                return self.observe()
            except Uncertain as error:
                names = set(getattr(error, "names", None) or ())
                if (not names or not names <= TARGET_FIELDS or attempt >= TARGET_RETRIES
                        or getattr(error, "code", None) not in ("unreadable", "masked")):
                    raise
                self.guard()
                self._pause(TARGET_RETRY_DELAY)

    # -- poser un bloc (docs/monde-poser.md) -------------------------------------------------------------------

    def held_item(self, observation):
        """Objet tenu (``block_place.Held``) de ``observation``, ou ``None`` (inconnu) : main principale de la barre
        rapide (``ScreenRead.hotbar``, docs/monde-barre-rapide.md) de la lecture dont le numéro est le ``tick`` de
        l'observation, en vue de jeu. Une observation plus ancienne rend l'objet déjà lu pour elle (mémoire
        bornée), sinon inconnu."""
        tick = getattr(observation, "tick", None)
        read = self.observer.last_read
        if (read is not None and tick is not None and read.observation.seq == tick
                and observation.reading.screen == "jeu"):
            held = held_from_hotbar(getattr(read, "hotbar", None))
            if held is not None:
                self._held_seen[tick] = held
                while len(self._held_seen) > 32:
                    del self._held_seen[next(iter(self._held_seen))]
            return held
        return self._held_seen.get(tick)

    def _place_request(self, action, before):
        """Refus avant toute entrée de ``place_block`` : capacité non qualifiée, effet en attente, permission absente,
        préconditions statiques (``block_place.check_place``), réglages de souris inconnus."""
        from minecraftia.block_place import check_place

        if "place_block" not in self.qualified:
            raise InputRefused("not_qualified", "Aucune exécution qualifiée pour place_block (ScreenControl).")
        if (self.suspended is not None or self.batch_pending is not None or self.stack_pending is not None):
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        if "key.sneak" in action.keys and (code := self.sneak_refusal()) is not None:  # passage sur la lave (B3)
            raise PlaceRefused(code, f"{code} : la pose au bord de la lave exige « S'accroupir » maintenu.")
        if self.placing is None:
            raise PlaceRefused("placing_not_permitted", "La session n'autorise aucune pose (clé placing absente).")
        check_place(action.target, action.item, before, self.placing, held=self.held_item(before),
                    terrain=self.terrain, settings=self.place_settings, block_tags=self.block_tags)
        self.calibration()

    def _inspect_request(self, action, before):
        """Refus avant toute entrée de ``inspect_block`` : non qualifiée, effet en attente, ``reducedDebugInfo``,
        réglages de souris inconnus (``screen_inspect.check_inspect``)."""
        if "inspect_block" not in self.internal:
            raise InputRefused("not_qualified", "Aucune exécution qualifiée pour inspect_block (ScreenControl).")
        if (self.suspended is not None or self.batch_pending is not None or self.stack_pending is not None):
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        profile = self.observer.profile
        reduced = bool(profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True)
        check_inspect(before, reduced_debug=reduced)
        self.calibration()

    def _inspect_block(self, action, before):
        """Une rotation gardée vers le centre de la case (``look_by``) et une lecture réduite distincte ; le résultat
        est gardé pour le champ additif ``inspect`` (``inspect_report``)."""
        self._inspect_request(action, before)
        self.last_inspect_report = None
        self.last_inspect_report = inspect_block(
            action.target, before, look_to=lambda yaw, pitch: self.look_by(to=(yaw, pitch)), track=self._place_track,
            journal=lambda code, detail: self._journal("decision", "inspect_block", code, detail))
        # Bloc prouvé par la relecture (case visée = case revérifiée, identifiant lu) : il entre dans la carte du
        # terrain comme une sonde, pour que la pose suivante connaisse un appui de forme partielle (QP2b : visée
        # accroupie et visée provisoire d'une trappe, d'un bouton… constaté en 10.103, étape 8).
        found = self.last_inspect_report
        if (isinstance(found, dict) and found.get("status") == "solid" and found.get("seen") == list(action.target)
                and isinstance(found.get("seen_block"), str)):
            self.terrain.observe(tuple(action.target), SOLID, found["seen_block"], time.time(), "probe")

    def inspect_report(self):
        """Issue de la dernière revérification (champ additif ``inspect`` de la réponse), ou ``None``."""
        return getattr(self, "last_inspect_report", None)

    def _place_track(self):
        """Lecture réduite de F3 après une rotation (lignes repérées de nouveau), avec les propriétés d'état du bloc
        visé (``_PlaceTracker``, QP2b) ; une lecture impossible devient un refus ``unreadable`` (avant la pose) ou une
        preuve manquante (après)."""
        tracker = getattr(self, "_place_tracker", None)
        if tracker is None or tracker.observer is not self.observer:
            tracker = self._place_tracker = _PlaceTracker(self.observer)
        tracker.layout = None
        try:
            return tracker.read()
        except Uncertain as error:
            raise PlaceRefused("unreadable", f"Lecture réduite impossible : {error}") from error

    def _place_block(self, action, before):
        """Choix de l'appui, visée de sa face par ``look_by`` (même circuit que ``target``), **une** impulsion de
        ``key.use`` (raccourci effectif du profil, jamais le bouton gauche), preuve par lectures distinctes
        (``block_place.place_block``). ``PlaceRefused`` : aucune pose émise (seule la vue a pu tourner) ;
        ``PlaceUncertain`` : pose émise, effet non prouvé (aucune nouvelle pose)."""
        self._place_request(action, before)
        self.last_place = None
        self.last_place_report = None
        # Objet tenu avant la pose, gardé pour la réconciliation d'un effet incertain : la mémoire par numéro de
        # lecture (``_held_seen``) est bornée et ne survit pas à d'autres lectures ; celle-ci suit l'attente.
        self._place_held_before = (tuple(action.target), action.item, self.held_item(before))

        def press_use(sneak=False):
            # Appui interactif : Sneak (``key.sneak`` du profil) maintenue pendant l'impulsion ; le plan est un seul
            # ``InputPlan`` exécuté par la garde des entrées (focus, délai, arrêt), qui relâche tout, échec compris.
            shown = replace(action, keys=("key.sneak",)) if sneak else action
            self.last_input = self.inputs.run(self._plan(shown, before))

        def journal(code, detail):
            self._journal("decision", "place_block", code, detail)

        try:
            result = place_block((action.target, action.item), before, observe=self.observe, track=self._place_track,
                                 look_to=lambda yaw, pitch: self.look_by(to=(yaw, pitch)), press_use=press_use,
                                 held=self.held_item, terrain=self.terrain, settings=self.place_settings,
                                 permission=self.placing, journal=journal, block_tags=self.block_tags,
                                 sneak_available=self._sneak_available(),
                                 sleep=getattr(self.observer, "sleep", time.sleep),
                                 **({"sneaking": True} if "key.sneak" in action.keys else {}))
        except PlaceAbsent as absent:  # échec prouvé (QP3) : rendu à l'agent local, rien en attente, aucun renvoi ici
            self.last_place_report = {"status": "not_placed", "code": absent.code,
                                      "support": None if absent.support is None else list(absent.support),
                                      "face": absent.face, "target": list(action.target), "item": action.item}
            self._journal("verification", "place_block", "place_absent", str(absent))
            raise
        self.last_place = (tuple(action.target), action.item, result)
        self.last_place_report = {"status": "placed", "support": list(result.support), "face": result.face,
                                  "sneaked": result.sneaked, "target": list(action.target), "item": action.item}
        if self.fluids.state(action.target) in (LAVA, WATER):  # le bloc prouvé a remplacé le fluide connu (B3)
            now = time.time()
            self.terrain.placed(action.target, action.item, now)
            seen = self.fluids.get(action.target)
            self.fluids.observe(action.target, EMPTY_FLUID, max(now, seen.seen_at))
        self._journal("verification", "place_block", "placed",
                      f"Bloc posé contre la face {result.face} de l'appui, prouvé en {result.reads} lectures.")

    def place_report(self):
        """Compte rendu de la dernière pose (champ additif ``place`` de la réponse), ou ``None``."""
        return self.last_place_report

    def sneak_refusal(self):
        """Motif qui interdit une pose accroupie au bord de la lave (B3), ou ``None`` : réglage « S'accroupir » non lu,
        ou qui bascule (Maj relâchée laisserait le joueur accroupi, ou l'inverse), touche non liée."""
        toggle = self.observer.profile.sneak_toggle
        if not toggle.ok:
            return "sneak_mode_unknown"
        if toggle.value:
            return "sneak_toggled"
        return None if self._sneak_available() else "sneak_unavailable"

    def _sneak_available(self):
        """Vrai si ``key.sneak`` est lié dans le profil (jamais supposé) et distinct de ``key.use`` : un appui
        interactif n'est sinon pas admis."""
        try:
            profile = self.observer.profile
            sneak = resolve_binding(profile, "key.sneak")
            return sneak != resolve_binding(profile, "key.use")
        except InputRefused:
            return False

    def _place_proven(self, action, before, after):
        """Preuve de ``place_block`` pour ``Engine.confirm`` : la dernière pose prouvée par ``place_block``, ou, en
        réconciliation, une lecture réduite neuve (bloc visé = cible, identifiant = objet) et l'objet tenu lu."""
        proven = self.last_place
        if proven is not None and proven[0] == tuple(action.target) and proven[1] == action.item and proven[2].placed:
            return
        try:
            reading = self._place_track()
        except PlaceRefused as error:
            raise Uncertain(f"Pose non prouvée : {error}") from error
        earlier, held = self.held_item(before), self.held_item(after)
        kept = getattr(self, "_place_held_before", None)
        if earlier is None and kept is not None and kept[:2] == (tuple(action.target), action.item):
            earlier = kept[2]  # objet tenu lu juste avant l'impulsion, gardé avec l'attente
        consumed = (earlier is not None and held is not None and earlier.item == action.item
                    and (earlier.slot is None or held.slot is None or earlier.slot == held.slot)
                    and earlier.count is not None and (held.count == earlier.count - 1 and held.item == action.item
                                                       or earlier.count == 1 and held.item is None))
        if not (consumed and reading.target_block.ok and reading.target_block.value is not None
                and tuple(reading.target_block.value) == tuple(action.target)
                and reading.target_id.ok and reading.target_id.value == action.item):
            raise Uncertain("Pose non prouvée : bloc visé, identifiant ou objet tenu non confirmés ; aucune nouvelle "
                            "pose.")

    def _learn_obstruction(self, reading):
        """Visée refusée ``target_obstructed`` : le bloc que F3 désigne sur le rayon vers la station est plein (il
        arrête le regard). La carte du terrain l'apprend, pour que l'itinéraire suivant le contourne."""
        hit = reading.target
        if hit is None:
            return
        try:
            self.terrain.observe(tuple(hit), SOLID, None, time.time(), "probe")
        except Uncertain:
            return
        self._journal("verification", "target", "obstruction",
                      f"Bloc qui masque la station inscrit plein sur la carte : {list(hit)}.")

    # -- capacités internes de sous-mission (E8.5 lot 1) ------------------------------------------------

    def _internal_request(self, action):
        """Prépare la requête de ``action`` (``craft``, ``smelt``, ``collect``) : ``(livre, recettes)`` ou rien. Refuse
        avant toute entrée (``InputRefused``) : capacité non qualifiée, entretien suspendu, lot en attente, livre
        absent ou illisible, recette inconnue."""
        name = action.label
        if name not in self.internal:
            raise InputRefused("not_qualified", f"Aucune exécution qualifiée pour {name} (ScreenControl).")
        if self.suspended is not None:
            raise InputRefused("pending", "L'entretien est suspendu : aucune entrée.")
        if self.batch_pending is not None:
            raise InputRefused("pending", "Un lot reste sans preuve : réconcilier d'abord, aucune entrée.")
        if name in ("collect", CHEST_CAPABILITIES[1], *POTION_CAPABILITIES):
            return None, ()
        if name == "select_hotbar":
            self._hotbar_request(action)
            return None, ()
        if name == "hold_item":
            self._hold_request(action)
            return None, ()
        if name in FISH_CAPABILITIES:
            fish_request(self)
            return None, ()
        if name in ("eat", "attack_entity", "fight_entity"):
            self._survival_request(action)
            return None, ()
        if name in (*WALK_CAPABILITIES, *SCAN_CAPABILITIES, *PILLAR_CAPABILITIES, *WATER_CAPABILITIES,
                    *BOAT_CAPABILITIES, *SAIL_CAPABILITIES, CHEST_CAPABILITIES[0], *BUCKET_CAPABILITIES,
                    *RIDER_CAPABILITIES):
            self.calibration()  # réglages de souris inconnus : InputRefused, avant toute entrée
            return None, ()
        book = self._recipes()
        if name == "smelt":
            return book, ()
        if action.recipe is not None:
            recipe = book.recipes.get(action.recipe)
            if recipe is None or recipe.result != action.item or recipe.kind not in ("shaped", "shapeless"):
                raise InputRefused("recipe_unknown", f"Recette {action.recipe} inconnue ou qui ne produit pas "
                                                     f"{action.item}.")
            return book, (recipe,)
        candidates = book.recipes_for(action.item)
        if not candidates:
            raise InputRefused("recipe_unknown", f"Aucune recette façonnée ou sans forme pour {action.item}.")
        return book, candidates

    def _recipes(self):
        if self._book is None:
            if self.recipe_book is None:
                raise InputRefused("no_recipe_book", "Aucun livre de recettes branché sur cette session.")
            try:
                self._book = self.recipe_book()
            except (Uncertain, OSError, ValueError) as error:
                raise InputRefused("recipes_unreadable", f"Recettes illisibles : {error}") from error
        return self._book

    def _execute_internal(self, action):
        """Exécute le lot de ``action`` par les implémentations existantes (``craft_items``, ``smelt_items``,
        ``collect_smelt``), qui lisent, jouent et prouvent le lot elles-mêmes. Refus sans entrée : ``InputRefused`` ;
        lot non prouvé (partiel, restauré, suspendu, interrompu) : ``Uncertain``, effet en attente, jamais de renvoi."""
        book, candidates = self._internal_request(action)
        self.last_batch = None
        if action.label == "craft":
            result = self.craft_items(candidates, action.quantity, book=book, prefer=action.prefer)
        elif action.label == "smelt":
            result = self.smelt_items(action.item, action.quantity, book=book, fuel=action.fuel)
        else:
            result = self.collect_smelt()
        self.last_batch = result
        if result.status == "refused" and result.clicks == 0 and not result.data.get("crafted"):
            raise InputRefused(result.reason, result.detail or f"{action.label} refusé : {result.reason}.")
        if result.status not in ("done", "in_progress", "partial") or (
                result.status == "partial" and action.label != "collect"):
            raise Uncertain(f"{action.label} non prouvé ({result.status} : {result.reason}) : relire sans renvoyer.")

    def _hotbar_request(self, action):
        """Refus avant toute entrée de ``select_hotbar`` : plan introuvable ou raccourci inconnu (``InputRefused``),
        vue de jeu non prouvée (sous un menu la touche numérique transférerait la pile survolée), case choisie non lue.
        Rend ``(plan, case choisie lue)``."""
        read = self.observer.last_read
        interface = None if read is None else read.observation.interface
        if interface is None or not interface.ok or interface.value is not Interface.WORLD:
            raise InputRefused("not_world_view", "Choisir une case exige la vue de jeu prouvée : aucune entrée.")
        hud = getattr(read, "hud", None)
        if hud is None or not hud.selected.ok or type(hud.selected.value) is not int:
            raise InputRefused("hotbar_unreadable", "Case choisie de la barre rapide non lue : aucune entrée.")
        if self.planner is None:
            raise InputRefused("not_qualified", "Aucun planificateur d'entrées pour select_hotbar (ScreenControl).")
        plan = self.planner(action, None)
        if not isinstance(plan, InputPlan):
            raise InputRefused("invalid_plan", "Le plan d'entrées de select_hotbar est invalide.")
        return validate_plan(plan, self.limits), hud.selected.value

    def _select_hotbar(self, action, before):
        """``select_hotbar`` : une impulsion de ``key.hotbar.N`` du profil par le circuit des entrées (focus, arrêt,
        relâchement garanti), puis ``HOTBAR_SETTLE``. Case déjà choisie : aucune entrée. L'effet est prouvé par la
        lecture distincte postérieure de ``effect_proven`` ; jamais de renvoi."""
        self._internal_request(action)
        plan, current = self._hotbar_request(action)
        slot = action.quantity
        self.last_hotbar = {"slot": slot, "previous": current, "ended_at": None}
        if current == slot:
            self._journal("decision", "select_hotbar", "already_selected", "Case déjà choisie : aucune entrée.")
            return
        try:
            report = self.inputs.run(plan)
        except InputAborted as error:
            self._journal("aborted", "select_hotbar", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        self.last_hotbar["ended_at"] = report.ended_at
        self._journal("input", "select_hotbar", "pressed", "Touche de la case émise.", at=report.ended_at)
        self._pause(self.hotbar_settle)

    def effect_proven(self, action, before, after):
        """Preuve de l'effet d'une capacité interne, lue dans le dernier lot : ``Uncertain`` sinon. Appelée par
        ``Engine.confirm`` après la vérification de l'observation distincte (même menu, même fenêtre)."""
        if action.label == "place_block":
            self._place_proven(action, before, after)
            return
        if action.label == "select_hotbar":
            self._hotbar_proven(action, after)
            return
        if action.label == "break_block":
            if self._recoiled(before, after) and (self.last_break is None
                                                  or self.last_break.status not in ("broken", "not_broken")):
                # Recul (coup reçu, lot C) : le rayon du regard a bougé avec le joueur ; « le bloc n'est plus visé » ne
                # prouverait plus le cassage. Seul un résultat déjà jugé pendant l'appui est accepté.
                raise Uncertain("Cassage non prouvé : le joueur a été déplacé depuis l'appui ; relire, aucun renvoi.")
            self._break_proven(action, after)
            return
        if action.label == "hold_item":
            self._hold_proven(after)
            return
        if action.label == "eat":
            self._eat_proven(action, after)
            return
        if action.label == "fish_once":
            fish_proven(self)
            return
        if action.label in POTION_CAPABILITIES:
            from runtime.screen_potion import potion_proven  # import tardif, comme dans ``execute``

            potion_proven(self)
            return
        if action.label == "attack_entity":
            self._attack_proven(action)
            return
        if action.label == "fight_entity":
            if getattr(action, "kind", None) in WATER_FIGHT.values():
                water_fight_proven(self, action, after)
                return
            self._fight_proven(action)
            return
        if action.label == "scan_area":
            scan = self.last_scan
            if scan is None or scan.get("status") not in ("done", "partial", "interrupted"):
                raise Uncertain("Le balayage n'a pas été mené par cette session.")
            return
        if action.label in PILLAR_CAPABILITIES:
            pillar_proven(self, action, after)
            return
        if action.label in RAPIDS_CAPABILITIES:
            rapids_proven(self, action, after)
            return
        if action.label in (SWIM_CAPABILITIES + CAVE_CAPABILITIES + BREATH_CAPABILITIES + MONUMENT_CAPABILITIES
                            + WRECK_CAPABILITIES):
            swim_proven(self, action, after)
            return
        if action.label in BOAT_CAPABILITIES + RIDER_CAPABILITIES:
            boat_proven(self, action, after)
            return
        if action.label in BUCKET_CAPABILITIES:
            bucket_proven(self, action, after)
            return
        if action.label in SAIL_CAPABILITIES:
            sail_proven(self, action, after)
            return
        if action.label in CHEST_CAPABILITIES:
            chest_proven(self, action, after)
            return
        if action.label in FIRE_CAPABILITIES:
            fire_proven(self, after)
            return
        if action.label in WALK_CAPABILITIES:
            walk = self.last_walk
            if walk is None or walk.status not in ("proven", "stopped"):
                raise Uncertain("Le tronçon n'est pas prouvé par une lecture complète.")
            return
        result = self.last_batch
        if (result is None or result.action != action.label or self.batch_pending is not None
                or self.suspended is not None):
            raise Uncertain("Le lot n'est pas prouvé par une lecture complète.")
        if action.label == "craft":
            proven = result.status == "done" and result.data.get("crafted") == action.quantity
        elif action.label == "smelt":
            proven = (result.status == "in_progress" and self.smelt_job is not None
                      and self.smelt_job.confirmed)
        else:
            proven = result.status in ("done", "partial")
        if not proven:
            raise Uncertain(f"{action.label} non prouvé ({result.status} : {result.reason}).")

    def _hotbar_proven(self, action, after):
        """Lecture distincte postérieure à l'appui : repère de sélection sur la case demandée = fait ; sur l'ancienne
        case = absent ; autre ou illisible = incertain. Dans les trois cas ``Uncertain`` hors du fait : le moteur garde
        l'attente et ne renvoie jamais la touche."""
        state, read = self.last_hotbar, self.observer.last_read
        if state is None or state["slot"] != action.quantity or self.suspended is not None:
            raise Uncertain("Le choix de la case n'est pas prouvé : aucune entrée suivie par la session.")
        hud = None if read is None else getattr(read, "hud", None)
        if hud is None or not hud.selected.ok or read.observation.seq != after.tick:
            raise Uncertain("Case choisie illisible dans la lecture postérieure : suspension, aucun renvoi.")
        if state["ended_at"] is not None and read.observation.captured_at <= state["ended_at"]:
            raise Uncertain("La lecture ne suit pas l'appui : relire, aucun renvoi.")
        seen = hud.selected.value
        if seen == action.quantity:
            return
        if seen == state["previous"]:
            raise Uncertain("Effet absent : la case choisie est restée l'ancienne ; relire, aucun renvoi automatique.")
        raise Uncertain("Autre case choisie que celle demandée : suspension, aucun renvoi.")

    # -- cassage d'un bloc (docs/monde-casser.md, lot C) ----------------------------------------------------

    def block_tags(self, block, tag):
        """Un bloc appartient-il au tag de blocs ``tag`` (sans ``#``) d'après les jars du client ? ``None`` : inconnu
        (tags illisibles ou tag absent). Lu par ``Engine`` et ``check_break`` pour les permissions par tag."""
        tags = self._tags()
        members = None if tags is None else tags.blocks.get(tag)
        return None if members is None else block in members

    @property
    def tag_source(self):
        """Source unique des tags de blocs et d'objets de la session (cassage et barre rapide)."""
        return self._tag_source

    @tag_source.setter
    def tag_source(self, source):
        self._tag_source = source
        self._tags_value = None  # une nouvelle source invalide les tags déjà lus

    def _load_tags(self):
        """``BlockTags`` rendus par la source de la session, sinon lus dans les jars du client ; ``Uncertain``,
        ``OSError`` ou ``ValueError`` si illisibles (jamais de supposition)."""
        if self._tag_source is not None:
            return self._tag_source()
        from runtime.tag_files import cached

        return cached(self.instance_dir, self._client_version())

    def _tags(self):
        """``BlockTags`` de la session, lus une fois ; ``None`` si illisibles (ou aucune instance connue)."""
        if self._tags_value is None:
            try:
                value = False if self._tag_source is None and not self.instance_dir else self._load_tags()
            except (Uncertain, OSError, ValueError):
                value = False  # illisibles : jamais de supposition, et pas de relecture des jars à chaque appel
            self._tags_value = value
        return self._tags_value or None

    def _drop(self, block, held, version="unknown"):
        """L'objet du bloc est-il obtenu avec ``held`` (``None`` : main vide) ? ``True``, ``False`` ou ``None``
        (inconnu). ``drop_check`` injecté, sinon ``block_tools.drops_with`` d'après les tags du client ; quand les tags
        ne savent pas (bloc sans palier : bûche, terre, pierre), l'objet obtenu **appris** par un ramassage prouvé
        (``DropKnowledge``, QB3b) ; sinon ``None``."""
        if self._drop_check is not None:
            known = self._drop_check(block, held)
        else:
            known = None
            tags = self._tags()
            if tags is not None:
                try:
                    known = drops_with(tool_for_block(block, tags), held, tags)
                except (Uncertain, ValueError):
                    known = None
        if known is None:
            known = self.drop_knowledge.drop(break_key(version, block, held))
            self._drop_learned = known is not None
        return known

    def attach_drop_memory(self, store):
        """Branche l'objet obtenu appris sur la mémoire du monde (``DropStore``) ; sans effet sinon."""
        self.drop_knowledge.attach(store)

    def learn_drop(self, at, gain, *, nothing=False):
        """Apprend l'objet obtenu d'un bloc cassé en ``at`` d'après la preuve d'inventaire d'un ramassage : ``gain``
        ``{objet: quantité}`` prouvé (non vide), ou ``nothing`` pour un gain nul **sans ambiguïté** (jugé par le but).
        Sans cassage confirmé connu en ``at`` : rien n'est appris. Rend ``"obtained"``, ``"nothing"`` ou ``None``."""
        context = self.break_contexts.get(tuple(at))
        if context is None:
            return None
        if gain:
            self.drop_knowledge.record_obtained(context["key"], gain)
            return "obtained"
        if nothing:
            self.drop_knowledge.record_nothing(context["key"])
            return "nothing"
        return None

    def _reference_valid(self):
        """Une lecture complète valide, assez récente, de l'inventaire est connue (référence d'un ramassage)."""
        reading = self.last_inventory
        if reading is None or getattr(reading, "source", None) != "full":
            return False
        now = getattr(self.observer, "clock", time.monotonic)()
        return not (reading.at and not 0 <= now - reading.at <= REFERENCE_MAX_AGE)

    def _break_reference(self, action, before):
        """``break_block`` avec ``collect`` (essai 10.96) : un objet peut être ramassé **pendant l'appui** (bloc dans la
        portée de ramassage) ; la preuve du ramassage a donc besoin d'une référence d'inventaire **antérieure à
        l'appui**. La dernière lecture complète valide en tient lieu ; sinon une lecture complète (menu du joueur
        ouvert puis refermé, prouvés) est faite **avant toute entrée d'attaque**, après un essai à blanc des
        préconditions (aucun menu ouvert pour un cassage qui serait refusé). Échec de la lecture : refus, aucune
        attaque (``reference_unavailable`` si aucune entrée n'a été émise ; sinon l'effet de l'ouverture reste à
        réconcilier, ``Uncertain``). La référence est ensuite transmise au ramassage (``last_inventory``)."""
        if not action.collect or self._reference_valid():
            return
        self._break_preconditions(action, before)
        from runtime.screen_inventory import read_player

        try:
            self.last_inventory = read_player(self, "full")
        except (Stopped, FocusLost, InputAborted):
            raise
        except Uncertain as error:
            code = getattr(error, "code", "")
            if code in ("inventory_not_opened", "inventory_unreadable", "inventory_left_open"):
                raise Uncertain(f"reference_unavailable : référence d'inventaire non lue avant l'appui ({code}) ; "
                                f"aucune attaque envoyée : {error}") from error
            raise InputRefused("reference_unavailable", f"reference_unavailable : référence d'inventaire non lue "
                               f"avant l'appui ({code or 'illisible'}) ; aucune attaque envoyée : {error}") from error

    def _on_server(self):
        """Vrai si le monde est un serveur (``pause_stops_time`` faux) : latence, bloc rétabli possible (C9)."""
        return getattr(getattr(self.observer, "day_clock", None), "pause_stops_time", None) is False

    def break_limit_summary(self):
        times, limits = self.break_times.limits, self.break_limits
        return {"break": {"reach": limits.reach, "settle": limits.settle, "server_settle": limits.server_settle,
                          "max_hold_seconds": times.max_hold, "default_hold_seconds": times.default_seconds,
                          "timing": "temps appris (médiane), sinon délai prudent fixe (aucune table de duretés)",
                          "no_progress": "un appui au délai maximal sans changement n'est jamais relancé à l'identique",
                          "server": "stabilisation allongée ; un bloc qui réapparaît rend incertain (reverted)",
                          "solo": "un bloc du même identifiant revu après le cassage (chute de sable ou de gravier) : "
                                  "cassé, motif refilled, recassable"}}

    def attach_break_memory(self, store):
        """Branche les temps de cassage appris sur la mémoire du monde (``BreakTimeStore``) ; sans effet sinon."""
        self.break_times.attach(store)

    def break_report(self):
        """Résultat détaillé du dernier appui (champ additif ``break`` de la réponse), ou ``None``. ``fatigue`` :
        ``None`` si l'icône n'a pas pu être lue, jamais « absente » ; ``immersed`` : tête dans une eau vue (D8)."""
        return None if self.last_break is None else {**self.last_break.to_dict(), "fatigue": self._slow.fatigue,
                                                     "immersed": self._slow.immersed}

    def _break_request(self, action):
        """Refus avant toute entrée de ``break_block`` qui ne demande aucune lecture : capacité non qualifiée, effet ou
        clic en attente, entretien suspendu, relance d'un bloc rétabli, touche « Attaquer » inconnue. Rend le code de
        la touche ou du bouton effectif (``key.attack`` : clavier ou souris, admis ici et nulle part ailleurs)."""
        if "break_block" not in self.qualified or self.breaking is None:
            raise InputRefused("not_qualified", "Aucune exécution qualifiée pour break_block (ScreenControl).")
        if self.suspended is not None or self.stack_pending is not None or self.batch_pending is not None:
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        if action.target is None or not isinstance(action.item, str):
            raise InputRefused("invalid_plan", "Cassage sans bloc cible ni identifiant attendu.")
        if tuple(action.target) in self.reverted_blocks:
            raise InputRefused("reverted_known", "reverted_known : ce bloc est réapparu après un cassage vu "
                               "(zone protégée ou latence du serveur) : plus de relance dans cette session.")
        return resolve_binding(self.observer.profile, "key.attack")

    def target_identity(self):
        """``(bloc visé, identifiant)`` lus par une lecture réduite, sans entrée, ou ``None`` si rien n'est prouvé. La
        lecture enrichit la carte du terrain (cases traversées, bloc visé) comme celles de la marche."""
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)
        try:
            reading = self._tracker.read()
        except Uncertain:
            return None
        if not reading.usable:
            return None
        if self.terrain is not None:
            try:
                self.terrain.record(reading, time.time(), eye_height=STANDING_EYE)
                if reading.nothing_targeted:
                    x, y, z = reading.position.value
                    self.terrain.clear_ray((x, y + STANDING_EYE, z), reading.yaw.value, reading.pitch.value,
                                           time.time())
            except Uncertain as error:  # rayon et bloc visé discordants (arrondis) : la carte n'apprend rien
                self._journal("verification", "target", "terrain_skipped", str(error))
        block, name = reading.target_block, reading.target_id
        return (tuple(block.value), name.value) if block.ok and block.value and name.ok and name.value else None

    def _break_read(self, before):
        """Lecture complète récente (celle de ``before`` si elle est assez récente, sinon une lecture neuve : aucune
        entrée)."""
        read = self.observer.last_read
        age = None if read is None else self.inputs.clock() - read.observation.captured_at
        if read is None or read.observation.seq != before.tick or not 0 <= age <= self.break_limits.max_observation_age:
            read = self.observer.observe_report()
        return read

    def _break_preconditions(self, action, before):
        """Lectures et contrôles de ``break_block`` avant l'appui : ``(lecture réduite de départ, durée maximale,
        clé de mesure, ``drop``, source du temps, objet tenu lu, nom de l'objet tenu)`` (nom : identifiant, ``empty``
        ou ``unknown``, voir ``held_name``). ``InputRefused`` sans entrée sinon."""
        target, block = tuple(action.target), action.item
        # Préparation à froid (première lecture réduite et étalonnage du suiveur, version du client, tags des jars
        # pour l'objet obtenu) : elle peut vieillir la lecture complète au-delà de ``max_observation_age`` (constaté
        # en 10.102 : premier cassage d'une session refusé ``observation_stale``). Une seule relecture, sans entrée.
        for attempt in (0, 1):
            read = self._break_read(before) if attempt == 0 else self.observer.observe_report()
            observation, f3 = read.observation, read.f3
            world = observation.interface.ok and observation.interface.value is Interface.WORLD
            screen = GAME_VIEW if world else "autre"
            profile = self.observer.profile
            reduced_debug = bool(profile.reduced_debug_info.ok and profile.reduced_debug_info.value is True
                                 or any(problem.code == "reduced_debug_info" for problem in f3.problems))

            def value(field):
                return field.value if field.ok else None
            hotbar = getattr(read, "hotbar", None)
            main_hand = None if hotbar is None else hotbar.main_hand
            held_known = main_hand is not None and main_hand.ok
            held = main_hand.value if held_known else None
            if self._tracker is None:
                self._tracker = ScreenTracker(self.observer)
            try:
                start = self._tracker.read()  # identifiant brut du bloc visé : seule la lecture réduite le porte
                if not start.usable:  # bande périmée : le suiveur s'étalonne de nouveau, une seule nouvelle tentative
                    start = self._tracker.read()
            except Uncertain as error:
                raise InputRefused("target_unreadable", f"Bloc visé illisible (lecture réduite) : {error}") from error
            seen = value(f3.target_block)
            target_id = (value(start.target_id) if start.usable and start.target_block.ok and seen is not None
                         and tuple(start.target_block.value) == tuple(seen) else None)
            version = self._client_version() or "unknown"
            self._drop_learned = False  # posé par ``_drop`` : la conclusion vient de l'appris, pas des données du jeu
            drop = self._drop(block, held, version) if held_known else None
            try:
                fatigue = look_fatigue(self)  # ici : les icônes du client se chargent aussi au premier appel
            except (Stopped, FocusLost) as error:  # rien n'est pressé : un refus, jamais un effet en attente
                kind, code = ((InputStopped, "stopped") if isinstance(error, Stopped)
                              else (InputAborted, "focus_lost"))
                raise kind(code, str(error), emitted=False, completed=0, ended_at=self.inputs.clock()) from error
            if attempt == 0 and (self.inputs.clock() - observation.captured_at
                                 > self.break_limits.max_observation_age):
                continue
            break
        try:
            check_break(screen=screen, reduced_debug=reduced_debug, position=value(f3.position), yaw=value(f3.yaw),
                        pitch=value(f3.pitch), target_block=seen, target_id=target_id,
                        age=self.inputs.clock() - observation.captured_at, target=target, block=block,
                        permissions=self.breaking, drop=drop,
                        limits=self.break_limits, block_tags=self.block_tags, held_known=held_known,
                        drop_learned=self._drop_learned)
        except BreakRefused as refusal:
            raise InputRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
        if not start.usable:
            raise InputRefused("target_unreadable", "Lecture réduite de départ inutilisable : aucune entrée.")
        if math.dist(start.position.value, value(f3.position)) > self.break_limits.position_tolerance:
            raise InputRefused("moved", "Le joueur a bougé entre les deux lectures : nouvelle observation requise.")
        held_id = held if held_known else "unknown"
        key, self._slow = break_key(version, block, held_id), self._slowness(start.position.value, before, fatigue)
        times = self._slow_times()
        budget = times.hold_budget(version, block, held_id)
        code = self._slow_refusal(key, budget)
        if code is None and self.press_bound is not None and budget > self.press_bound:
            code = TOO_LONG  # étape d'un trajet immergé (D5) : l'appui n'y dépasse jamais la durée annoncée
        if code is not None:
            raise InputRefused(code, f"{code} : {MESSAGES[code]}")
        if times.known_unbreakable(key, budget):
            raise InputRefused("no_progress_known", "no_progress_known : un appui aussi long n'a rien cassé sur ce "
                               "bloc avec cet objet ; aucune relance à l'identique.")
        source = times.estimate(version, block, held_id)[1]
        return start, budget, key, drop, source, held_known, held_name(held_known, held)

    # Cassage ralenti (docs/eau-et-bateaux.md, D8) : décisions dans ``minecraftia.slow_break``. La borne de l'appui est
    # fixée avant lui et ne change plus.

    def _slowness(self, position, before, fatigue):
        """Fatigue lue et immersion : yeux dans une eau **vue**. Une eau non vue n'est pas supposée, sauf pendant une
        étape de trajet immergé (``press_bound``) : l'eau déduite (D10) y compte aussi, car elle rend les gardes plus
        strictes."""
        x, y, z = position
        eyes = math.floor(x), math.floor(y + STANDING_EYE), math.floor(z)
        wet = (water_known(self.fluids, eyes, deduced=self.press_bound is not None)
               and self.fluids.dimension in (None, before.reading.dimension))
        if wet:
            level = surface_level(self.terrain, self.fluids, position)
            wet = level is None or not head_out(position, level)
        return Slowness(fatigue, wet, abs(y - round(y)) <= POSITION_ERROR)

    def _slow_times(self):
        """Durées apprises dans les conditions du cassage : une mesure faite sous l'eau fausserait celles à terre."""
        return self.wet_breaks if self._slow.immersed else self.break_times

    def _slow_refusal(self, key, budget):
        expected = expected_seconds(self.break_times.learned(key), self.wet_breaks.learned(key),
                                    self._slow_times().limits.default_seconds, self._slow)
        return slow_refusal(self._slow, expected, budget)

    def _slowed(self, state, now, key, budget):
        """Pendant l'appui : icône relue, durée rejugée si la fatigue apparaît ou devient inconnue. Rend le motif de
        l'arrêt, ou ``None``. Sous l'eau, à chaque lecture ; ailleurs, toutes les ``FATIGUE_EVERY`` s."""
        if not self._slow.immersed and now - state["looked"] < FATIGUE_EVERY:
            return None
        state["looked"] = now
        self._slow = replace(self._slow, fatigue=look_fatigue(self))
        state["tired"] = state["tired"] or self._slow.fatigue is True
        return self._slow_refusal(key, budget)

    def _break(self, action, before):
        """``break_block`` : appui maintenu de la touche « Attaquer » effective par ``hold_during`` (garde de la
        fenêtre, du focus, de F8 et du délai ; relâchement de tout sur tous les chemins), une lecture réduite par tour
        jugée par ``BreakMonitor``, puis attente de stabilisation et lecture complète distincte qui prouve
        (``prove_break``).
        Jamais de second appui. L'effet est jugé par ``effect_proven`` ; ``broken`` mémorise le temps appris, un délai
        atteint sans changement mémorise l'absence de progrès."""
        self.last_break, self.break_turned = None, False
        code = self._break_request(action)
        self._break_reference(action, before)
        start, budget, key, expected, source, held_known, held = self._break_preconditions(action, before)
        target, block, limits, clock = tuple(action.target), action.item, self.break_limits, self.inputs.clock
        state = {"monitor": None, "read": False, "gone": None, "proof": None, "turn": None, "looked": clock(),
                 "tired": self._slow.fatigue is True}
        # Temps appris assez long : une lecture complète pendant l'appui (elle ne retarde rien) tient à jour la barre et
        # la santé, et la preuve commence avant le relâchement. Jamais tête sous l'eau (D8).
        learned_time = self.break_times.learned(key)
        quick = self._quick_tracker() is not None
        long = quick and learned_time is not None and learned_time >= LONG_BREAK and not self._slow.immersed
        if not action.collect:
            self.last_inventory = None  # un objet peut être ramassé pendant l'appui : aucune référence n'y survit

        def step():
            reading = self._tracker.read()
            now = clock()
            if state["monitor"] is None:
                state["monitor"] = BreakMonitor(target, block, start, now, budget=budget, limits=limits)
            monitor = state["monitor"]
            if state["gone"] is not None:
                # Bloc vu cassé, bouton encore tenu : le jeu attend 5 ticks avant d'entamer un autre bloc. La preuve
                # occupe cette attente, qui serait sinon reportée sur l'appui suivant.
                final = self._gone_reading(reading, target, monitor)
                if final is None or reading.captured_at - monitor.broken_at >= TURN_PROOF:  # entre deux images
                    state["proof"] = final
                    if final is not None:
                        state["turn"] = self._held_turn(block, final, monitor)
                    return None
                return {code}
            if monitor.step(reading, now) is None:
                monitor.reason = self._slowed(state, now, key, budget)
                if monitor.reason is not None:
                    return None
                if long and not state["read"] and monitor.first_seen is not None:
                    state["read"] = True
                    self._read_for_maintenance()
                return {code}
            if monitor.reason == "broken" and long and now - monitor.started_at >= LONG_BREAK:
                state["gone"] = now
                return {code}
            return None
        started = clock()
        try:
            report = self.inputs.hold_during((code,), step, max_seconds=budget + limits.blind_max + 0.5,
                                             label="break_block")
        except InputAborted as error:
            self._journal("aborted", "break_block", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        monitor = state["monitor"]
        released = monitor.reason if monitor is not None and monitor.reason is not None else "unknown"
        duration = report.ended_at - started
        server = self._on_server()
        # Bloc revu après un cassage vu : en solo **prouvé** (``pause_stops_time`` vrai), c'est la chute du bloc du
        # dessus (sable, gravier) ; sur serveur ou mode inconnu, la règle prudente ``reverted`` reste (C9, lot A).
        solo = getattr(getattr(self.observer, "day_clock", None), "pause_stops_time", None) is True
        self._journal("input", "break_block", released, f"Appui relâché ({released}) après {duration:.2f} s.",
                      at=report.ended_at)
        self._break_final_hand = None
        following = self.next_aim if solo and released == "broken" else None
        final = state["proof"]
        if final is None and (following is not None or quick and solo and released == "broken"):
            final = self._break_track(report.ended_at, target, monitor)
        turn = final is not None
        if not turn:
            spent = 0.0 if following is None else clock() - report.ended_at
            self._pause(limits.settle_for(server) - spent)
            final = self._break_final(report.ended_at)
        if monitor is None:
            raise Uncertain("break_block : aucune lecture pendant l'appui, effet non prouvé : relire sans renvoyer.")
        result = prove_break(target, block, released, final, monitor=monitor, server=server, duration=duration,
                             timing_source=source, drop=expected, refill=solo, limits=limits)
        if turn:
            self.last_break = result  # cassage déjà jugé : une interruption du regard ne le remet pas en cause
            self._break_turn(None if final.target_block == following else following, before, report.ended_at,
                             fresh_hand=state["read"], held=state["turn"])
        result = self._break_tool_change(result, held)
        # Main différente lue pendant l'appui : l'outil a été perdu avant la fin, ce temps n'est pas le sien.
        changed = state["read"] and result.held_after not in (held, "unknown")
        held_known = held_known and not changed
        learned = self.drop_knowledge.obtained(key) if held_known else None
        if result.drop == "expected" and learned is not None and len(learned) == 1:
            # objet obtenu appris pour (bloc, objet tenu) : plus probable que le bloc lui-même (pierre -> pavé)
            result = replace(result, expected_drop=next(iter(learned)))
        self.last_break = result
        if result.reason == "refilled":  # la case est de nouveau pleine : rien n'est inscrit vide sur la carte
            self._journal("verification", "break_block", "refilled",
                          f"Bloc revu en {list(target)} après le cassage, en solo : chute du bloc du dessus ; case non "
                          "inscrite vide, bloc de nouveau cassable.")
        elif result.status == "broken":  # la case est prouvée vide : la carte l'apprend (ramassage dans la colonne)
            try:
                self.terrain.cleared(target, time.time())
            except Uncertain:
                pass
            else:
                self._journal("verification", "break_block", "terrain",
                              f"Case cassée inscrite vide sur la carte : {list(target)}.")
        if result.reason == "reverted":
            self.reverted_blocks.add(target)
        if result.status == "broken" and held_known:
            self.break_contexts[target] = {"key": key, "block": block}
            while len(self.break_contexts) > 16:
                del self.break_contexts[next(iter(self.break_contexts))]
        # Fatigue vue pendant l'appui (D8) : ni ce temps, ni cet échec ne sont ceux du bloc et de l'outil.
        if result.status == "broken" and result.measured_seconds is not None and not changed and not state["tired"]:
            self._slow_times().record(key, result.measured_seconds)
        elif result.status == "not_broken" and released == "timeout" and not state["tired"]:
            self._slow_times().record_no_progress(key, budget)
        self._journal("verification", "break_block", result.reason, f"{result.status} ({released}), "
                      f"{result.readings} lectures, source du temps {source}.")

    def _held_turn(self, block, final, monitor):
        """Mouvement vers le bloc suivant émis **« Attaquer » encore tenu** (accord du joueur, 2026-12-19) : le jeu
        n'entame aucun bloc pendant les 5 ticks qui suivent un cassage, et ne les compte que touche tenue. Seulement si
        le but l'a permis (``turn_held``, arbre), si la case suivante est inscrite sur la carte comme une bûche de
        l'arbre (même identifiant que ``block``, sans contradiction), si aucun mouvement de mesure n'est dû et si le
        mouvement finit avant ``HELD_TURN`` s. Le maintien s'arrête aussitôt après ; la rotation est prouvée relâchée
        (``_break_turn``). Rend ``(attente de preuve ou ``None`` si partiel, fin)`` ; ``None`` : rien n'a été émis, le
        regard se fait après le relâchement."""
        following = self.next_aim
        if not self.turn_held or following is None or final.target_block == following:
            return None

        def skipped(why):
            self._journal("decision", "look", "held_turn_skipped", why, act=False)

        cell = None if self.terrain is None else self.terrain.get(following)
        if cell is None or cell.state != SOLID or cell.block != block or cell.contradictions:
            return skipped("Bloc suivant non lu comme une bûche de l'arbre.")
        start = self._turn_start(self._turn_reading)
        if start is None or self._mouse_needs_prime(start):
            return skipped("Lecture de départ absente ou souris à amorcer.")
        yaw, pitch = reachable_angles(final.position, following, final.yaw)
        if abs(pitch) > PITCH_LIMIT:
            return None
        try:
            decision = decide_move(start, self.observer.profile, self.calibration(), (wrap_yaw(yaw), pitch),
                                   now=self.observer.clock(), limits=self.aim_limits,
                                   input_limits=self._look_limits(), measure=True)
        except InputRefused:
            return None
        if not decision.act or decision.reason != "turn":
            return skipped(f"Mouvement non direct : {decision.reason}.")
        until, (factor, extra) = monitor.broken_at + HELD_TURN, HELD_TURN_COST
        left, cost = until - self.inputs.clock(), decision.plan.analysis.duration * factor + extra
        if cost > left:
            return skipped(f"Délai trop court : {left:.3f} s pour {len(decision.plan.steps)} sous-pas.")
        whole, ended_at = self.inputs.move_held(decision.plan, until=until)
        self._journal("input", "look", "held_turn" if whole else "held_turn_cut",
                      f"{decision.dx} et {decision.dy} counts, « Attaquer » tenu.", at=ended_at)
        return decision.expectation if whole else None, ended_at

    def _break_track(self, ended_at, target, monitor):
        """Preuve du cassage par lectures **réduites** postérieures à l'appui, pour tourner sans attendre la lecture
        complète (accord du joueur, 2026-12-19 ; solo prouvé et cassage vu par le moniteur seulement) : au moins deux
        lectures distinctes sur ``TURN_PROOF`` s, toutes utilisables, immobiles et montrant autre chose que ``target``.
        Rend la dernière en ``FinalReading`` (gardée dans ``_turn_reading``) ; ``None`` au moindre doute : la preuve
        complète habituelle s'applique."""
        clock, count, seq = self.inputs.clock, 0, None
        while True:
            try:
                self.inputs.desktop.check_stop()
            except ControlError as error:
                raise Stopped(str(error)) from error
            try:
                reading = self._tracker.read()
            except Uncertain:
                return None
            if reading.captured_at is None or reading.captured_at <= ended_at or reading.seq == seq:
                if clock() - ended_at > 2 * TURN_PROOF:
                    return None
                self._pause(0.005)
                continue
            seq, count = reading.seq, count + 1
            final = self._gone_reading(reading, target, monitor)
            if final is None:
                return None
            if count >= 2 and reading.captured_at >= ended_at + TURN_PROOF:
                return final

    def _gone_reading(self, reading, target, monitor):
        """``FinalReading`` d'une lecture réduite utilisable, immobile et montrant autre chose que ``target`` (gardée
        dans ``_turn_reading``) ; ``None`` sinon."""
        known = reading.target_block
        if not reading.usable or not (known.ok or reading.nothing_targeted):
            return None
        seen, limits = tuple(known.value) if known.ok and known.value is not None else None, self.break_limits
        if (seen == target or math.dist(reading.position.value, monitor.start_position) > limits.position_tolerance
                or abs(angle_difference(reading.yaw.value, monitor.start_yaw)) > limits.aim_tolerance
                or abs(reading.pitch.value - monitor.start_pitch) > limits.aim_tolerance):
            return None
        self._turn_reading = reading
        return FinalReading(GAME_VIEW, tuple(reading.position.value), reading.yaw.value, reading.pitch.value,
                            seen, reading.target_id.value if reading.target_id.ok else None, True)

    def _turn_start(self, reading):
        """Départ du regard sans nouvelle capture complète : la dernière lecture complète (F3 ouvert, vue de jeu), dont
        position, angles et instant sont remplacés par ceux de la lecture réduite ``reading``, postérieure à l'appui et
        prouvée immobile. ``None`` (lecture complète neuve) sans lecture complète en vue de jeu."""
        read = self.observer.last_read
        if not isinstance(read, ScreenRead) or not self._game_view(read):
            return None
        world = replace(read.observation.world, position=reading.position, yaw=reading.yaw, pitch=reading.pitch)
        return replace(read, observation=replace(read.observation, world=world, captured_at=reading.captured_at))

    def _quick_tracker(self):
        """Suiveur si les lectures réduites peuvent remplacer les lectures complètes d'un enchaînement (``_adopt``) :
        monde solo prouvé, dernière lecture complète en vue de jeu et de moins de ``COMPOSED_AGE`` s ; sinon
        ``None`` (comportement habituel)."""
        solo = getattr(getattr(self.observer, "day_clock", None), "pause_stops_time", None) is True
        age = getattr(self.observer, "full_age", None)
        read = self.observer.last_read
        if not solo or not callable(age) or not isinstance(read, ScreenRead) or not self._game_view(read):
            return None
        age = age()
        if age is None or not 0 <= age <= COMPOSED_AGE:
            return None
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)
        return self._tracker

    def _quick_options(self):
        """Options de ``look_by`` pour un regard prouvé par lectures réduites, quand elles sont permises."""
        tracker = self._quick_tracker()
        self._quick_reading = None
        return {} if tracker is None else {"quick": tracker}

    def _adopt(self, reading=None):
        """Publie une lecture réduite distincte, postérieure à la dernière entrée, comme lecture de départ du pas
        suivant : position, angles et bloc visé viennent d'elle ; barre rapide, santé et heure de la dernière lecture
        complète (``COMPOSED_AGE`` s au plus, relue pendant chaque appui long). Rend cette lecture réduite ; ``None``
        au moindre doute : une lecture complète suit, comme sans elle."""
        tracker = self._quick_tracker()
        if tracker is None:
            return None
        since, read = self.inputs.last_input_end, self.observer.last_read
        for _ in range(3):
            if (reading is not None and reading.captured_at is not None
                    and (since is None or reading.captured_at > since)):
                if not reading.usable:
                    return None
                if reading.nothing_targeted or reading.target_block.ok and reading.target_type.ok:
                    break
                tracker.layout = None  # ligne du bloc visé déplacée ou recouverte : nouvel étalonnage
            try:
                reading = tracker.read()
            except Uncertain:
                return None
        else:
            return None
        block, kind = reading.target_block, reading.target_type
        if reading.nothing_targeted:
            block = kind = Field.valid(None, Source.SCREEN, reading.position.confidence, reading.captured_at,
                                       "rien de visé (lecture réduite)")
        seen = {"position": reading.position, "yaw": reading.yaw, "pitch": reading.pitch, "target_block": block,
                "target_type": kind}
        carried = read.observation.carried_since
        observation = replace(read.observation, seq=reading.seq, captured_at=reading.captured_at,
                              carried_since=read.observation.captured_at if carried is None else carried,
                              world=replace(read.observation.world, **seen))
        self.observer.adopt(replace(read, observation=observation, f3=replace(read.f3, seq=reading.seq, **seen)),
                            reading.captured_at)
        return reading

    def _quick_proof(self, tracker, pending):
        """Lecture réduite distincte, postérieure à la fin du mouvement, dont l'orientation est celle prédite ou ne
        change plus (deux lectures de suite, ``look_settle`` s après la fin) ; gardée dans ``_quick_reading`` et rendue
        sous la forme de ``_turn_start``. ``None`` au-delà de ``QUICK_PROOF`` s ou si elle est illisible."""
        clock, last = self.inputs.clock, None
        until = clock() + QUICK_PROOF
        while clock() < until:
            self.guard()
            try:
                reading = tracker.read()
            except Uncertain:
                return None
            if pending is None or reading.captured_at is not None and reading.captured_at > pending.not_before:
                if not reading.usable:
                    return None
                pose = reading.yaw.value, reading.pitch.value
                wanted = pose if pending is None else (pending.yaw + pending.dx * pending.yaw_gain,
                                                       pending.pitch + pending.dy * pending.pitch_gain)
                near = (abs(angle_difference(wanted[0], pose[0])) <= self.aim_limits.tolerance
                        and abs(wanted[1] - pose[1]) <= self.aim_limits.tolerance)
                if near or pose == last and reading.captured_at > pending.not_before + self.look_settle:
                    self._quick_reading = reading
                    proof = self._turn_start(reading)
                    if proof is None or pending is None:
                        return proof
                    # Image distincte, prise après la fin du mouvement (``captured_at``) : elle suit la décision.
                    return replace(proof, observation=replace(proof.observation, seq=pending.after_seq + 1))
                last = pose
            self._pause(0.004)
        return None

    def _break_turn(self, block, before, ended_at, fresh_hand=False, held=None):
        """Regard vers ``block`` (candidat suivant, déjà contrôlé par le but) dès le cassage prouvé. La lecture complète
        qui prouve la rotation confirme aussi la vue de jeu et la main ; l'appui suivant repasse par ``target`` et
        ``break_block``. Un regard refusé ou imparfait n'est pas un échec du cassage. ``block`` ``None`` : le
        suivant est déjà visé, seule la lecture complète est faite.

        Enchaînement rapide (``_quick_tracker``) : des lectures réduites prouvent la rotation et servent de départ au
        pas suivant (``_adopt``), sans lecture complète. La main rendue est celle lue pendant l'appui (``fresh_hand``),
        sinon inconnue : un outil cassé par ce bloc est vu à l'appui suivant.

        ``held`` : résultat de ``_held_turn``. Le mouvement est déjà émis : il reste à le prouver (et à le corriger) ;
        interrompu en route, le regard repart d'une lecture neuve."""
        tracker = self._quick_tracker()
        self._quick_reading = None
        options = {} if tracker is None else {"quick": tracker}
        reading = before.reading
        yaw, pitch = (0.0, 0.0) if block is None else reachable_angles(reading.position, block, reading.yaw)
        if block is not None and abs(pitch) <= PITCH_LIMIT:
            self.break_turned = True
            try:
                if held is None:
                    options["start"] = self._turn_start(self._turn_reading)
                elif held[0] is not None:
                    options["moved"] = held
                else:
                    self._pause(self.look_settle)
                look = self.look_by(to=(yaw, pitch), **options)
                self._journal("decision", "break_block", "turned", f"Regard vers le bloc suivant : {look.status}.")
            except (Stopped, InputAborted):
                raise
            except (InputRefused, Uncertain) as error:
                self._journal("decision", "break_block", "turn_refused", str(error), act=False)
        if tracker is not None and self._adopt(self._quick_reading) is not None:
            hotbar = getattr(self.observer.last_read, "hotbar", None)
            self._break_final_hand = hotbar.main_hand if fresh_hand and hotbar is not None else None
            return
        read = self.observer.last_read
        if read is None or read.observation.captured_at <= ended_at:
            read = self._read_for_maintenance(not_before=ended_at)
        if not self._game_view(read):
            raise Uncertain("break_block : vue de jeu non relue après le regard : relire sans renvoyer.")
        hotbar = getattr(read, "hotbar", None)
        self._break_final_hand = None if hotbar is None else hotbar.main_hand

    def _break_final(self, ended_at):
        """``FinalReading`` d'une lecture complète distincte (postérieure à la fin de l'appui) ; ``None`` si illisible.
        L'identifiant du bloc visé vient d'une lecture réduite qui suit, valable seulement pour le même bloc."""
        try:
            read = self.observer.observe_report(not_before=ended_at)
        except Uncertain:
            return None
        observation, f3 = read.observation, read.f3
        screen = GAME_VIEW if observation.interface.ok and observation.interface.value is Interface.WORLD else "autre"
        known = f3.target_block.ok
        block = None if not known or f3.target_block.value is None else tuple(f3.target_block.value)
        target_id = None
        if block is not None:
            try:
                after = self._tracker.read()
            except Uncertain:
                after = None
            if (after is not None and after.usable and after.target_block.ok and after.target_id.ok
                    and after.target_block.value is not None and tuple(after.target_block.value) == block):
                target_id = after.target_id.value
        hotbar = getattr(read, "hotbar", None)
        self._break_final_hand = None if hotbar is None else hotbar.main_hand
        return FinalReading(screen, f3.position.value if f3.position.ok else None, f3.yaw.value if f3.yaw.ok else None,
                            f3.pitch.value if f3.pitch.ok else None, block, target_id, known)

    def _break_tool_change(self, result, held):
        """Objet tenu avant l'appui (``held``) et après (main principale de la lecture complète finale, seulement si
        lue ``ok``) : champs additifs ``held``, ``held_after`` et ``tool_broken`` du résultat (``tool_change``).
        Journalise un outil cassé ou un autre changement d'objet tenu (sans conclusion). L'apprentissage n'en dépend
        pas : le temps mesuré et le contexte de l'objet obtenu restent ceux de l'objet tenu **avant** l'appui."""
        hand = getattr(self, "_break_final_hand", None)
        known = hand is not None and hand.ok
        after = held_name(known, hand.value if known else None)
        broken = tool_change(held, after)
        if broken:
            self._journal("verification", "break_block", "tool_broken",
                          f"Main vide après l'appui (avant : {held}) : outil cassé probable ; temps et objet obtenu "
                          "appris pour l'objet tenu avant l'appui.")
        elif broken is False and after != held:
            self._journal("verification", "break_block", "held_changed",
                          f"Objet tenu changé pendant l'appui ({held} -> {after}) : aucune conclusion.")
        return replace(result, held=held, held_after=after, tool_broken=broken)

    def _break_proven(self, action, after):
        """Effet de ``break_block`` : ``broken`` et ``not_broken`` sont des effets connus (le bloc a disparu ou est
        prouvé toujours là : rien en attente ; ``Engine`` rend ``failed`` pour ``not_broken``) ; ``uncertain``, ou un
        appui interrompu sans résultat, reste en attente et se réconcilie par relecture seule : le bloc visé n'est
        plus la cible dans une lecture postérieure, sauf s'il avait été vu rétabli. Jamais de renvoi."""
        target = tuple(action.target)
        result = self.last_break
        if result is not None and (result.position != target or result.block != action.item):
            result = None
        if result is not None and result.status in ("broken", "not_broken"):
            return
        read = self.observer.last_read
        f3 = None if read is None else getattr(read, "f3", None)
        interface = None if read is None else read.observation.interface
        view = interface is not None and interface.ok and interface.value is Interface.WORLD
        if (result is not None and result.reason == "reverted") or target in self.reverted_blocks:
            raise Uncertain("Le bloc est réapparu après avoir été vu cassé : effet incertain, aucune relance.")
        if (not view or f3 is None or read.observation.seq != after.tick or not f3.target_block.ok
                or self.suspended is not None):
            raise Uncertain("Cassage non prouvé : lecture postérieure illisible ou hors vue de jeu ; relire.")
        if f3.target_block.value is not None and tuple(f3.target_block.value) == target:
            raise Uncertain("Cassage non prouvé : le bloc visé est toujours la cible ; relire, aucun renvoi.")
        reason = "reconciled" if result is None else f"{result.reason}_reconciled"
        self.last_break = BreakResult("broken", reason, result.released if result is not None else "unknown", target,
                                      action.item, expected_drop=None if result is None else result.expected_drop,
                                      duration=0.0 if result is None else result.duration,
                                      timing_source="default" if result is None else result.timing_source,
                                      drop="unknown" if result is None else result.drop,
                                      held="unknown" if result is None else result.held,
                                      held_after="unknown" if result is None else result.held_after,
                                      tool_broken=None if result is None else result.tool_broken)

    # -- survie : manger, frapper une entité (docs/monde-survie.md S7, S8, lot B) ------------------------------------
    # Capacités internes. Primitives du cassage réutilisées sans changement (lecture récente ``_break_read``, maintien
    # surveillé ``hold_during``, suiveur de F3) ; chaque entrée est suivie d'une lecture complète distincte.

    def fish_report(self):
        """Champ additif ``fish`` : compte rendu du dernier lancer, ou ``None``."""
        return self.last_fish or None

    def potion_report(self):
        """Champ additif ``potion`` : compte rendu de la dernière potion ou lecture d'effets (D1), ou ``None``."""
        return None if self.last_potion is None else dict(self.last_potion)

    def eat_report(self):
        """Compte rendu additif ``eat`` du dernier repas, ou ``None``."""
        return None if self.last_eat is None else self.last_eat.to_dict()

    def attack_report(self):
        """Compte rendu additif ``attack`` du dernier clic d'attaque, ou ``None``."""
        return None if self.last_attack is None else self.last_attack.to_dict()

    def _game_view(self, read):
        interface = None if read is None else read.observation.interface
        return interface is not None and interface.ok and interface.value is Interface.WORLD

    def _attack_offered(self):
        """``attack_entity`` : permission ``fighting`` de la session et vue de jeu prouvée par la dernière lecture."""
        return self.fighting is not None and self._game_view(self.observer.last_read)

    def _survival_request(self, action):
        """Refus avant toute entrée qui ne demande aucune lecture : permission absente (``attack_entity``), effet en
        attente, raccourci effectif inconnu. Rend le code de ``key.use`` (``eat``) ou de ``key.attack``."""
        if action.label in ("attack_entity", "fight_entity") and self.fighting is None:
            raise InputRefused("fighting_not_permitted", "Aucune permission fighting dans la session : aucune entrée.")
        if self.suspended is not None or self.stack_pending is not None or self.batch_pending is not None:
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        if not isinstance(action.item, str):
            raise InputRefused("invalid_plan", f"{action.label} sans objet ni entité.")
        return resolve_binding(self.observer.profile, "key.use" if action.label == "eat" else "key.attack")

    def _reduced_debug(self, read):
        profile, f3 = self.observer.profile, getattr(read, "f3", None)
        reduced = getattr(profile, "reduced_debug_info", None)
        return bool(reduced is not None and reduced.ok and reduced.value is True
                    or f3 is not None and any(problem.code == "reduced_debug_info" for problem in f3.problems))

    def _vitals_for(self, read, before):
        """Constantes de la lecture ``read`` : celles de ``before`` (même lecture), sinon celles que l'observation de
        ``read`` publie pour le moteur ; ``None`` si inconnues (jamais devinées)."""
        if before is not None and read.observation.seq == getattr(before, "tick", None):
            return vitals_of(before)
        to_engine = getattr(read.observation, "to_engine", None)
        if to_engine is None:
            return None
        try:
            return vitals_of(to_engine(now=self.inputs.clock(), max_age=1.5))
        except (Uncertain, TypeError, ValueError):
            return None

    def _eat(self, action, before):
        """``eat`` : vue de jeu, faim lue sous 20, aliment prudent tenu (sinon ``food_not_held`` : l'appelant enchaîne
        ``hold_item``) ; maintien de ``key.use`` borné à ``eat_seconds`` par ``hold_during`` (garde de la fenêtre, du
        focus et de F8 ; relâché si F3 devient illisible plus de ``blind_max`` s ou si le joueur est déplacé), puis
        lecture distincte et ``prove_eat``. Effet absent prouvé : échec (``effect_absent``), rien en attente ;
        incertain : en attente. Jamais de second maintien."""
        self.last_eat = None
        self._internal_request(action)
        code = self._survival_request(action)
        read = self._break_read(before)
        screen = GAME_VIEW if self._game_view(read) else "autre"
        held = held_from_hotbar(getattr(read, "hotbar", None))
        vitals = self._vitals_for(read, before)
        try:
            eat_check(screen=screen, vitals=vitals, held=held, item=action.item)
        except SurvivalRefused as refusal:
            raise InputRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
        f3 = getattr(read, "f3", None)
        start = f3.position.value if f3 is not None and f3.position.ok else None
        limits, clock = self.break_limits, self.inputs.clock
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)
        self._eat_before = (action.item, vitals, held)
        state = {"released": "done", "blind_since": None}
        deadline = clock() + self.eat_seconds

        def step():
            now = clock()
            if now >= deadline:
                return None
            try:
                reading = self._tracker.read()
            except Uncertain:
                reading = None
            if reading is None or not reading.usable:
                state["blind_since"] = state["blind_since"] if state["blind_since"] is not None else now
                if now - state["blind_since"] > limits.blind_max:
                    state["released"] = "view_lost"
                    return None
            else:
                state["blind_since"] = None
                if start is not None and math.dist(reading.position.value, start) > limits.position_tolerance:
                    state["released"] = "moved"
                    return None
            self.inputs.sleep(max(0.0, min(0.05, deadline - clock())))
            return {code}
        started = clock()
        try:
            report = self.inputs.hold_during((code,), step, max_seconds=self.eat_seconds + 1.0, label="eat")
        except InputAborted as error:
            self._journal("aborted", "eat", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        duration = report.ended_at - started
        self._journal("input", "eat", state["released"], f"key.use relâchée ({state['released']}) après "
                      f"{duration:.2f} s.", at=report.ended_at)
        self._pause(EAT_SETTLE)
        after, read_after = self._read_after(report.ended_at)
        held_after = None if read_after is None else held_from_hotbar(getattr(read_after, "hotbar", None))
        result = prove_eat(vitals, after, item=action.item, held_before=held, held_after=held_after,
                           released=state["released"], duration=duration)
        self.last_eat = result
        self._journal("verification", "eat", result.reason, f"{result.status} : faim {result.food_before} -> "
                      f"{result.food_after}, quantité {result.count_before} -> {result.count_after}.")
        if result.status == "failed":
            raise EatAbsent(f"eat_absent : faim et quantité tenue inchangées ({result.released}) : rien n'a été "
                            "mangé ; rien n'est en attente.")
        if result.status != "confirmed":
            raise Uncertain(f"eat non prouvé ({result.reason}) : relire sans renvoyer.")

    def _read_after(self, ended_at):
        """Observation du moteur et lecture complète distinctes, postérieures à ``ended_at`` ; ``(None, None)`` si
        illisibles."""
        try:
            observation = self.observer.observe(not_before=ended_at)
        except Uncertain:
            return None, None
        return observation, self.observer.last_read

    def _eat_proven(self, action, after):
        """Repas prouvé par ``_eat`` ; sinon (maintien interrompu, réconciliation) preuve par relecture seule de la
        faim et de l'objet tenu de ``after`` contre la lecture d'avant le maintien. Effet absent prouvé : effet connu
        (rien en attente, compte rendu ``eat`` en échec)."""
        result = self.last_eat
        if result is not None and result.item == action.item and result.status in ("confirmed", "failed"):
            return
        if self._eat_before is None or self._eat_before[0] != action.item:
            raise Uncertain("Repas non prouvé : aucune lecture d'avant le maintien ; relire, aucun renvoi.")
        _, vitals, held = self._eat_before
        read = self.observer.last_read
        if read is None or read.observation.seq != after.tick:
            raise Uncertain("Repas non prouvé : lecture postérieure introuvable ; relire, aucun renvoi.")
        proof = prove_eat(vitals, after, item=action.item, held_before=held,
                          held_after=held_from_hotbar(getattr(read, "hotbar", None)),
                          released=result.released if result is not None else "unknown")
        if proof.status == "uncertain":
            raise Uncertain(f"Repas non prouvé ({proof.reason}) : relire, aucun renvoi.")
        self.last_eat = replace(proof, reason=f"{proof.reason}_reconciled")

    def _attack(self, action, before):
        """``attack_entity`` : permission ``fighting``, vue de jeu, F3 complet, entité visée lue égale à l'entité
        demandée et autorisée (``check_attack``) ; un seul appui court de ``key.attack`` par ``hold_during`` (relâché
        sur tous les chemins), stabilisation, lecture complète distincte et ``prove_attack``. Le résultat (``gone``,
        ``still_targeted``, ``uncertain``) est un compte rendu : rien n'est en attente, aucune relance."""
        self.last_attack = None
        self._internal_request(action)
        code = self._survival_request(action)
        read = self._break_read(before)
        field_ = getattr(getattr(read, "f3", None), "target_entity", None)
        known = field_ is not None and field_.ok
        try:
            check_attack(permissions=self.fighting, screen=GAME_VIEW if self._game_view(read) else "autre",
                         reduced_debug=self._reduced_debug(read), target_entity=field_.value if known else None,
                         target_known=known, entity=action.item)
        except SurvivalRefused as refusal:
            raise InputRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
        clock = self.inputs.clock
        deadline = clock() + ATTACK_PRESS_SECONDS

        def step():
            left = deadline - clock()
            if left <= 0:
                return None
            self.inputs.sleep(min(0.01, left))
            return {code}
        started = clock()
        try:
            report = self.inputs.hold_during((code,), step, max_seconds=1.0, label="attack_entity")
        except InputAborted as error:
            self._journal("aborted", "attack_entity", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        self._journal("input", "attack_entity", "clicked", "Clic court de key.attack émis.", at=report.ended_at)
        self._pause(ATTACK_SETTLE)
        try:
            final = self.observer.observe_report(not_before=report.ended_at)
        except Uncertain:
            final = None
        seen = None if final is None else getattr(getattr(final, "f3", None), "target_entity", None)
        self.last_attack = prove_attack(
            action.item, screen=GAME_VIEW if final is not None and self._game_view(final) else "autre",
            target_known=seen is not None and seen.ok, target_entity=seen.value if seen is not None and seen.ok
            else None, duration=report.ended_at - started)
        self._journal("verification", "attack_entity", self.last_attack.reason, self.last_attack.status)

    def _attack_proven(self, action):
        """Le clic est un compte rendu, jamais un effet en attente : un clic interrompu sans résultat est rendu
        ``uncertain`` (réconcilié par relecture seule, aucune relance)."""
        if self.last_attack is None or self.last_attack.entity != action.item:
            self.last_attack = AttackResult("uncertain", "reconciled", action.item)

    # -- combat enchaîné (docs/monde-survie.md, lot C) ----------------------------------------------------------------
    # ``fight_entity`` : décisions pures de ``minecraftia.combat`` ; chaque coup = lecture complète récente montrant
    # l'entité demandée, un appui court de key.attack (comme ``attack_entity``), recharge gardée, lecture distincte.

    def fight_report(self):
        """Compte rendu additif ``fight`` du dernier combat enchaîné, ou ``None``."""
        return None if self.last_fight is None else self.last_fight.to_dict()

    def _recoiled(self, before, after):
        """Le joueur a-t-il été déplacé (recul) entre deux observations du moteur ? Faux si une position manque."""
        first = getattr(getattr(before, "reading", None), "position", None)
        last = getattr(getattr(after, "reading", None), "position", None)
        return first is not None and last is not None and math.dist(first, last) > POSITION_ERROR

    def _fight_sight(self, read):
        """``Sight`` d'une lecture complète (``None`` : illisible)."""
        if read is None:
            return Sight(False, False, None)
        seen = getattr(getattr(read, "f3", None), "target_entity", None)
        known = seen is not None and seen.ok
        age = self.inputs.clock() - read.observation.captured_at
        return Sight(self._game_view(read), known, seen.value if known else None, self._vitals_for(read, None),
                     0 <= age <= self.break_limits.max_observation_age)

    def _fight_read(self, not_before):
        try:
            return self.observer.observe_report(not_before=not_before)
        except Stopped:
            raise
        except Uncertain:
            return None

    def _fight_click(self, code):
        """Un appui court de ``key.attack`` (relâché sur tous les chemins) ; rend la fin de l'appui."""
        clock = self.inputs.clock
        deadline = clock() + ATTACK_PRESS_SECONDS

        def step():
            left = deadline - clock()
            if left <= 0:
                return None
            self.inputs.sleep(min(0.01, left))
            return {code}
        report = self.inputs.hold_during((code,), step, max_seconds=1.0, label="fight_entity")
        self.last_input = report
        return report.ended_at

    def _fight_wait(self, seconds):
        """Recharge entre deux coups, gardée (arrêt d'urgence, fenêtre) par pas courts ; aucune entrée."""
        deadline = self.inputs.clock() + seconds
        while True:
            self.guard()
            left = deadline - self.inputs.clock()
            if left <= 0:
                return
            self._pause(min(0.05, left))

    def _fight_weapon(self, action, read, before):
        """Choix de l'arme (``combat.choose_weapon``) sur la barre lue ; changement par ``hold_item`` (même circuit et
        même preuve). Rend ``(compte rendu, objet tenu)``. Un refus de ``hold_item`` sans entrée garde l'objet tenu."""
        hotbar = getattr(read, "hotbar", None)
        hand = None if hotbar is None else hotbar.main_hand
        held_known = hand is not None and hand.ok
        held = hand.value if held_known else None
        items = None
        if hotbar is not None and getattr(hotbar, "slots", None):
            items = [slot.item.value for slot in hotbar.slots if slot.item.ok and slot.item.value is not None]
        choice = choose_weapon(held_known=held_known, held=held, items=items, tags=self._tags(),
                               enabled=action.kind != "keep_weapon")
        report = {**choice.to_dict(), "changed": False}
        if choice.status != "change":
            return report, held
        hold = Action("hold_item", item=choice.item, seconds=0.0)
        try:
            self._hold_item(hold, before)
        except InputAborted:
            raise
        except InputRefused as refusal:
            self._journal("decision", "fight_entity", "weapon_kept", f"hold_item refusé ({refusal.code}) : objet tenu "
                          "gardé.")
            return {**report, "status": "keep", "reason": f"hold_refused:{refusal.code}"}, held
        ended = self.last_hold.get("ended_at") or self.inputs.clock()
        after, _ = self._read_after(ended)
        if after is None:
            raise Uncertain("Arme non prouvée en main après hold_item : relire, aucun coup porté.")
        self._hold_proven(after)  # ``Uncertain`` : arme non prouvée, aucun coup
        self._journal("verification", "fight_entity", "weapon_held", f"{choice.item} en main (avant : {held}).")
        return {**report, "changed": True}, choice.item

    def _fight(self, action, before):
        """``fight_entity`` : mêmes refus que ``attack_entity`` avant toute entrée (``check_attack``), arme choisie,
        puis boucle bornée (``FightMachine``) : lecture complète récente, coup seulement si l'entité visée lue est
        l'entité demandée, recharge, lecture distincte ; sinon réacquisition par petits regards (``look_by``), une
        lecture après chacun. Le résultat est un compte rendu (rien en attente) ; un arrêt d'urgence ou une perte de
        focus après une entrée émise remonte comme entrée émise (effet ``uncertain`` réconcilié par relecture)."""
        self.last_fight = None
        self._internal_request(action)
        code = self._survival_request(action)
        try:
            limits = fight_limits(action.quantity, action.seconds)
        except Uncertain as error:
            raise InputRefused("invalid_plan", str(error)) from error
        read = self._break_read(before)
        field_ = getattr(getattr(read, "f3", None), "target_entity", None)
        known = field_ is not None and field_.ok
        try:
            check_attack(permissions=self.fighting, screen=GAME_VIEW if self._game_view(read) else "autre",
                         reduced_debug=self._reduced_debug(read), target_entity=field_.value if known else None,
                         target_known=known, entity=action.item)
        except SurvivalRefused as refusal:
            raise InputRefused(refusal.code, f"{refusal.code} : {refusal}") from refusal
        survival = self.__dict__.get("survival_limits")
        clock, started = self.inputs.clock, self.inputs.clock()
        vitals = self._vitals_for(read, before)
        machine = FightMachine(action.item, started, limits,
                               survival if isinstance(survival, SurvivalLimits) else DEFAULT_SURVIVAL,
                               health_before=points(vitals, "health"))
        state = {"emitted": False, "weapon": None}

        def finish(**fields):
            self.last_fight = machine.result(seconds=clock() - started, weapon=state["weapon"], **fields)
            self._journal("verification", "fight_entity", self.last_fight.reason,
                          f"{self.last_fight.status} : {machine.hits} coups, {machine.missed} non tirés, "
                          f"{machine.looks} regards.")
        try:
            state["weapon"], held = self._fight_weapon(action, read, before)
            state["emitted"] = state["weapon"]["changed"]
            interval = hit_interval(held, self._tags()) if self.fight_interval is None else self.fight_interval
            floor = self.last_input.ended_at if state["emitted"] and self.last_input is not None else 0.0
            while True:
                sight = self._fight_sight(self._fight_read(floor))
                decision = machine.decide(sight, clock())
                if decision == "stop":
                    break
                if decision == "reread":
                    continue
                if decision == "hit":
                    state["emitted"] = True
                    floor = self._fight_click(code)
                    machine.hit()
                    self._journal("input", "fight_entity", "hit", f"Coup {machine.hits} émis.", at=floor)
                    self._fight_wait(interval - ATTACK_PRESS_SECONDS)
                    continue
                floor = self._fight_reacquire(machine, sight, floor, state)
        except (InputAborted, Stopped) as error:
            finish(status="uncertain", reason=error.code if isinstance(error, InputAborted) else "stopped")
            converted = self._fight_emitted(error, state["emitted"])
            if converted is error:
                raise
            raise converted from error
        except BaseException:
            finish(status="uncertain", reason="interrupted")
            raise
        finish()

    def _fight_reacquire(self, machine, sight, floor, state):
        """Recherche bornée de l'entité autour de la dernière orientation lue (``combat.reacquire_plan``) ; arrête dès
        que F3 la montre visée. Rend l'instant plancher de la lecture suivante."""
        read = self.observer.last_read
        f3 = getattr(read, "f3", None)
        if f3 is None or not (f3.yaw.ok and f3.pitch.ok):
            machine.search_end(["unknown"])
            return floor
        verdicts = []
        for yaw, pitch in reacquire_plan(f3.yaw.value, f3.pitch.value):
            look = self.look_by(to=(yaw, pitch))  # ``InputAborted`` remonte (arrêt, focus) après relâchement
            if look.impulses:
                state["emitted"] = True
            if look.status not in ("aligned", "unaligned"):
                machine.search_end(verdicts + ["unknown"])
                return floor
            floor = self.inputs.clock()
            verdict = machine.seen(self._fight_sight(self._fight_read(floor)), self.inputs.clock(),
                                   aligned=look.status == "aligned")
            if verdict in ("found", "stop"):
                return floor
            verdicts.append(verdict)
        machine.search_end(verdicts)
        return floor

    @staticmethod
    def _fight_emitted(error, emitted):
        """Erreur à relever : une entrée déjà émise pendant le combat (coup, regard, arme) rend l'effet possible, même
        si l'appui interrompu n'a lui-même rien émis (le moteur ne doit pas conclure « refusé sans entrée »)."""
        if not emitted or not isinstance(error, InputAborted) or error.emitted:
            return error
        return type(error)(error.code, str(error), emitted=True, completed=error.completed, ended_at=error.ended_at,
                           released=error.released, release_errors=error.release_errors)

    def _fight_proven(self, action):
        """Le combat est un compte rendu : rien en attente quand il se termine ; un combat interrompu est rendu
        ``uncertain`` (réconcilié par relecture seule, aucune relance)."""
        if self.last_fight is None or self.last_fight.entity != action.item:
            self.last_fight = FightResult("uncertain", "reconciled", action.item)
        elif self.last_fight.status == "uncertain" and not self.last_fight.reason.endswith("_reconciled"):
            self.last_fight = replace(self.last_fight, reason=f"{self.last_fight.reason}_reconciled")

    # -- tenir un objet (docs/monde-barre-rapide.md, lot D) -------------------------------------------------
    # Suite bornée, chaque étape prouvée par une lecture distincte avant la suivante : (a) ``plan_hold`` sur la barre
    # lue en vue de jeu ; (b) au besoin, ``key.inventory`` puis lecture garée de l'inventaire ; (c) prise et pose de la
    # pile entière (``split_slots`` : prise puis pose par clics gauches gardés, preuve par lecture complète) ; (d)
    # Échap et retour en vue de jeu ; (e) ``key.hotbar.N`` ; (f) preuve finale par ``effect_proven``. Jamais de renvoi.

    def _hold_tags(self, intent):
        """``BlockTags`` des jars (``for_block`` seulement) ; ``None`` si illisibles (``tool_unknown``)."""
        if intent.for_block is None:
            return None
        try:
            return self._load_tags()
        except (Uncertain, OSError, ValueError) as error:
            self._journal("decision", "hold_item", "tags_unreadable", f"Tags illisibles : {error}", act=False)
            return None

    def _hold_open_plan(self):
        """Impulsion de ``key.inventory`` du profil (jamais supposée) ; ``InputRefused`` sinon."""
        return self.planner(Action("open_inventory", seconds=0.0), None)

    def _hold_request(self, action):
        """Refus avant toute entrée de ``hold_item`` : vue de jeu, barre lue, raccourcis résolus, plan faisable.
        Rend ``(intention, plan, tags)`` ; un plan ``unknown`` annonce le chemin par l'inventaire."""
        read = self.observer.last_read
        interface = None if read is None else read.observation.interface
        if interface is None or not interface.ok or interface.value is not Interface.WORLD:
            raise InputRefused("not_world_view", "Tenir un objet exige la vue de jeu prouvée : aucune entrée.")
        hotbar = getattr(read, "hotbar", None)
        if hotbar is None or not hotbar.selected.ok or type(hotbar.selected.value) is not int:
            raise InputRefused("hotbar_unreadable", "Barre rapide ou case choisie non lue : aucune entrée.")
        intent = HoldIntent(item=action.item, for_block=action.kind, allow_empty_hand=self.hold_allow_empty_hand,
                            free_slot=action.quantity)
        tags = self._hold_tags(intent)
        try:
            plan = plan_hold(intent, hotbar, tags)
        except Uncertain as error:
            raise InputRefused("invalid_request", str(error)) from error
        if plan.status == "unavailable" or (plan.status == "unknown"
                                            and plan.reason not in ("hotbar_unreadable", "inventory_needed")):
            raise InputRefused(plan.reason, f"Objet non tenable ({plan.status} : {plan.reason}) : aucune entrée."
                               + self._full_hotbar_advice(plan.reason, hotbar))
        if self.planner is None:
            raise InputRefused("not_qualified", "Aucun planificateur d'entrées pour hold_item (ScreenControl).")
        if plan.status == "unknown":
            self._hold_open_plan()
        if plan.status not in ("held", "empty_hand"):
            self._hotbar_request(Action("select_hotbar", quantity=plan.slot or 0, seconds=0.0))  # raccourcis résolus
        return intent, plan, tags

    def _hold_item(self, action, before):
        self._internal_request(action)
        intent, plan, tags = self._hold_request(action)
        self.last_hold = {"slot": None, "item": None, "ended_at": None, "proven": False}
        if plan.status == "unknown":
            plan = self._hold_through_inventory(intent, tags)
        self.last_hold.update(slot=plan.slot, item=plan.item)
        if plan.status in ("held", "empty_hand"):
            self._journal("decision", "hold_item", plan.status, "Rien à faire : déjà en main.")
        else:
            report = self._hold_select(plan.slot)
            self.last_hold["ended_at"] = None if report is None else report.ended_at
        self.last_hold["proven"] = True

    def _hold_select(self, slot):
        """``key.hotbar.N`` du profil sur la dernière lecture de vue de jeu ; ``None`` si la case est déjà choisie."""
        plan, current = self._hotbar_request(Action("select_hotbar", quantity=slot, seconds=0.0))
        if current == slot:
            return None
        try:
            report = self.inputs.run(plan)
        except InputAborted as error:
            self._journal("aborted", "hold_item", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        self._journal("input", "hold_item", "pressed", "Touche de la case émise.", at=report.ended_at)
        self._pause(self.hotbar_settle)
        return report

    def _hold_read_menu(self, floor):
        """Lecture complète de l'inventaire, curseur garé : ``(lecture, MenuView)`` ; ``InputRefused`` sinon."""
        from runtime import screen_batch
        return screen_batch.Batch(self, "hold_item").read_parked(not_before=floor)

    def _hold_through_inventory(self, intent, tags):
        """Ouvre l'inventaire, relit la barre dans ses cases, déplace au besoin la pile, le referme. Rend le plan final
        (``held``, ``select`` ou ``empty_hand``) ; ``InputRefused`` si rien n'est tenable et que la vue de jeu est
        retrouvée, ``Uncertain`` pour toute entrée émise sans preuve."""
        hotbar = self.observer.last_read.hotbar
        try:
            opened = self.inputs.run(self._hold_open_plan())
        except InputAborted as error:
            self._journal("aborted", "hold_item", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = opened
        self._journal("input", "hold_item", "inventory_opened", "key.inventory émise.", at=opened.ended_at)
        floor = opened.ended_at + INVENTORY_SETTLE + NOT_BEFORE_MARGIN
        read = view = None
        for count in range(1, self.max_rereads + 1):
            self._pause(floor - self.inputs.clock() if count == 1 else self.reread_delay)
            try:
                read, view = self._hold_read_menu(floor)
            except Stopped:
                raise
            except InputRefused as error:
                if getattr(error, "emitted", False):
                    raise Uncertain(f"Inventaire : entrée émise sans preuve ({error}) : aucun renvoi.") from error
                self._journal("read_failed", "hold_item", error.code, str(error))
                continue
            if read.observation.captured_at > opened.ended_at:
                break
            read = view = None
        if view is None or view.kind is not Interface.INVENTORY:
            raise Uncertain("Inventaire non prouvé ouvert après key.inventory : aucun renvoi, rien n'est fermé.")
        if view.cursor_empty is not True:
            raise InputRefused("carried_stack", "carried_stack : une pile est portée, jamais lâchée ; inventaire "
                                                "laissé au joueur.")
        menu = read.observation.menu
        try:
            plan = plan_hold(intent, hotbar, tags, inventory=menu)
        except Uncertain as error:
            self._hold_leave(InputRefused("invalid_request", str(error)))
        if plan.status in ("unavailable", "unknown"):
            reason = plan.reason if plan.status == "unavailable" or plan.reason != "hotbar_unreadable" \
                else "hotbar_unreadable"
            refusal = InputRefused(reason, f"Objet non tenable après lecture de l'inventaire : {reason}."
                                   + self._full_hotbar_advice(reason, hotbar, menu))
            if reason in ("hotbar_full", "inventory_full"):  # refus structuré additif (QB2) : le texte reste inchangé
                refusal.hotbar = {"reason": reason, "slots": hotbar_cells(hotbar, menu),
                                  "selected": hotbar.selected.value if hotbar.selected.ok else None}
            self._hold_leave(refusal)
        if plan.status in ("from_inventory", "make_room"):
            self.proven_menu = None
            plan = self._hold_move(plan, menu)
            read, view = self.proven_menu or (None, None)
        self._hold_close()
        # L'inventaire vient d'être lu en entier : il sert de référence au ramassage, sans rouvrir le menu.
        from runtime.screen_inventory import menu_complete, menu_reading

        if menu_complete(view):
            self.last_inventory = menu_reading(read, view)
        return plan

    @staticmethod
    def _full_hotbar_advice(reason, hotbar, menu=None):
        """Texte pour l'agent local quand la barre ou l'inventaire est plein (QB2) : contenu des neuf cases et la suite
        possible. L'agent local choisit la case à libérer ; la manageuse n'a pas à le faire."""
        if reason not in ("hotbar_full", "inventory_full"):
            return ""
        summary = hotbar_summary(hotbar, menu)
        if reason == "inventory_full":
            return (f" Cases de la barre : {summary}. L'inventaire principal n'a aucune case vide pour ranger "
                    "l'objet de la case à libérer : libérer de la place d'abord.")
        return (f" Cases de la barre : {summary}. Choisir la case à libérer (0 à 8) et relancer hold_item avec "
                "free_slot = cette case : son objet sera rangé dans une case vide de l'inventaire principal.")

    def _hold_move(self, plan, menu):
        """Prise et pose de la pile entière de ``plan.source`` dans la case ``plan.slot`` de la barre (la case ``n`` du
        menu d'inventaire est l'indice ``37 + n``). Rend le plan ``select`` suivant. Sans clic émis : refus après
        fermeture ; effet non prouvé : ``Uncertain`` et menu laissé tel quel. Barre pleine avec case à libérer
        (``plan.evict_to``, QB2) : la pile de la case ``plan.slot`` est d'abord rangée dans la case vide
        ``evict_to`` de l'inventaire principal (prise et pose prouvées, comme pour la pile voulue) ; un échec de la
        seconde étape après la première est toujours incertain (l'état a changé)."""
        moved = False
        if plan.evict_to is not None:
            evicted = slot_state(menu.slots[HOTBAR_MENU_OFFSET + plan.slot])
            result = self.split_slots(HOTBAR_MENU_OFFSET + plan.slot, evicted.count, (plan.evict_to,))
            self._hold_check_move(result, f"rangement de {evicted.item} x{evicted.count} dans l'inventaire", False)
            self._journal("verification", "hold_item", "slot_freed",
                          f"{evicted.item} x{evicted.count} rangé dans l'inventaire : case {plan.slot} libre.")
            moved = True
        if plan.source is None:  # main vide : la case libérée est la case à choisir
            return HoldPlan("select", None, plan.slot, reason="empty_hand")
        state = slot_state(menu.slots[plan.source])
        result = self.split_slots(plan.source, state.count, (HOTBAR_MENU_OFFSET + plan.slot,))
        self._hold_check_move(result, "pile voulue", moved)
        self._journal("verification", "hold_item", "stack_moved", f"{state.item} x{state.count} dans la barre.")
        return HoldPlan("select", plan.item, plan.slot)

    def _hold_check_move(self, result, what, changed):
        """Issue d'un déplacement de pile : ``done`` passe ; sinon refus (aucun clic, rien n'a changé avant) ou
        incertitude, menu laissé tel quel quand l'état n'est pas prouvé."""
        if result.status == "done":
            return
        if result.status == "refused" and result.clicks == 0 and not changed:
            self._hold_leave(InputRefused(result.reason, result.detail or f"Pile non déplaçable : {result.reason}."))
        if result.status in ("restored", "absent") and not changed:  # état d'avant prouvé de nouveau, curseur vide
            self._hold_leave(Uncertain(f"Pile non déplacée ({result.status} : {result.reason}) : aucun renvoi."))
        raise Uncertain(f"Pile non prouvée déplacée ({what} : {result.status} : {result.reason}) : menu laissé tel "
                        "quel, aucun renvoi.")

    def _hold_leave(self, failure):
        """Referme l'inventaire ouvert par ``hold_item`` (curseur prouvé vide) puis lève ``failure`` ; si la vue de jeu
        n'est pas prouvée de nouveau, ``Uncertain``."""
        try:
            self._hold_close()
        except Stopped:
            raise
        except (InputRefused, Uncertain) as error:
            raise Uncertain(f"{failure} ; fermeture de l'inventaire non prouvée : {error}") from error
        raise failure

    def _hold_close(self):
        """Échap (``close`` du planificateur) puis lecture distincte : la vue de jeu est de retour (barre lue)."""
        plan = self.planner(Action("close", seconds=0.0), None)
        try:
            report = self.inputs.run(plan)
        except InputAborted as error:
            self._journal("aborted", "hold_item", error.code, f"entrée émise : {error.emitted} ; {error}")
            raise
        self.last_input = report
        self._journal("input", "hold_item", "inventory_closed", "Fermeture émise.", at=report.ended_at)
        floor = report.ended_at + HOLD_CLOSE_SETTLE + NOT_BEFORE_MARGIN
        for count in range(1, self.max_rereads + 1):
            self._pause(floor - self.inputs.clock() if count == 1 else self.reread_delay)
            read = self._read_for_maintenance(not_before=floor)
            if read is None or read.observation.captured_at <= report.ended_at:
                continue
            interface = read.observation.interface
            hud = getattr(read, "hud", None)
            if (interface.ok and interface.value is Interface.WORLD and hud is not None and hud.selected.ok
                    and type(hud.selected.value) is int):
                return read
        raise Uncertain("Retour en vue de jeu non prouvé après la fermeture : aucun renvoi.")

    def _hold_proven(self, after):
        """Lecture distincte postérieure : case choisie = case prévue ; objet tenu concordant s'il est identifié (sinon
        l'identité vient de la lecture du menu ou de la barre qui a fondé le plan). ``Uncertain`` hors du fait."""
        state, read = self.last_hold, self.observer.last_read
        if state is None or not state["proven"] or self.suspended is not None:
            raise Uncertain("L'objet tenu n'est pas prouvé : aucune suite d'entrées aboutie suivie par la session.")
        hud = None if read is None else getattr(read, "hud", None)
        if hud is None or not hud.selected.ok or read.observation.seq != after.tick:
            raise Uncertain("Case choisie illisible dans la lecture postérieure : suspension, aucun renvoi.")
        if state["ended_at"] is not None and read.observation.captured_at <= state["ended_at"]:
            raise Uncertain("La lecture ne suit pas l'appui : relire, aucun renvoi.")
        if hud.selected.value != state["slot"]:
            raise Uncertain("Autre case choisie que celle prévue : suspension, aucun renvoi.")
        hotbar = getattr(read, "hotbar", None)
        held = None if hotbar is None else hotbar.main_hand
        if held is not None and held.ok and held.value != state["item"]:
            raise Uncertain("L'objet tenu lu n'est pas celui prévu : suspension, aucun renvoi.")

    # -- tronçon de marche (docs/deplacement.md, N2) --------------------------------------------------------

    def _walk(self, action, before):
        """``walk_segment`` : mode choisi sur la carte (accroupi si le terrain est inconnu ; refus si une case connue du
        trajet est un trou ou un obstacle), regard tourné vers l'arrivée par ``look_by`` (même circuit que
        ``target``), puis ``ScreenWalker`` (maintien surveillé, arrêt constaté, preuve par lecture complète). La
        carte du terrain de la session s'enrichit à chaque lecture."""
        self._internal_request(action)
        self.last_walk, self.last_sweep = None, None
        position = before.reading.position
        end = (action.target[0], action.target[2])
        view, ice = self._ground_view(before.reading), None
        if action.kind == "edge":  # passage de blocs sur la lave (B3) : seule exception à la marge, rejugée ici
            code = edge_refusal(self.terrain, self.fluids, position, end)
            if code is not None:
                raise InputRefused(code, f"{code} : passage sur la lave non prouvé d'ici, aucune entrée.")
            mode = SNEAKING
        else:
            try:
                mode = choose_mode(view, position, end, self.walk_calibration)
            except Uncertain as error:
                if not str(error).startswith("unknown_ground"):
                    raise InputRefused("route_unsupported", str(error)) from error
                mode = SNEAKING  # terrain inconnu : accroupi (le jeu retient au bord), jamais de pari debout
            ice = ice_under(view, position, end)
            if ice is not None:  # glace connue (DIF-03) : accroupi, avance relâchée d'après la vitesse lue
                code, mode = slide_refusal(view, position, end, self.walk_calibration), SNEAKING
                if code is not None:
                    raise InputRefused(code, f"{code} : la distance d'arrêt sur la glace touche un danger connu.")
        look = self.look_by(to=(heading((position[0], position[2]), end), WALK_PITCH), **self._quick_options())
        if look.status != "aligned":
            if look.impulses == 0:
                raise InputRefused(f"look_{look.status}", f"Regard vers le tronçon : {look.reason}.")
            raise Uncertain(f"Regard vers le tronçon non prouvé ({look.status} : {look.reason}) : relire.")
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)
        self._tracker.layout = None  # le regard a changé : lignes de F3 à repérer de nouveau
        walker = ScreenWalker(self.inputs, self._tracker, calibration=self.walk_calibration, terrain=self.terrain)
        try:
            result = walker.walk(end, mode) if ice is None else walker.walk(end, mode, ice=ice)
        except InputRefused:  # dont InputAborted : relâchement fait, motif du maintien
            raise
        except Uncertain as error:  # départ refusé par le marcheur : aucune touche de marche pressée
            raise InputRefused("walk_refused", str(error)) from error
        self.last_walk = result
        self._journal("verification", "walk_segment", result.reason,
                      f"Tronçon {result.mode} : {result.status} ({result.released}), {result.readings} lectures.")
        if result.status == "uncertain":
            raise Uncertain(f"Tronçon non prouvé ({result.reason}) : relire sans renvoyer.")
        if result.reason == "path_blocked" and action.kind != "edge":  # retenu au bord : aucun obstacle à chercher
            if not (result.mode == SNEAKING and self._look_ahead(position, end)):
                self._sweep(heading((position[0], position[2]), end))

    def _ground_view(self, reading):
        """Carte que la marche suit : celle du terrain, avec la marge de LAV-01 dès qu'une lave est connue dans cette
        dimension (``travel.walker_view``). Les colonnes déjà occupées par le corps en sont dispensées."""
        if self.fluids.dimension not in (None, getattr(reading, "dimension", None)):
            return self.terrain
        return walker_view(self.terrain, self.fluids, reading.position)

    def _step(self, action, before):
        """``step_segment`` : marche vers la colonne voisine (montée d'un bloc par saut, ou descente de 1 à
        ``MAX_DROP`` blocs), regard tourné vers l'arrivée par ``look_by`` puis ``ScreenWalker.step`` ; preuve par
        lecture complète (``prove_step``). Une chute de plus d'un bloc n'est tentée que si la carte de la session la
        prouve (``route.drop_clear`` : arrivée praticable, cases de chute vides) ; sinon refus sans entrée
        (``drop_too_high``, ``drop_unproven``)."""
        self._internal_request(action)
        self.last_walk, self.last_sweep = None, None
        position = before.reading.position
        end = (action.target[0], action.target[2])
        rise = round(action.target[1] - position[1])
        try:
            check_rise(rise)
        except Uncertain as error:
            raise InputRefused("drop_too_high" if rise < 0 else "walk_refused", str(error)) from error
        start = (math.floor(position[0]), round(position[1]), math.floor(position[2]))
        arrival = (math.floor(action.target[0]), round(action.target[1]), math.floor(action.target[2]))
        view = self._ground_view(before.reading)
        if view is not self.terrain and view.classify(arrival) == "hazard":
            raise InputRefused("hazard_on_path", "hazard_on_path : l'arrivée de la marche est dans la marge d'une lave "
                                                 "ou sur un danger connu.")
        if landing_refusal(view, start, arrival) is not None:
            raise InputRefused("ice_landing", "ice_landing : arrivée sur la glace sans distance d'arrêt libre.")
        if rise < -1:
            why = drop_clear(self.terrain, start, arrival)
            if why is not None:
                raise InputRefused("drop_too_high" if why == "drop_too_high" else "drop_unproven",
                                   f"{why}: chute de {-rise} blocs non prouvée par la carte.")
        look = self.look_by(to=(heading((position[0], position[2]), end), WALK_PITCH), **self._quick_options())
        if look.status != "aligned":
            if look.impulses == 0:
                raise InputRefused(f"look_{look.status}", f"Regard vers la marche : {look.reason}.")
            raise Uncertain(f"Regard vers la marche non prouvé ({look.status} : {look.reason}) : relire.")
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)
        self._tracker.layout = None
        walker = ScreenWalker(self.inputs, self._tracker, calibration=self.walk_calibration, terrain=self.terrain)
        try:
            result = walker.step(end, rise)
        except InputRefused:
            raise
        except Uncertain as error:
            raise InputRefused("walk_refused", str(error)) from error
        self.last_walk = result
        self._journal("verification", "step_segment", result.reason,
                      f"Marche d'un bloc ({'montée' if rise > 0 else 'descente'}) : {result.status} "
                      f"({result.released}), {result.readings} lectures.")
        if result.status == "uncertain":
            raise Uncertain(f"Marche d'un bloc non prouvée ({result.reason}) : relire sans renvoyer.")

    def _look_ahead(self, start, end):
        """Après un arrêt accroupi : le jeu retient peut-être le joueur au bord d'une eau ou d'un vide que la carte
        ignore, et le même tronçon serait redemandé. Un regard vers le sol de la première colonne non portée devant les
        pieds, lu en entier : bloc et fluide entrent dans les cartes. Vrai si ce sol manque (aucun obstacle à chercher).
        Aucune touche de marche ; un regard ou une lecture manqués n'apprennent rien."""
        try:
            place = self._tracker.read()
        except Uncertain:
            return False
        if not place.usable:
            return False
        x, y, z = place.position.value
        feet, yaw = floor_level(y), math.radians(heading((start[0], start[2]), end))
        ahead = next((cell for cell in ((math.floor(x - math.sin(yaw) * far), feet - 1,
                                         math.floor(z + math.cos(yaw) * far)) for far in LEDGE_REACH)
                      if self.terrain.classify((cell[0], feet, cell[2])) != "walkable"), None)
        if ahead is None:
            return False
        try:
            look = self.look_by(to=aim_angles((x, y, z), ahead))
        except InputAborted:
            raise
        except (InputRefused, Uncertain):
            return False
        self._tracker.layout = None  # le regard a changé : lignes de F3 à repérer de nouveau
        if look.status != "aligned":
            return False
        feed_fluids(self, getattr(getattr(self.observer, "last_read", None), "f3", None), time.time())
        try:
            reading = self._tracker.read()
            if reading.usable:
                self.terrain.record(reading, time.time(), eye_height=STANDING_EYE)
        except Uncertain:
            pass  # une sonde illisible ou incohérente n'apprend rien
        missing = (self.fluids.state(ahead) in (WATER, LAVA)
                   or self.terrain.classify((ahead[0], feet, ahead[2])) == "hole")
        self._journal("verification", "walk_segment", "look_ahead",
                      f"Arrêt accroupi : sol devant {'absent ou fluide' if missing else 'non prouvé absent'}.")
        return missing

    def _sweep(self, yaw):
        """Après un arrêt contre un obstacle : regard tourné de part et d'autre du tronçon (``SWEEP_OFFSETS``), une
        lecture réduite par direction, sonde intégrée à la carte. Aucune touche de marche ; le monde n'est pas modifié.
        Un regard non prouvé ou une lecture inutilisable arrête le balayage sans erreur (la marche est déjà jugée) ;
        un arrêt d'urgence ou une perte de focus (``InputAborted``) remonte."""
        started, looks, cells, why = time.monotonic(), 0, 0, "done"
        for offset in SWEEP_OFFSETS:
            target = (yaw + offset + 180.0) % 360.0 - 180.0
            try:
                look = self.look_by(to=(target, SWEEP_PITCH))
            except InputAborted:
                raise
            except (InputRefused, Uncertain) as error:
                why = f"look: {error}"
                break
            looks += 1
            if look.status != "aligned":
                why = f"look_{look.status}"
                break
            self._tracker.layout = None  # le regard a changé : lignes de F3 à repérer de nouveau
            try:
                reading = self._tracker.read()
                if reading.usable:
                    cells += len(self.terrain.record(reading, time.time(), eye_height=STANDING_EYE))
            except Uncertain:
                continue  # une sonde illisible ou incohérente n'apprend rien
        self.last_sweep = {"looks": looks, "cells": cells, "reason": why,
                           "seconds": round(time.monotonic() - started, 3)}
        self._journal("verification", "walk_segment", "sweep",
                      f"Balayage à l'arrêt : {looks} regards, {cells} cases observées ({why}).")

    def _scan_area(self, action, before):
        """``scan_area`` : regard tourné vers chaque direction du plan (``explore.scan_plan`` depuis le lacet lu), par
        ``look_by`` (même circuit que ``target``), puis une lecture réduite (sonde intégrée à la carte du terrain) et le
        fluide visé de la lecture complète qui a prouvé le regard (``F3Reading.target_fluid``, jamais deviné). Aucune
        touche de marche ; le monde n'est pas modifié. Un regard non prouvé ou la borne de durée arrête le balayage
        proprement (``partial``) ; un arrêt d'urgence ou une perte de focus (``InputAborted``) remonte après
        journalisation (``interrupted``)."""
        self._internal_request(action)
        self.scans += 1
        if action.kind == "cells":
            self.last_scan = survey(self, action.target, before)
            return
        number = self.scans
        if action.kind == "water":  # cases choisies, lecture complète à chaque regard : la ligne de fluide est lue
            plan = tuple(reachable_angles(before.reading.position, cell, before.reading.yaw) for cell in action.target)
        else:
            plan = scan_plan(before.reading.yaw, action.quantity, action.kind)
        # Une case d'eau ou d'air n'est prouvée que si le regard en sort par le bas : de loin, 0,4° d'écart, admis pour
        # viser un bloc, le fait sortir par le côté, et la même visée, déjà « alignée », n'y changeait rien (vu en jeu).
        aim = {"limits": replace(self.aim_limits, tolerance=min(self.aim_limits.tolerance, WATER_AIM))} \
            if action.kind == "water" else {}
        started = time.monotonic()
        state = {"scan": number, "status": "running", "step": action.quantity, "band": action.kind,
                 "planned": len(plan), "looks": 0, "reads": 0, "cells": 0, "blocks": {}, "fluids": [],
                 "reason": "done"}
        self.last_scan = state
        if self._tracker is None:
            self._tracker = ScreenTracker(self.observer)

        def stop(status, reason):
            state["status"], state["reason"] = status, reason

        try:
            for yaw, pitch in plan:
                if time.monotonic() - started > SCAN_MAX_SECONDS:
                    stop("partial", "time_bound")
                    break
                try:
                    look = self.look_by(to=(yaw, pitch), **aim)
                except InputAborted:
                    raise
                except (InputRefused, Uncertain) as error:
                    stop("partial", f"look: {error}")
                    break
                if look.status != "aligned":
                    stop("partial", f"look_{look.status}")
                    break
                state["looks"] += 1
                self._scan_fluid(state, number)
                self._tracker.layout = None  # le regard a changé : lignes de F3 à repérer de nouveau
                try:
                    reading = self._tracker.read()
                except Uncertain:
                    continue  # une sonde illisible ou incohérente n'apprend rien
                state["reads"] += 1
                if not reading.usable:
                    continue
                if action.kind == "water" and reading.nothing_targeted:  # rien de visé : tout le rayon est vide
                    x, y, z = reading.position.value
                    self.terrain.clear_ray((x, y + STANDING_EYE, z), reading.yaw.value, reading.pitch.value,
                                           time.time())
                    continue
                try:
                    state["cells"] += len(self.terrain.record(reading, time.time(), eye_height=STANDING_EYE))
                except Uncertain:
                    continue
                target, block = reading.target_block, reading.target_id
                if target.ok and target.value is not None and block.ok and block.value:
                    seen = state["blocks"]
                    if len(seen) < SCAN_HITS_KEPT:
                        seen.setdefault(block.value, []).append(list(target.value))
            else:
                stop("done", "done")
        except InputAborted as error:
            stop("interrupted", error.code)
            raise
        finally:
            state["seconds"] = round(time.monotonic() - started, 3)
            self._journal("verification", "scan_area", state["reason"],
                          f"Balayage {state['status']} : {state['looks']} regards sur {state['planned']}, "
                          f"{state['cells']} cases observées, {sum(len(v) for v in state['blocks'].values())} "
                          f"blocs et {len(state['fluids'])} fluides vus.")

    def _scan_fluid(self, state, number):
        """Fluide visé lu sur la lecture complète qui a prouvé le dernier regard (``observer.last_read.f3``), seulement
        s'il est validé (ligne lue, identifiant lu, case sur le rayon) : jamais « aucun fluide »."""
        read = getattr(self.observer, "last_read", None)
        fluid = getattr(getattr(read, "f3", None), "target_fluid", None)
        if fluid is None or not fluid.ok or fluid.value is None:
            return
        cell, identifier = fluid.value
        self.fluid_hits[tuple(cell)] = {"id": identifier, "scan": number}
        if len(state["fluids"]) < SCAN_HITS_KEPT:
            state["fluids"].append({"block": list(cell), "id": identifier})
        feed_fluids(self, read.f3, time.time())

    def read_smelt_status(self):
        """Lecture seule demandée par ``Engine.query`` : ``smelt_status`` en dictionnaire."""
        return self.smelt_status().to_dict()

    def before_reconcile(self):
        """Crochet de ``Engine.reconcile`` : relit sans aucun bouton l'effet du dernier clic de case resté sans preuve
        (pointeur garé d'abord), avant que le moteur relise les deux inventaires. Jamais de renvoi."""
        reopen_swim(self)
        reopen_boat(self)
        reopen_fire(self)
        if self.stack_pending is not None:
            self.reconcile_stack()
        if self.batch_pending is not None:
            self.last_batch = self.reconcile_batch()

    def after_reconcile(self):
        """Crochet de ``Engine.reconcile`` après une preuve **confirmée** par le moteur (variations exactes des deux
        inventaires, observation distincte) : l'attente propre au backend n'a plus d'objet : libérée et journalisée."""
        if self.stack_pending is not None:
            self.stack_pending = None
            self.suspended = None  # la suspension venait de ce clic sans preuve
            self._checks.clear()
            self._journal("resumed", "", "reconciled_by_engine",
                          "Effet prouvé par le moteur (deux inventaires) : attente libérée, rien renvoyé.")

    def _track_open(self, ended_at, label="open"):
        """Retient la fin d'une entrée d'ouverture (ou de coucher, ``label="sleep"``) : la rafale de preuve attend
        ``open_settle`` après elle."""
        self._open_ended_at, self._open_label = ended_at, label
        self._journal("input", label, f"{label}_emitted",
                      "Fin de l'entrée d'ouverture." if label == "open" else "Fin de l'entrée de coucher.", at=ended_at)

    def maintain(self, decision):
        """Exécute le plan d'une décision d'entretien (``screen_actions.decide_*``) puis consomme la tentative
        (``after_input`` avec la fin réelle de l'entrée, même partielle). Sans décision d'agir, aucune entrée.

        Une entrée interrompue lève ``InputAborted`` ; ``self.maintenance`` a alors déjà consommé la tentative si au
        moins une entrée a été émise, et reste celui de la lecture sinon (rien n'a été tenté)."""
        if not isinstance(decision, Decision):
            raise Uncertain("Entretien : décision attendue.")
        self.maintenance = decision.state
        if not decision.act or decision.plan is None or decision.expectation is None:
            return MaintenanceResult("none", decision.reason)
        validate_plan(decision.plan, self.limits)
        try:
            report = self.inputs.run(decision.plan, focus_first=decision.focus_first)
        except InputAborted as error:
            if error.emitted:
                self.maintenance = after_input(decision.state, decision.expectation, ended_at=error.ended_at,
                                               settle=self.settle)
            raise
        self.maintenance = after_input(decision.state, decision.expectation, ended_at=report.ended_at,
                                       settle=self.settle)
        self.last_input = report
        self._settle()
        return MaintenanceResult("done", decision.reason, decision.plan.label, report.ended_at)

    # -- entretien de session (E6.2) ---------------------------------------------------------------------

    def maintain_once(self, only=None, *, focus=False):
        """Un cycle d'entretien borné, interne (N1) : lecture fraîche, vérification des tentatives en attente, puis
        **au plus une** action (pause, F3, stationnement, dans cet ordre) par ``maintain``, relecture et vérification
        (``verify_*`` puis ``reconcile``) sur au plus ``max_rereads`` lectures distinctes. Aucun renvoi : une tentative
        sans preuve reste consommée (N2, N6) et seule une lecture montrant que le but est atteint ou quitté l'efface.
        ``only`` restreint à une action. Suspendu, le cycle ne lit ni n'envoie rien jusqu'à ``resume_maintenance``.
        Une entrée interrompue après un envoi lève ``InputAborted`` (``InputStopped`` pour F8) après relâchement.

        ``focus`` (désactivé par défaut : voler le premier plan est visible pour le joueur, l'appelant le demande
        explicitement) : avant la lecture, donne le premier plan à la fenêtre cible par ``desktop.focus`` si elle n'y
        est pas, sans aucune entrée de jeu, sous les mêmes gardes (arrêt d'urgence, identité ; fenêtre réduite : rien).
        Cet appel tient lieu du focus de N10 : si le premier plan est perdu ensuite, l'action est refusée, jamais
        redemandée. Un échec rend ``refused`` (``focus_failed``), sans entrée ni tentative consommée."""
        if only is not None and only not in MAINTENANCE_ACTIONS:
            raise Uncertain(f"Entretien : action inconnue {only!r}.")
        if self.suspended is not None:
            return MaintenanceCycle("suspended", reason=self.suspended)
        focused = False
        if focus:
            focused, refusal = self.focus_before_read()
            if refusal is not None:
                return refusal
        read = self._read_for_maintenance()
        if read is None:
            return MaintenanceCycle("none", reason="read_failed")
        results = dict(self._verify(read))
        self.maintenance = observe_state(self.maintenance, read)
        self._prune()
        if self.suspended is not None:
            return MaintenanceCycle("suspended", reason=self.suspended)
        action, decision, decisions = self._decide(read, only)
        if decision is None:
            waiting = [name for name, verdict in results.items() if verdict.next is Next.REREAD]
            return MaintenanceCycle("waiting" if waiting else "none", waiting[0] if waiting else "nothing_to_do",
                                    decisions=decisions)
        if focused and decision.focus_first:  # N10 : le focus de ce cycle est déjà donné, jamais un second
            self._journal("aborted", action, "focus_lost",
                          "Premier plan perdu après le focus du cycle : aucune entrée.")
            return MaintenanceCycle("refused", action, "focus_lost", decisions=decisions)
        try:
            outcome = self.maintain(decision)
        except InputAborted as error:
            self._journal("aborted", action, error.code, f"entrée émise : {error.emitted} ; {error}")
            if not error.emitted and not isinstance(error, Stopped):
                return MaintenanceCycle("refused", action, error.code, decisions=decisions)
            if error.emitted and action == "park":
                self._arm_park(decision, error.ended_at)
            self._suspend(action, error.code, str(error))
            raise
        self._journal("input", action, decision.reason, f"{outcome.label} terminé", at=outcome.ended_at)
        if action == "park":
            self._arm_park(decision, outcome.ended_at)
        return self._confirm(action, decisions)

    def focus_before_read(self):
        """Donne le premier plan à la fenêtre cible, sans entrée de jeu. Rend ``(donné, refus)`` : ``donné`` vaut vrai
        si ``desktop.focus`` a été appelé avec succès ; ``refus`` est un ``MaintenanceCycle`` ``refused`` (jamais
        d'entrée, aucune tentative consommée) ou ``none`` pour une fenêtre réduite. L'arrêt d'urgence lève ``Stopped``.
        Sans ``describe`` sur le bureau, l'état n'est pas lisible : aucun focus n'est tenté."""
        desktop, target = self.inputs.desktop, self.inputs.target
        try:
            desktop.check_stop()
        except ControlError as error:
            self._journal("aborted", "", "stopped", str(error))
            raise Stopped(str(error)) from error
        describe = getattr(desktop, "describe", None)
        if describe is None:
            return False, None
        try:
            state = describe(target["hwnd"])
        except (ControlError, OSError) as error:
            self._journal("focus_failed", "", "focus_failed", f"Fenêtre illisible : {error}")
            return False, MaintenanceCycle("refused", reason="focus_failed")
        if state.get("pid") != target.get("pid"):
            self._journal("focus_failed", "", "window_changed", "L'identité de la fenêtre a changé : aucun focus.")
            return False, MaintenanceCycle("refused", reason="window_changed")
        if state.get("minimized"):
            self._journal("focus_skipped", "", "window_minimized", "Fenêtre réduite : aucun focus, aucune entrée.")
            return False, MaintenanceCycle("none", reason="window_minimized")
        if state.get("foreground"):
            return False, None
        try:
            desktop.focus(target)
        except ControlError as error:
            if str(error).startswith(STOP_PREFIX):
                self._journal("aborted", "", "stopped", str(error))
                raise Stopped(str(error)) from error
            self._journal("focus_failed", "", "focus_failed", str(error))
            return False, MaintenanceCycle("refused", reason="focus_failed")
        self._journal("focus", "", "focused", "Premier plan donné avant la lecture (aucune entrée de jeu).")
        return True, None

    def resume_maintenance(self):
        """Lève la suspension (décision de l'opérateur ou de la manageuse) et oublie les preuves déjà classées ; les
        tentatives consommées restent consommées : aucune touche n'est renvoyée pour la même apparition."""
        previous, self.suspended = self.suspended, None
        self._checks.clear()
        if self.stack_pending is not None:  # l'opérateur a tranché : le clic n'est ni rejoué ni attendu
            self._journal("resumed", self.stack_pending.expectation.action, "stack_dropped",
                          "Clic de case laissé sans preuve : aucune preuve ne sera plus attendue.")
            self.stack_pending = None
        if self.batch_pending is not None:
            self._journal("resumed", self.batch_pending.action, "batch_dropped",
                          "Lot de clics laissé sans preuve : aucune preuve ne sera plus attendue.")
            self.batch_pending = None
        self._journal("resumed", "", "resumed", f"Suspension levée ({previous})." if previous else "Aucune suspension.")

    def journal_dicts(self):
        return [entry.to_dict() for entry in self.journal]

    def _confirm(self, action, decisions):
        last = None
        for count in range(1, self.max_rereads + 1):
            self._pause(self.reread_delay)
            read = self._read_for_maintenance()
            if read is None:
                continue
            verdicts = dict(self._verify(read))
            self.maintenance = observe_state(self.maintenance, read)
            self._prune()
            last = verdicts.get(action, last)
            if last is not None and (last.effect is Effect.EXPECTED or last.next is Next.SUSPEND):
                status = "resolved" if last.effect is Effect.EXPECTED else "suspended"
                return MaintenanceCycle(status, action, last.code, last.effect.value, count, decisions)
        return MaintenanceCycle("unresolved", action, "no_proof" if last is None else last.code,
                                None if last is None else last.effect.value, self.max_rereads, decisions)

    def _decide(self, read, only):
        observer, now = self.observer, self.observer.clock()
        policy = self.policy if self.policy is not None else observer.config.policy
        state, options = self.maintenance, {"now": now, "limits": self.limits}
        calls = {
            "pause_exit": lambda: decide_pause_exit(read, observer.profile, state, fixed=self.fixed, **options),
            "f3_open": lambda: decide_f3_open(read, observer.profile, state, fixed=self.fixed, **options),
            "park": lambda: decide_park(read, observer.profile, policy, state, **options),
        }
        decisions = []
        for action in MAINTENANCE_ACTIONS:
            if only is not None and action != only:
                continue
            decision = calls[action]()
            decisions.append((action, decision.act, decision.reason))
            self._journal("decision", action, decision.reason, decision.detail, act=decision.act,
                          read_seq=read.observation.seq, at=now)
            if decision.act:
                return action, decision, tuple(decisions)
        return None, None, tuple(decisions)

    def _pending(self):
        state = self.maintenance
        if state.pause is not None:
            yield "pause_exit", state.pause, verify_pause_exit
        if state.f3 is not None:
            yield "f3_open", state.f3, verify_f3_open
        if self._park is not None:
            yield "park", self._park, verify_parked

    def _verify(self, read):
        """Classe l'effet de chaque tentative en attente sur cette lecture ; ``[(action, verdict)]``. Une lecture qui
        n'est pas distincte de l'entrée n'est pas comptée comme une preuve."""
        results = []
        for action, expectation, verify in list(self._pending()):
            check = verify(expectation, read)
            checks = self._checks.setdefault(action, [])
            if check.code != "not_distinct":
                checks.append(check)
            verdict = reconcile(checks) if checks else check
            self._journal("verification", action, verdict.code, verdict.detail, read_seq=read.observation.seq,
                          effect=verdict.effect.value, next=verdict.next.value)
            if action == "park" and (verdict.effect is Effect.EXPECTED or verdict.next is not Next.REREAD
                                     or verdict.code == "menu_changed"):
                self._park = None
            if verdict.next is Next.SUSPEND:
                self._suspend(action, verdict.code, verdict.detail)
            results.append((action, verdict))
        return results

    def _prune(self):
        active = {name for name, _, _ in self._pending()}
        for name in [name for name in self._checks if name not in active]:
            del self._checks[name]

    def _arm_park(self, decision, ended_at):
        expectation = decision.expectation
        self._park = replace(expectation, not_before=max(expectation.not_before, ended_at + self.settle))
        self._checks.pop("park", None)

    def _suspend(self, action, code, detail):
        if self.suspended is None:
            self.suspended = f"{action}:{code}"
            self._journal("suspended", action, code, detail)

    def _read_for_maintenance(self, **options):
        """Lecture sans stationnement automatique ; ``None`` si illisible (journalisé). L'arrêt d'urgence remonte."""
        try:
            return self.observer.observe_report(park=False, **options)
        except Stopped:
            raise
        except Uncertain as error:
            self._journal("read_failed", "", getattr(error, "code", "unreadable"), str(error))
            return None

    def _pause(self, seconds):
        if seconds > 0:
            getattr(self.observer, "sleep", time.sleep)(seconds)

    def _journal(self, kind, action, reason, detail="", *, at=None, **fields):
        self._count += 1
        clock = getattr(self.observer, "clock", time.monotonic)
        self.journal.append(MaintenanceEntry(self._count, clock() if at is None else at, kind, action, str(reason),
                                             detail, **{k: v for k, v in fields.items()
                                                        if k in ("act", "read_seq", "effect", "next", "data")}))

    # -- heure exacte du jeu lue dans level.dat pendant une pause (solo, mesure 10.94) --------------------

    def _saves_dir(self):
        """Dossier ``saves/`` du jeu de ``instance_dir`` (celui d'``options.txt`` d'abord), ou ``None``."""
        if not self.instance_dir:
            return None
        base, options = Path(self.instance_dir), locate_options(self.instance_dir)
        for folder in ([options.parent] if options is not None else []) + [base / sub if sub else base
                                                                           for sub in GAME_SUBDIRS]:
            try:
                if (folder / "saves").is_dir():
                    return folder / "saves"
            except OSError:
                continue
        return None

    def _sync_end(self, status, code, reason, *, day_time=None, paused=False, escapes=0):
        estimate = getattr(self.observer, "day_estimate", None)
        self._journal("verification" if status == "synced" else "decision", "day_sync", code, reason)
        return DaySync(status, code, reason, None if estimate is None else estimate(), day_time, paused, escapes)

    def _pause_open(self):
        """Pause ouverte d'après la dernière lecture : ``True``, ``False`` (vue de jeu), ``None`` (non établi)."""
        read = self.observer.last_read
        field = None if read is None else read.observation.interface
        if field is None or not field.ok:
            return None
        return True if field.value is Interface.PAUSE else False if field.value is Interface.WORLD else None

    def _leave_day_pause(self):
        """Sortie de pause par le chemin d'entretien existant (``maintain_once("pause_exit")`` : Échap seulement si la
        pause est lue avec certitude, une seule tentative, vue de jeu prouvée). Rend ``paused`` (voir ``DaySync``)."""
        try:
            self.maintain_once("pause_exit")
        except Stopped:
            raise
        except InputAborted:  # entrée interrompue : relâchée, entretien suspendu, l'état se relit ci-dessous
            pass
        return self._pause_open()

    def sync_day_from_save(self, *, focus=False):
        """Heure **exacte** du jeu en solo, lue dans ``level.dat`` pendant une pause (mesure 10.94 : la mise en pause
        écrit le fichier dans la seconde, puis le temps reste figé). Une action d'entretien bornée, sans renvoi :

        1. refus **sans entrée** hors solo prouvé (``DayClock.pause_stops_time`` vrai, clé de configuration), sans
           ``saves/`` lisible, entretien suspendu ou effet en attente, vue autre que le jeu, lecture périmée ou profil
           bloquant ;
        2. Échap (une impulsion, même plan que la sortie de pause), puis lecture **distincte** qui prouve le menu de
           pause ; sans cette preuve, aucun autre Échap ;
        3. attente bornée (``LEVEL_WAIT``) du seul ``saves/*/level.dat`` écrit depuis l'instant de l'Échap (aucun ou
           plusieurs : refus motivé), lecture seule ; arrêt d'urgence et garde de fenêtre vérifiés à chaque tour ;
        4. nouvelle lecture qui prouve la pause encore ouverte (temps figé), puis ``DayClock.adopt_exact`` : base
           ``level_dat``, marge ``[DayTime - LEVEL_SLACK, DayTime + 20 x (pause lue - Échap + MTIME_TOLERANCE) +
           LEVEL_SLACK]`` ticks (une écriture antérieure à la pause, mais postérieure à l'Échap, ne peut pas être plus
           ancienne) ;
        5. sortie de pause par ``maintain_once("pause_exit")``, vue de jeu prouvée.

        Toute issue après l'Échap tente la sortie de pause (Échap seulement si la pause est lue avec certitude) et
        rend ``paused`` : jamais de menu de pause laissé ouvert sans le dire. L'arrêt d'urgence relève ``Stopped``
        (entretien suspendu, rien n'est renvoyé). Niveau de preuve : simulation."""
        clock = getattr(self.observer, "day_clock", None)
        if self.suspended is not None:
            return self._sync_end("refused", "suspended", f"Entretien suspendu ({self.suspended}) : aucune entrée.")
        if self.stack_pending is not None or self.batch_pending is not None:
            return self._sync_end("refused", "pending", "Un effet reste sans preuve : réconcilier d'abord.")
        if clock is None:
            return self._sync_end("refused", "no_clock", "Ce backend ne fournit pas l'heure du jeu.")
        if clock.pause_stops_time is not True:
            why = ("solo non établi (clé pause_stops_time absente de la configuration)"
                   if clock.pause_stops_time is None else "monde de serveur : aucune source d'heure exacte")
            return self._sync_end("refused", "not_solo", f"Heure exacte réservée au solo prouvé : {why}.")
        saves = self._saves_dir()
        if saves is None:
            return self._sync_end("refused", "no_saves", "Dossier saves/ introuvable dans l'instance configurée.")
        if focus:
            _, refusal = self.focus_before_read()
            if refusal is not None:
                return self._sync_end("refused", refusal.reason, "Premier plan non obtenu : aucune entrée.")
        read = self._read_for_maintenance()
        if read is None:
            return self._sync_end("refused", "read_failed", "Lecture impossible : aucune entrée.")
        decision = decide_pause_enter(read, self.observer.profile, self.maintenance, now=self.observer.clock(),
                                      fixed=self.fixed, limits=self.limits)
        if not decision.act:
            return self._sync_end("refused", decision.reason, decision.detail)
        started, wall = self.observer.clock(), self.inputs.wall()
        try:
            report = self.inputs.run(decision.plan, focus_first=decision.focus_first)
        except InputAborted as error:
            self._journal("aborted", "day_sync", error.code, f"entrée émise : {error.emitted} ; {error}")
            if not error.emitted:
                return self._sync_end("refused", error.code, str(error))
            if isinstance(error, Stopped):
                self._suspend("day_sync", error.code, str(error))
                raise
            paused = self._leave_day_pause()
            return self._sync_end("failed", error.code, f"Échap interrompu : {error}", paused=paused, escapes=1)
        self._journal("input", "day_sync", "pause_enter", "Échap émis pour mettre le jeu en pause.", at=report.ended_at)
        return self._read_saved_time(read, report, saves, clock, started, wall)

    def _read_saved_time(self, before, report, saves, clock, started, wall):
        """Suite de ``sync_day_from_save`` après l'Échap : preuve de la pause, fichier, base, sortie de pause."""
        def fail(code, reason):
            return self._sync_end("failed", code, reason, paused=self._leave_day_pause(), escapes=1)

        def stop_check():
            try:
                self.inputs.desktop.check_stop()
            except ControlError as error:
                self._journal("aborted", "day_sync", "stopped", str(error))
                self._suspend("day_sync", "stopped", str(error))
                raise Stopped(str(error)) from error

        def distinct(read):
            observation = read.observation
            return (observation.seq > before.observation.seq
                    and observation.captured_at >= report.ended_at + self.settle)

        def interface(read):
            field = read.observation.interface
            return field.value if field.ok else None

        pause_seen = last = None
        for _ in range(self.max_rereads):
            stop_check()
            self._pause(self.reread_delay)
            proof = self._read_for_maintenance()
            if proof is None or not distinct(proof):
                continue
            last = interface(proof)
            if last is Interface.PAUSE:
                pause_seen = proof.observation.captured_at
                break
        if pause_seen is None:
            if last is Interface.WORLD:  # Échap sans effet lu : rien n'est renvoyé, rien n'est ouvert
                return self._sync_end("failed", "pause_not_proven", "Échap émis mais la vue de jeu est toujours lue : "
                                      "pause non prouvée, aucune base.", paused=False, escapes=1)
            self._suspend("day_sync", "pause_unproven", "Menu de pause non prouvé après Échap.")
            return self._sync_end("failed", "pause_unproven",
                                  "Après Échap, ni la pause ni la vue de jeu n'est lue avec certitude : état à "
                                  "vérifier par l'opérateur, aucun renvoi.", paused=None, escapes=1)
        since, deadline, level, why = wall - MTIME_TOLERANCE, self.inputs.clock() + LEVEL_WAIT, None, None
        last_error = None
        while level is None and why is None:
            stop_check()
            try:
                self.guard()
            except Uncertain as error:
                why = ("focus_lost", f"Garde de fenêtre refusée pendant l'attente de level.dat : {error}")
                break
            paths = written_levels(saves, since)
            if len(paths) > 1:
                why = ("ambiguous_world", f"{len(paths)} level.dat écrits depuis la pause : monde chargé non "
                                          "identifiable, aucune heure.")
            elif paths:
                try:
                    level = read_level_time(paths[0])
                    break
                except LevelTimeError as error:
                    last_error = error
            if why is None and self.inputs.clock() >= deadline:
                why = (("unreadable", f"level.dat écrit mais illisible : {last_error}") if paths else
                       ("no_write", f"Aucun level.dat écrit dans les {LEVEL_WAIT:g} s après la pause : aucune heure."))
            if why is None:
                self._pause(LEVEL_POLL)
        if level is None:
            return fail(*why)
        after = self._read_for_maintenance()
        if after is None or not distinct(after) or interface(after) is not Interface.PAUSE:
            return fail("pause_lost", "La pause n'est plus prouvée après la lecture de level.dat : heure non adoptée.")
        above = TICKS_PER_SECOND * (max(0.0, pause_seen - started) + MTIME_TOLERANCE) + LEVEL_SLACK
        try:
            estimate = clock.adopt_exact(level.day_time, at=clock.reading_time(after),
                                         session_id=after.observation.session_id, below=LEVEL_SLACK, above=above)
        except Uncertain as error:
            return fail("adopt_refused", str(error))
        paused = self._leave_day_pause()
        reason = f"Heure exacte lue dans level.dat (DayTime {level.day_time}), tick {estimate.tick} du jour."
        if paused is not False:
            reason += " Le menu de pause n'est pas prouvé fermé : à vérifier."
        return self._sync_end("synced", "level_dat", reason, day_time=level.day_time, paused=paused, escapes=1)

    # -- clic de menu gardé (E6.3) -----------------------------------------------------------------------

    def click_slot(self, read, index, *, shift=False, verify_carried=False, tooltip=None):
        """Garde puis clic gauche (Maj + clic si ``shift``) sur la case ``index`` de ``read`` (lecture complète curseur
        garé), par ``ClickSequencer`` : refus fermé sans clic si la garde échoue, relâchement après tout échec. Rend le
        ``ClickOutcome`` ; **ne conclut pas** sur l'effet : l'appelant le prouve par une lecture distincte
        (``outcome.attempt.expectation``). Une entrée émise, même partielle, consomme la tentative (``last_click``) et
        interdit tout second clic automatique. ``tooltip`` : contrôle d'infobulle lu sur la trame survolée du même
        passage (voir ``ClickSequencer.click``)."""
        try:
            outcome = self._sequencer().click(read, index, shift=shift, verify_carried=verify_carried,
                                              tooltip=tooltip)
        except InputRefused as error:
            attempt = getattr(error, "attempt", None)
            if attempt is not None:
                self.last_click = ClickRecord(attempt, False)
            raise
        self.last_click, self.last_input = ClickRecord(outcome.attempt, True), outcome.report
        self._settle()
        return outcome

    def _sequencer(self):
        observer, inputs = self.observer, self.inputs
        policy = self.policy if self.policy is not None else observer.config.policy
        return ClickSequencer(observer.profile, policy, grab=inputs.source.grab, move=inputs.run, press=self._press,
                              clock=inputs.clock, limits=self.limits, fixed=self.fixed,
                              style=observer.config.menu_style, templates=observer.config.templates)

    def _press(self, plan, *, frames, confirm):
        return self.inputs.run(plan, frames=frames, confirm=confirm)

    # -- prise et pose d'une pile avec preuve d'effet (E6.4) ---------------------------------------------

    def pickup_slot(self, index):
        """Prend la pile de la case ``index`` (clic gauche gardé) puis la prouve : pointeur garé, lecture distincte
        postérieure au clic, case source vide, pile portée prouvée, somme des cases diminuée (``verify_pickup``,
        ``reconcile``). Aucun renvoi : une entrée émise consomme la tentative, jamais un second clic."""
        return self._stack("pickup_stack", index)

    def place_slot(self, index, *, carried=None):
        """Pose la pile portée dans la case **vide** ``index`` (clic gauche gardé) puis la prouve (``verify_place``).
        ``carried`` : ``(objet, quantité)`` facultatif. Sans objet identifié, la quantité et la vignette garée
        prouvent la pose."""
        return self._stack("place_stack", index, carried)

    def transfer_slot(self, index):
        """Transfère la pile **entière** de la case ``index`` vers l'autre inventaire par Maj + clic gauche gardé, puis
        la prouve (``verify_transfer``, ``reconcile``) : lecture garée distincte, case source vidée, quantité exacte
        arrivée dans la destination, autres cases inchangées. Refus sans entrée si le curseur porte une pile ou si la
        destination n'a aucune case vide lue (``destination_full``). Aucun renvoi : une entrée émise consomme la
        tentative ; l'effet partiel ou autre suspend."""
        return self._stack("transfer_exact", index)

    # -- prise partielle et fabrication rapide (E8.2, runtime/screen_batch.py) ---------------------------------

    def split_slots(self, source, quantity, destinations):
        """Prise partielle (D2 bis) : déplace exactement ``quantity`` objets **par case** de ``destinations`` depuis la
        case ``source`` d'un menu confirmé (coffre, établi, grille 2 x 2, four) : saisie de la pile, un clic droit par
        objet, reste reposé dans la source, curseur prouvé vide. Rend un ``BatchResult`` ; simulation seulement."""
        from runtime import screen_batch
        return screen_batch.run_split(self, source, quantity, destinations)

    def craft_items(self, recipe, quantity, *, book=None, prefer=(), assignment=None):
        """Fabrication rapide (D2) de ``quantity`` exemplaires de ``recipe`` (``recipes.Recipe`` façonnée ou sans
        forme, ou plusieurs candidates : la première réalisable) dans l'établi ou la grille 2 x 2 : grille remplie
        d'exactement ``quantity`` objets par case, case résultat lue avant la prise, Maj + clic gauche, preuve par
        lecture complète. Plusieurs lots si ``quantity`` dépasse la taille de pile d'un ingrédient. Rend un
        ``BatchResult`` ; simulation seulement."""
        from runtime import screen_batch
        return screen_batch.craft(self, recipe, quantity, book=book, prefer=prefer, assignment=assignment)

    def smelt_items(self, item, count, *, book, fuel=None):
        """Démarre la cuisson de ``count`` exemplaires de ``item`` (objet à cuire, ou produit) dans le four ouvert :
        combustible puis entrée par prises partielles, démarrage prouvé par une lecture distincte, cuisson mémorisée
        (``smelt_job``). Rend tout de suite un ``BatchResult`` ``in_progress`` (durée annoncée, échéance) : aucune
        attente. Simulation seulement."""
        from runtime import screen_furnace
        return screen_furnace.run_smelt(self, item, count, book=book, fuel=fuel)

    def smelt_status(self):
        """Lecture seule de la cuisson mémorisée (entrée restante, combustible, sortie, flèche, flamme, temps écoulé et
        restant) ; au plus un déplacement du pointeur, aucun bouton."""
        from runtime import screen_furnace
        return screen_furnace.smelt_status(self)

    def collect_smelt(self):
        """Prend la sortie du four par un Maj + clic quand tout est cuit ou que l'échéance est passée, preuve par
        conservation ; jamais à l'aveugle (four vidé, modifié, illisible : aucun clic). Simulation seulement."""
        from runtime import screen_furnace
        return screen_furnace.run_collect(self)

    def forget_smelt(self):
        """Oublie la cuisson mémorisée (décision de l'opérateur ; aucune entrée)."""
        from runtime import screen_furnace
        return screen_furnace.forget_smelt(self)

    def reconcile_batch(self):
        """Relit sans clic l'effet d'un lot resté sans preuve (interruption, preuve non concluante)."""
        from runtime import screen_batch
        return screen_batch.reconcile_batch(self)

    def reconcile_stack(self):
        """Relit sans rien cliquer l'effet du dernier clic de case resté sans preuve (après une interruption ou une
        preuve non concluante). Un pointeur resté sur une case est d'abord garé (un déplacement, aucun bouton)."""
        if self.stack_pending is None:
            return self._stacked(StackResult("none", "nothing_pending"))
        action, slot = self.stack_pending.expectation.action, self.stack_pending.expectation.slot
        why = self._ensure_parked()
        if why is not None:
            return self._stacked(StackResult("unresolved", why, action, slot))
        return self._prove_stack()

    def _stack(self, name, index, carried=None, *, catalogue=None):
        self.last_refusal_detail = ""
        tooltip = None
        if self.suspended is not None:
            return self._stacked(StackResult("suspended", self.suspended, name, index))
        if self.stack_pending is not None or self.batch_pending is not None:
            return self._stacked(StackResult("refused", "pending", name, index))
        read, why = self._parked_read()
        if read is None:
            return self._stacked(StackResult("refused", why, name, index))
        self._learn_stacks(read)
        try:
            if name == "transfer_exact":
                prepared = prepare_transfer(read, index, version=self._client_version(), stacks=self.stacks)
                if prepared.remainder:  # la pile entière n'entrerait pas : jamais un transfert exact
                    raise InputRefused("destination_full", f"Seuls {prepared.count - prepared.remainder} sur "
                                       f"{prepared.count} entreraient dans l'autre inventaire : aucun clic.")
                if catalogue is not None:
                    self._check_transfer_request(read, prepared, *catalogue)
                tooltip = self._source_tooltip(read, prepared)
            else:
                prepared = prepare_stack(name, read, index, carried=carried, fallback=self.carried)
        except Stopped:
            raise
        except InputRefused as error:
            self.last_refusal_detail = str(error)
            self._journal("decision", name, error.code, str(error), act=False, read_seq=read.observation.seq)
            return self._stacked(StackResult("refused", error.code, name, index))
        self._journal("decision", name, "slot_guarded", f"{prepared.item or 'vignette anonyme'} x{prepared.count}",
                      act=True,
                      read_seq=read.observation.seq)
        try:
            outcome = self.click_slot(read, index, shift=name == "transfer_exact",
                                      verify_carried=name == "place_stack" and prepared.item is None,
                                      tooltip=tooltip)
        except InputRefused as error:
            attempt = getattr(error, "attempt", None)
            if getattr(error, "emitted", False) and attempt is not None:  # entrée émise : preuve en attente
                self.stack_pending = StackPending(arm_stack(prepared, attempt.expectation(self.settle)),
                                                  read.observation)
                self._journal("aborted", name, error.code, f"entrée émise : True ; {error}")
                raise
            self.last_refusal_detail = str(error)
            self._journal("aborted", name, error.code, f"entrée émise : False ; {error}")
            if getattr(error, "moved", False):
                self._leave_after_refusal(read, index)
            return self._stacked(StackResult("refused", error.code, name, index))
        self.stack_pending = StackPending(arm_stack(prepared, outcome.attempt.expectation(self.settle)),
                                          read.observation)
        self._journal("input", name, "slot_clicked", f"case {index}", at=outcome.report.ended_at)
        why = self._ensure_parked()
        if why is not None:
            return self._stacked(StackResult("unresolved", why, name, index))
        return self._prove_stack()

    def _leave_after_refusal(self, read, index):
        """Garde refusée après le passage du pointeur sur la case (10.77) : une seule tentative de regarage, sans
        bouton ni touche ; la case sous le pointeur n'est pas lisible, la lecture suivante exige le pointeur garé. Un
        échec est journalisé (la lecture suivante le constate) ; l'arrêt d'urgence remonte."""
        try:
            self._sequencer().leave(read, index)
        except Stopped:
            raise
        except (InputRefused, Uncertain) as error:
            self._journal("aborted", "park", getattr(error, "code", "park_failed"), f"regarage après refus : {error}")

    def _check_transfer_request(self, read, prepared, action, before):
        if (prepared.item, prepared.count) != (action.item, action.quantity):
            raise InputRefused("transfer_source_changed",
                               "La case relue ne contient plus l'objet et la quantité demandés.")
        if isinstance(before, Observation):
            thumbnails = read.interface.thumbnails if self.observer.identification_active() else None
            try:
                fresh = read.observation.to_engine(now=self.inputs.clock(), thumbnails=thumbnails)
            except Uncertain as error:
                raise InputRefused("transfer_context_changed", str(error)) from error
            if not same_evidence(before, fresh):
                raise InputRefused("transfer_context_changed",
                                   "Le contexte du transfert a changé depuis la proposition.")

    def _learn_stacks(self, read):
        """Borne basse des tailles de pile d'après les cases identifiées d'une lecture complète (coffre et joueur)."""
        menu = read.observation.menu
        if menu is not None:
            self.stacks.observe(self._client_version(), slot_contents(menu, read.interface.thumbnails))

    def _client_version(self):
        """Version du client lue dans le profil (pour la table qualifiée des tailles de pile), sinon None."""
        version = getattr(getattr(self.observer, "profile", None), "version", None)
        return version.value if version is not None and getattr(version, "ok", False) else None

    def _parked_read(self):
        """Lecture complète curseur garé, en garant le pointeur au besoin ; ``(lecture, motif de refus)``."""
        read = self._read_for_maintenance()
        if read is None:
            return None, "read_failed"
        if read.needs_parking:
            cycle = self.maintain_once(only="park")
            if cycle.status != "resolved":
                return None, f"park_{cycle.status}"
            read = self._read_for_maintenance()
            if read is None or read.needs_parking:
                return None, "not_parked"
        return read, None

    def _ensure_parked(self):
        """Gare le pointeur resté sur la case cliquée (la case n'est pas lisible dessous) ; ``None`` si c'est fait,
        sinon le motif. Un seul déplacement, jamais de bouton : une pile portée reste attachée au pointeur."""
        pending = self.stack_pending
        attempt = pending.expectation
        options = {}
        if (attempt.action in ("place_stack", "transfer_exact") and pending.before is not None
                and not pending.masked_parking_attempted):
            not_before = attempt.not_before + NOT_BEFORE_MARGIN
            self._pause(not_before - self.inputs.clock())
            options = {"post_place_slot": attempt.slot, "not_before": not_before}
        read = self._read_for_maintenance(**options)
        if read is None:
            return "read_failed"
        if not read.needs_parking:
            if options and read.interface.title_obscured and read.reference is not None:
                return self._park_after_masked_place(read, pending)
            return None
        if pending.masked_parking_attempted:
            return "park_already_attempted"
        cycle = self.maintain_once(only="park")
        return None if cycle.status == "resolved" else f"park_{cycle.status}"

    def _refusal_data(self, error):
        """Preuves scalaires d'un refus de stationnement ; écrit les trames en PNG si ``trace_dir`` est configuré."""
        refusal = error if hasattr(error, "evidence") else error.__cause__  # l'exécuteur enveloppe le refus
        data = getattr(refusal, "evidence", None)
        if data is None:
            return None
        data = dict(data)
        frames = getattr(refusal, "frames", None) or {}
        if self.trace_dir is not None and frames:
            try:
                folder = Path(self.trace_dir)
                folder.mkdir(parents=True, exist_ok=True)
                stamp = f"{int(time.time() * 1000)}-{data.get('check', 'refus')}"
                written = {}
                for name, frame in frames.items():
                    if frame is not None:
                        path = folder / f"{stamp}-{name}.png"
                        write_png(path, frame)
                        written[name] = path.name
                data["trace_files"] = ",".join(f"{k}={v}" for k, v in written.items())
            except (OSError, ValueError, Uncertain) as failure:  # le diagnostic ne doit jamais masquer le refus
                data["trace_error"] = type(failure).__name__
        return data

    def _park_after_masked_place(self, read, pending):
        """Une autorisation de déplacement liée au clic consommé. La preuve du dépôt reste séparée."""
        attempt = pending.expectation
        try:
            plan, confirm = masked_place_parking(attempt, pending.before, read, clock=self.inputs.clock,
                                                  limits=self.limits)
            pending.masked_parking_attempted = True
            result = self.inputs.run(plan, confirm=confirm)
        except InputRefused as error:
            self.observer.clear_menu_memory()
            if isinstance(error, InputStopped):
                raise
            self._journal("aborted", "park", error.code, str(error), data=self._refusal_data(error))
            return error.code
        self.last_input = result
        pending.parking_proof = Expectation("park", result.frame_seq, result.ended_at, fingerprint=attempt.fingerprint,
                                            point=read.parking_point, before_xy=read.cursor.client_xy)
        self._journal("input", "park", "masked_title_after_place", "Pointeur garé après la pose ; relire le coffre.",
                      at=result.ended_at)
        return None

    def _prove_stack(self):
        """Relectures distinctes, curseur garé, jusqu'à ``max_rereads`` : ``verify_*`` puis ``reconcile``. Aucune
        entrée n'est émise ici. Un effet prouvé libère l'attente ; état autre, divergent ou absent deux fois suspend."""
        pending = self.stack_pending
        expectation = pending.expectation
        verify = {"pickup_stack": verify_pickup, "place_stack": verify_place,
                  "transfer_exact": verify_transfer}[expectation.action]
        last = None
        not_before = max(expectation.not_before, pending.parking_proof.not_before) if pending.parking_proof else (
            expectation.not_before)
        for count in range(1, self.max_rereads + 1):
            delay = self.reread_delay if count > 1 else 0.0
            clock = getattr(self.observer, "clock", None)
            if clock is not None:  # attendre l'instant exigé par la preuve (fin de l'entrée + stabilisation)
                delay = max(delay, not_before - clock() + NOT_BEFORE_MARGIN)
            self._pause(delay)
            read = self._read_for_maintenance()
            if read is None:
                continue
            parked = (verify_place_parking(pending.parking_proof, pending.before, read)
                      if pending.parking_proof is not None else None)
            check = parked if parked is not None and parked.effect is not Effect.EXPECTED else verify(expectation, read)
            self._journal("verification", expectation.action, check.code, check.detail,
                          read_seq=read.observation.seq, effect=check.effect.value, next=check.next.value)
            if check.code != "not_distinct":
                pending.checks.append(check)
            verdict = reconcile(pending.checks) if pending.checks else check
            last = verdict
            if verdict.effect is Effect.EXPECTED:
                self.stack_pending = None
                if expectation.action == "pickup_stack":
                    self.carried = (expectation.item, expectation.count)
                elif expectation.action == "place_stack":
                    self.carried = None
                return self._stacked(StackResult("done", verdict.code, expectation.action, expectation.slot,
                                                 verdict.effect.value, count))
            if verdict.next is Next.SUSPEND:
                self._suspend(expectation.action, verdict.code, verdict.detail)
                status = "absent" if verdict.effect is Effect.ABSENT else "suspended"
                return self._stacked(StackResult(status, verdict.code, expectation.action, expectation.slot,
                                                 verdict.effect.value, count))
        return self._stacked(StackResult("unresolved", "no_proof" if last is None else last.code, expectation.action,
                                         expectation.slot, None if last is None else last.effect.value,
                                         self.max_rereads))

    def _stacked(self, result):
        self.last_stack = result
        return result

    # -- survol d'identification : confirmation (I4) et apprentissage (I5), lot ID4 ----------------------------

    @property
    def identity_config(self):
        """Réglages ``screen.identity`` de l'observateur (``confirm_by_tooltip``, ``max_hover_per_read``) ; les valeurs
        par défaut sûres (``mutating``, 4) si l'observateur n'en porte pas."""
        config = getattr(self.observer, "identity_config", None)
        return config if isinstance(config, IdentityConfig) else IdentityConfig()

    def reset_hover_budget(self):
        """Réarme le budget de survols d'apprentissage et l'oubli des empreintes tentées : début d'une mission. Le
        moteur n'a pas de crochet de mission : ``screen_managed_session`` l'appelle à chaque ``mission_create`` de
        ``json``/``mcp --screen`` (docs/identification-objets.md ID4)."""
        self.hover_left, self.hover_attempted = self.hover_budget, set()

    def want_identification(self, quantities):
        """Désigne les quantités de piles pertinentes pour la sous-mission en cours : seules les piles non identifiées
        de ces quantités sont apprises, paresseusement, avant une lecture du moteur (``observe_idle``). ``None`` ou
        vide : aucun apprentissage automatique (défaut)."""
        values = None if quantities is None else frozenset(quantities)
        if values is not None and (not values or any(type(q) is not int or q <= 0 for q in values)):
            raise Uncertain("Quantités pertinentes : entiers strictement positifs attendus.")
        self.learn_quantities = values

    def hover_slot(self, index, *, read=None):
        """Survole la case ``index`` pour **lire son infobulle** : ni clic ni touche. Circuit habituel : lecture récente
        curseur garé (``read``, sinon une lecture garée neuve), curseur vide prouvé, menu et case vérifiés, **un seul**
        déplacement du pointeur gardé par ``ScreenInputs.run`` (arrêt, focus, fenêtre, relâchement), trame distincte
        où le curseur est prouvé sur la case, puis pointeur regardé et nouvelle lecture complète garée (observation
        distincte, ``result.read``). Jamais pendant une lecture. Le déplacement n'ayant aucun effet sur le monde, un
        refus rend ``refused`` (aucun effet à réconcilier) ; l'arrêt d'urgence lève ``Stopped``."""
        def refused(reason, detail=""):
            self.last_refusal_detail = detail
            return self._hovered(HoverResult("refused", reason, index, detail=detail))
        if self.suspended is not None or self.stack_pending is not None:
            return refused("suspended" if self.suspended is not None else "pending")
        try:
            readers = self._tooltip_readers()
        except Stopped:
            raise
        except Uncertain as error:
            return refused("tooltip_reader_unavailable", str(error))
        if read is None:
            read, why = self._parked_read()
            if read is None:
                return refused(why)
        menu = read.observation.menu
        if menu is not None and type(index) is int and 0 <= index < len(menu.slots):
            content = menu.slots[index].item
            if content.ok and content.value is None:  # case vide : pas d'infobulle, rien à apprendre ni à confirmer
                return refused("slot_empty", "la case est lue vide")
        self._journal("decision", "hover", "slot_hover", f"case {index}", act=True, read_seq=read.observation.seq)
        failure, covered = None, False
        try:
            sequencer = self._sequencer()
            hovered = sequencer.hover(
                read, index, covered_name=lambda frame: read_hover_tooltip(
                    frame.frame, frame.cursor.client_xy, readers, captured_at=frame.captured_at))
        except Stopped:
            raise
        except InputRefused as error:
            emitted = bool(getattr(error, "emitted", False))
            self._journal("aborted", "hover", error.code, f"entrée émise : {emitted} ; {error}")
            if not emitted:
                return refused(error.code, str(error))
            failure = error
        else:
            frame, covered = hovered.frame, hovered.covered
            try:  # menu masqué par l'infobulle : nom déjà lu sur cette trame, à revérifier au retour
                tooltip = hovered.tooltip if covered else read_hover_tooltip(
                    frame.frame, frame.cursor.client_xy, readers, captured_at=frame.captured_at)
            except Stopped:
                raise
            except Uncertain as error:
                failure = InputRefused("tooltip_unreadable", str(error))
                self._journal("aborted", "hover", failure.code, str(error))
            else:
                self._journal("verification", "hover", "tooltip_read" if tooltip.ok else "tooltip_unreadable",
                              f"case {index} : " + (("nom lu, menu masqué par l'infobulle (à revérifier au retour)"
                                                     if covered else "nom lu") if tooltip.ok else tooltip.evidence),
                              at=frame.captured_at)
        try:
            again = self._park_after_hover(sequencer, read, index, covered=covered)
        except Stopped:
            raise
        except Uncertain as error:
            detail = f"{getattr(error, 'code', 'read_failed')} : {error}"
            self._journal("aborted", "hover", "hover_not_parked", detail)
            if failure is not None:
                detail = f"{failure.code} : {failure}. Regarage non confirmé ({detail})."
            return refused("hover_not_parked", detail)
        if failure is not None:
            return refused(failure.code, str(failure))
        return self._hovered(HoverResult("done", "tooltip_read" if tooltip.ok else "tooltip_unreadable", index,
                                         tooltip, tooltip.evidence, again))

    def _hovered(self, result):
        self.last_hover = result
        return result

    def _park_after_hover(self, sequencer, read, index, *, covered=False):
        """Une seule tentative de retour, suivie d'une lecture garée distincte du même contexte. ``covered`` : le nom
        a été lu sur une trame où l'infobulle masquait le menu ; la lecture garée doit alors montrer le menu attendu
        **inchangé** (mêmes cases que la lecture de départ, même vignette sur la case survolée), sinon refus : le
        nom n'est pas rendu."""
        frame = sequencer.leave(read, index)
        before = read.observation
        expectation = Expectation("park", frame.seq, frame.captured_at, fingerprint=before.menu.fingerprint,
                                  point=read.parking_point)
        after = self._read_for_maintenance(not_before=frame.captured_at + NOT_BEFORE_MARGIN)
        if after is None:
            raise InputRefused("read_failed", "Lecture complète curseur garé impossible après le survol.")
        check = verify_parked(expectation, after, before.interface.value)
        if check.effect is not Effect.EXPECTED:
            raise InputRefused(check.code, check.detail)
        now = after.observation
        if (now.session_id != before.session_id or now.profile_fingerprint != before.profile_fingerprint
                or not before.window.same_window(now.window) or now.window.dpi != before.window.dpi
                or not now.window.foreground or now.world.position.value != before.world.position.value
                or now.world.dimension.value != before.world.dimension.value
                or now.menu.open_chest.value != before.menu.open_chest.value
                or now.menu.open_chest_partner.value != before.menu.open_chest_partner.value
                or now.menu.title.value != before.menu.title.value):
            raise InputRefused("hover_menu_changed", "Le contexte du menu a changé pendant le survol.")
        if covered:
            thumbnail = read.interface.thumbnails.get(index)
            if (tuple(slot.center for slot in now.menu.slots) != tuple(slot.center for slot in before.menu.slots)
                    or thumbnail is None or after.interface.thumbnails.get(index) != thumbnail):
                raise InputRefused("hover_menu_changed", "Le menu n'est pas inchangé après le retour du pointeur : "
                                   "le nom lu sous une infobulle qui masquait le menu est rejeté.")
            self._journal("verification", "hover", "covered_menu_rechecked", f"case {index} : menu inchangé au retour",
                          read_seq=now.seq)
        return after

    def _tooltip_readers(self):
        config = self.observer.config
        scale = self.observer.profile.gui_scale
        if not scale.ok or not hasattr(config, "font"):
            raise Uncertain("police ou échelle d'interface inconnue : infobulle illisible")
        return [TemplateGlyphReader(config.font, scale.value, style=TOOLTIP_STYLE)]

    def _item_names(self):
        loader = getattr(self.observer, "item_names", None)
        if loader is None:
            raise Uncertain("aucune table de noms d'objets (fichier de langue) pour comparer l'infobulle")
        return loader()

    def _source_tooltip(self, read, prepared):
        """Contrôle d'infobulle (I4) de la pile source, à lire sur la trame survolée du passage unique du clic (10.77),
        ou ``None`` si l'identité n'exige pas de confirmation. Les refus qui ne dépendent d'aucune trame (aucune table
        de noms, lecteur de texte indisponible) sont levés ici, avant tout déplacement."""
        index = prepared.slot
        identity = read.observation.menu.slots[index].item
        if prepared.item is None or not needs_tooltip_confirmation(identity, self.identity_config.confirm_by_tooltip):
            return None
        try:
            names = self._item_names()
        except Stopped:
            raise
        except Uncertain as error:
            raise InputRefused("confirmation_unavailable", str(error)) from error
        try:
            readers = self._tooltip_readers()
        except Stopped:
            raise
        except Uncertain as error:
            raise InputRefused("tooltip_reader_unavailable", str(error)) from error
        scale = self.observer.profile.gui_scale.value

        def check(frame):
            xy = frame.cursor.client_xy
            try:
                name = read_hover_tooltip(frame.frame, xy, readers, captured_at=frame.captured_at)
            except Stopped:
                raise
            except Uncertain as error:
                raise InputRefused("tooltip_unreadable", str(error)) from error
            if not name.ok and not has_tooltip_frame(frame.frame, tuple(xy), scale):
                raise TooltipPending(name.evidence or "aucun cadre d'infobulle")  # pas encore affichée : attendre
            verdict = confirm_item_name(prepared.item, name, names)
            reason = "tooltip_confirmed" if verdict.confirmed else CONFIRM_REASONS[verdict.status]
            self._journal("verification", "hover", reason, f"{prepared.item} : {verdict.detail}",
                          at=frame.captured_at)
            if not verdict.confirmed:
                raise InputRefused(reason, verdict.detail)
        return check

    @staticmethod
    def _chest_open(read):
        return (read is not None and read.observation.interface.ok
                and read.observation.interface.value is Interface.CHEST)

    def _learning_wanted(self, read):
        return (self.learn_quantities is not None and self.hover_left > 0 and read is not None
                and self.suspended is None and self.stack_pending is None and self._chest_open(read)
                and bool(self._unidentified_slots(read, self.learn_quantities)))

    def learn_for_transfer(self, state, item):
        """Apprentissage **en mission** (ID4, 10.54) après le refus ``item_unidentified`` d'un ``transfer_exact`` de
        ``item`` : survole les seules piles de ``state`` qui pourraient être cet objet (``anonymous_blockers``, à défaut
        les piles non identifiées que les gabarits n'excluent pas), au plus ``max_hover_per_read`` par appel et
        ``hover_left`` par mission. Rend ``None`` quand l'apprentissage est désactivé (mode sans survol,
        ``max_hover_per_read`` ou ``max_hover_per_mission`` à 0 : comportement inchangé), sinon un ``LearnReport``.
        Jamais en vue de jeu, ni suspendu, ni avec un clic de case sans preuve ; jamais de clic ; aucun survol hors de
        ``learn_by_hover`` (même circuit de validation, mêmes gardes)."""
        config = self.identity_config
        if config.mode not in LEARNING_MODES or config.max_hover_per_read < 1 or self.hover_budget < 1:
            return None
        if self.suspended is not None or self.stack_pending is not None:
            return LearnReport("refused", "suspended" if self.suspended is not None else "pending",
                               budget_left=self.hover_left)
        if not self._chest_open(self.observer.last_read):
            return LearnReport("refused", "not_chest", budget_left=self.hover_left)
        try:
            size = len(inventory_view(state, "chest"))
            blockers = anonymous_blockers(state, item) or tuple(
                (group, position, stack) for group in ("chest", "player")
                for position, stack in enumerate(inventory_view(state, group))
                if isinstance(stack, UnidentifiedStack) and (stack.candidates is None or item in stack.candidates))
        except Uncertain:
            return LearnReport("refused", "menu_unknown", budget_left=self.hover_left)
        slots = frozenset(position if group == "chest" else size + position for group, position, _ in blockers)
        if not slots:
            return LearnReport("refused", "no_blocker", budget_left=self.hover_left)
        self._journal("decision", "hover", "mission_learning",
                      f"transfer_exact {item} : {len(slots)} pile(s) bloquante(s) à survoler.")
        return self.learn_by_hover(slots=slots, reason=f"mission:{item}")

    @staticmethod
    def _unidentified_slots(read, quantities):
        """Cases occupées dont la quantité est lue, la vignette lue et l'objet inconnu, de l'une des ``quantités``."""
        menu = read.observation.menu
        if menu is None:
            return ()
        return tuple(slot.index for slot in menu.slots
                     if not slot.item.ok and slot.count.ok and type(slot.count.value) is int and slot.count.value > 0
                     and (quantities is None or slot.count.value in quantities)
                     and read.interface.thumbnails.get(slot.index) is not None)

    def learn_by_hover(self, quantities=None, *, slots=None, reason="operator"):
        """Apprentissage paresseux par survol (I5, S3 -> S4) : pour les piles **non identifiées** pertinentes (de l'une
        des ``quantités``, sinon toutes), au plus ``max_hover_per_read`` survols par appel et ``hover_left`` par
        mission ; une seule case par empreinte inconnue et jamais une empreinte déjà tentée. Chaque survol passe par
        ``hover_slot`` (même circuit de validation). L'empreinte avant et après (pointeur garé) doit être identique,
        puis ``learn_from_hover`` associe le nom d'infobulle à un identifiant du fichier de langue : illisible, absent,
        ambigu, instable ou en collision, rien n'est appris. Une empreinte apprise est écrite dans le dossier de
        calibration hors Git avant d'être adoptée. Jamais pendant une lecture ; jamais de clic.

        ``slots`` (indices de cases) restreint le survol à ces cases (apprentissage en mission : piles bloquantes) et
        exige le menu de coffre lu ouvert ; ``reason`` est le motif de chaque entrée de journal des survols."""
        def refused(reason, attempts=(), learned=()):
            return LearnReport("refused", reason, tuple(attempts), tuple(learned), self.hover_left)
        config = self.identity_config
        if config.mode not in LEARNING_MODES or config.max_hover_per_read < 1:
            return refused("learning_disabled")
        if self.suspended is not None or self.stack_pending is not None:
            return refused("suspended" if self.suspended is not None else "pending")
        limit = min(config.max_hover_per_read, self.hover_left)
        if limit < 1:
            return refused("hover_budget_exhausted")
        icons = self.observer.config.icons
        if (icons is None or getattr(icons, "calibration", None) is None
                or not all(hasattr(icons, name) for name in ("fingerprint", "with_calibration", "geometry"))
                or not hasattr(self.observer, "adopt_calibration")):
            return refused("no_calibration")
        try:
            names = self._item_names()
        except Uncertain as error:
            self.last_refusal_detail = str(error)
            return refused("names_unavailable")
        read, why = self._parked_read()
        if read is None:
            return refused(why)
        if slots is not None and not self._chest_open(read):
            return refused("not_chest")
        found = self._unidentified_slots(read, None if quantities is None else frozenset(quantities))
        slots = found if slots is None else tuple(index for index in found if index in slots)
        prints = self._slot_prints(read, slots, icons)
        if prints is None:
            return refused("frame_not_parked")
        chosen = select_hovers(list(prints.items()), icons.calibration, attempted=frozenset(self.hover_attempted),
                             limit=limit)
        attempts, learned = [], []
        for index in chosen:
            before = prints[index]
            self.hover_attempted.add(before.exact)
            self.hover_left -= 1
            result = self.hover_slot(index, read=read)
            attempts.append((index, result.reason))
            if result.status != "done":
                return refused(result.reason, attempts, learned)
            read = result.read
            icons = self.observer.config.icons
            after = self._slot_prints(read, (index,), icons)
            if after is None:
                return refused("frame_not_parked", attempts, learned)
            calibration, outcome = learn_from_hover(icons.calibration, before, after[index], result.tooltip, names)
            self._journal("verification", "hover", f"learn_{outcome.status.value}", f"case {index}"
                          + (f" : {outcome.item}" if outcome.item else f" : {outcome.detail}") + f" (motif : {reason})")
            attempts[-1] = (index, outcome.status.value)
            if calibration is not icons.calibration and outcome.item is not None:
                try:
                    self.observer.adopt_calibration(calibration)
                except Uncertain as error:
                    self.last_refusal_detail = str(error)
                    return refused("calibration_not_persisted", attempts, learned)
                learned.append((index, outcome.item))
        return LearnReport("done", "learned" if learned else "nothing_learned", tuple(attempts), tuple(learned),
                           self.hover_left)

    def _slot_prints(self, read, slots, icons):
        """Empreintes ``{case: IconPrint}`` des cases ``slots`` sur leur trame garée de référence."""
        layout = read.interface.layout
        frame, xy = read.reference, read.cursor.client_xy
        if layout is None or frame is None or not read.cursor.showing or xy is None:
            return None
        scale = layout.scale
        prints = {}
        for index in slots:
            cell = layout.slots[index]
            if cell.contains(xy):
                return None
            try:
                prints[index] = icons.fingerprint(frame, Rect(cell.x + scale, cell.y + scale, 16 * scale, 16 * scale))
            except Uncertain:
                return None
        return prints

    # -- regard en un mouvement vérifié (E6.3 ; « Regard en un mouvement ») ----------------------------------

    def calibration(self):
        """Calibration du regard du profil courant : celle enregistrée si elle correspond aux réglages de souris,
        sinon l'estimation (``InputRefused`` si ces réglages sont inconnus)."""
        stored = self.aim if self.aim is not None else load_aim(self.aim_path)
        self.aim = usable_calibration(self.observer.profile, stored)
        return self.aim

    def look_by(self, dyaw=0.0, dpitch=0.0, *, limits=None, input_limits=None, to=None, start=None, quick=None,
                moved=None):
        """Tourne la caméra de ``dyaw`` (droite positive) et ``dpitch`` (bas positif) degrés **en un seul mouvement
        continu** de souris relative (« Regard en un mouvement ») : le mouvement est calculé par le gain de la
        calibration (lacet par le chemin court), émis en sous-pas rapprochés **sans lecture entre eux**, puis prouvé
        par **une** lecture distincte de F3 ; au plus ``AimLimits.max_corrections`` corrections courtes suivent si
        l'écart dépasse la tolérance, chacune relue. Tant que le gain d'un axe n'est qu'estimé et la rotation grande
        (``AimLimits.measure_above``), un premier mouvement de mesure borné (``measure_degrees``) le remplace par un
        gain mesuré. Une seule action bornée à chaque fois : amplitude (``AimLimits.max_move_degrees`` et
        ``InputLimits.move_max_counts``, refus ``move_too_large`` avant toute entrée), durée, focus et arrêt gardés
        avant et pendant l'émission, relâchement garanti. Sans F3 lisible, aucune entrée. Une rotation déjà dans la
        tolérance n'émet rien. Jamais de renvoi après un mouvement non prouvé : ``unverified``. Un écart restant après
        les corrections : ``unaligned`` (``max_impulses``). Une entrée interrompue (F8, focus) lève ``InputAborted``
        après relâchement ; ``last_look`` en garde l'état.

        ``input_limits`` (facultatif) : bornes d'entrée du mouvement (``InputLimits``) à la place de celles de la
        session. Le plan est toujours validé et exécuté par le même circuit (``validate_plan`` et ``ScreenInputs.run``
        avec les bornes de session : durée, maintien, focus, arrêt).

        ``to`` (facultatif, E8.5 lot 3) : orientation **absolue** ``(lacet, tangage)`` visée à la place de la rotation
        relative (``dyaw`` et ``dpitch`` sont alors ignorés) ; même boucle, mêmes preuves.

        ``start`` (facultatif) : lecture de départ déjà établie (``_turn_start``), à la place d'une capture ; la preuve
        reste une lecture complète neuve.

        ``quick`` (facultatif) : suiveur (``ScreenTracker``) dont les lectures **réduites** prouvent la rotation, au
        lieu d'une lecture complète (``_quick_proof``). Réservé aux regards qui n'engagent aucun clic, ou suivis d'une
        lecture complète avant l'entrée suivante ; exige ``start``.

        ``moved`` (facultatif) : ``(preuve attendue, fin)`` du mouvement principal vers ``to``, déjà émis pendant un
        maintien (``_held_turn``) : la boucle commence par le prouver, puis corrige au besoin.

        Entrée brute de la souris (``rawMouseInput``) : les counts ne subissent aucune accélération, les sous-pas sont
        portés à ``RAW_STEP_COUNTS``."""
        limits = self.aim_limits if limits is None else limits
        if input_limits is None:
            input_limits = self._look_limits()
        if to is not None:
            if (not isinstance(to, tuple) or len(to) != 2
                    or any(type(v) not in (int, float) or v != v or abs(v) > 360 for v in to)):
                raise Uncertain("Regard : orientation absolue de deux degrés finis attendue.")
        elif any(type(v) not in (int, float) or v != v or abs(v) > 360 for v in (dyaw, dpitch)):
            raise Uncertain("Regard : degrés finis attendus.")
        profile = self.observer.profile
        try:
            calibration = self.calibration()
        except InputRefused as error:
            return self._looked(LookResult("refused", error.code))
        pending, impulses, rotations, rereads = None, 0, [], 0
        main_done, corrections, first = False, 0, True
        target = None if to is None else (wrap_yaw(float(to[0])), float(to[1]))
        if moved is not None:
            pending, impulses, main_done, first = after_look_input(
                moved[0], ended_at=moved[1], settle=self.look_settle if quick is None else 0.0), 1, True, False

        def result(status, reason, orientation=None, remaining=None):
            return self._looked(LookResult(status, reason, impulses, orientation, remaining, tuple(rotations),
                                           calibration.source.value))
        while True:
            if pending is not None and quick is None:
                # Attendre au moins jusqu'à l'instant exigé par la preuve (fin de l'entrée + stabilisation) : une
                # trame capturée avant ne prouve rien (constaté en direct : relecture quelques ms trop tôt, l'horloge
                # monotone de Windows avançant par pas de 15,6 ms).
                delay = self.look_settle if rereads == 0 else self.reread_delay
                clock = getattr(self.observer, "clock", None)
                if clock is not None:
                    delay = max(delay, pending.not_before - clock() + NOT_BEFORE_MARGIN)
                self._pause(delay)
            # départ seulement : la preuve est une lecture neuve
            read = (start or self._fresh_report()) if first else None
            first = False
            if read is None:
                read = self._read_for_maintenance() if quick is None else self._quick_proof(quick, pending)
            if read is None:
                return result("refused" if pending is None else "unverified", "read_failed")
            if pending is not None:
                check = verify_look(pending, read, calibration, profile, limits=limits)
                self._journal("verification", "look", check.code, check.detail, read_seq=read.observation.seq,
                              effect=check.effect.value, next=check.next.value)
                if check.next is Next.REREAD and rereads < self.max_rereads:
                    rereads += 1  # preuve non concluante (non distincte, illisible) : relire, borné, sans renvoi
                    continue
                rereads = 0
                calibration = self.aim = check.calibration
                self._save_aim(calibration)
                if check.yaw is not None:
                    rotations.append((check.yaw, check.pitch))
                pending = None
                if check.effect is not Effect.EXPECTED:
                    return result("unverified", check.code)
                self._mouse_primed_seq = read.observation.seq  # rotation prouvée : la souris est reçue
            orientation, why = f3_orientation(read)
            if orientation is None:
                return result("refused", why)
            if target is None:
                target = (wrap_yaw(orientation[0] + dyaw), orientation[1] + dpitch)
            if self._mouse_needs_prime(read):
                self._prime(profile, input_limits, read)
                continue  # relire F3 : l'orientation d'après l'amorce sert de départ, la cible reste celle de l'appel
            decision = decide_move(read, profile, calibration, target, now=self.observer.clock(), limits=limits,
                                   input_limits=input_limits, measure=impulses == 0)
            self._journal("decision", "look", decision.reason, decision.detail, act=decision.act,
                          read_seq=read.observation.seq)
            seen = orientation[:2]
            remaining = decision.remaining or (angle_difference(target[0], seen[0]), target[1] - seen[1])
            if not decision.act:
                return result("aligned" if decision.reason == "within_tolerance" else "refused", decision.reason,
                              seen, remaining)
            if impulses >= limits.max_impulses or (main_done and corrections >= limits.max_corrections):
                return result("unaligned", "max_impulses", seen, remaining)
            try:
                report = self.inputs.run(decision.plan)
            except InputAborted as error:
                self._journal("aborted", "look", error.code, f"entrée émise : {error.emitted} ; {error}")
                if error.emitted:
                    impulses += 1
                self._looked(LookResult("interrupted", error.code, impulses, seen, remaining, tuple(rotations),
                                        calibration.source.value))
                raise
            self.last_input = report
            impulses += 1
            if decision.reason != "measure":
                corrections += main_done
                main_done = True
            pending = after_look_input(decision.expectation, ended_at=report.ended_at,
                                       settle=self.look_settle if quick is None else 0.0)
            self._journal("input", "look", decision.reason, f"{decision.dx} et {decision.dy} counts",
                          at=report.ended_at)

    def _look_limits(self):
        """Bornes d'entrée d'un regard : sous-pas de ``RAW_STEP_COUNTS`` quand l'entrée brute est active."""
        raw, limits = self.observer.profile.raw_mouse_input, self.limits
        if raw.ok and raw.value is True and limits.move_step_counts < RAW_STEP_COUNTS:
            return replace(limits, move_step_counts=RAW_STEP_COUNTS)
        return limits

    def _mouse_needs_prime(self, read):
        """Vrai si ``prime_mouse`` et qu'aucune rotation n'a été reçue depuis le début de la session ou depuis la
        dernière lecture hors vue de jeu (``ScreenAdapter.last_menu_seq``)."""
        if not self.prime_mouse:
            return False
        primed = self._mouse_primed_seq
        menu = getattr(self.observer, "last_menu_seq", None)
        return primed is None or (menu is not None and menu >= primed)

    def _prime(self, profile, input_limits, read):
        """Un mouvement d'un count (lacet), par le circuit des entrées (focus, arrêt, relâchement), sans preuve
        attendue : le client peut l'ignorer. Attend ensuite la stabilisation du regard ; la lecture suivante sert de
        départ. Une interruption remonte (``InputAborted``) comme pour un regard."""
        plan = mouse_prime(profile, input_limits=input_limits)
        try:
            report = self.inputs.run(plan)
        except InputAborted as error:
            self._journal("aborted", "look", error.code, f"amorce de la souris ; entrée émise : {error.emitted}")
            raise
        self.last_input = report
        self._mouse_primed_seq = read.observation.seq
        self._journal("prime", "look", "mouse_prime", "Amorce de la souris : 1 count, sans preuve attendue.",
                      at=report.ended_at, read_seq=read.observation.seq)
        clock = getattr(self.observer, "clock", None)
        delay = self.look_settle
        if clock is not None:
            delay = max(delay, report.ended_at + self.look_settle + NOT_BEFORE_MARGIN - clock())
        self._pause(delay)

    def _looked(self, result):
        self.last_look = result
        return result

    def _save_aim(self, calibration):
        try:
            save_aim(self.aim_path, calibration)
        except OSError as error:
            self._journal("aim_save_failed", "look", "aim_save_failed", str(error))

    # -- interne -----------------------------------------------------------------------------------------

    def _plan(self, action, before):
        name = getattr(action, "label", None)
        if self.planner is None or name not in self.qualified:
            raise InputRefused("not_qualified", f"Aucune exécution qualifiée pour l'action {name} (ScreenControl).")
        plan = self.planner(action, before)
        if not isinstance(plan, InputPlan):
            raise InputRefused("invalid_plan", "Le plan d'entrées de l'action est invalide.")
        return validate_plan(plan, self.limits)

    def _transfer_source(self, action, before):
        if "transfer_exact" not in self.qualified:
            raise InputRefused("not_qualified", "Aucune exécution qualifiée pour transfer_exact (ScreenControl).")
        if self.suspended is not None or self.stack_pending is not None:
            raise InputRefused("pending", "Un effet reste sans preuve ou l'entretien est suspendu : aucune entrée.")
        return resolve_transfer_source(before, action)

    def _settle(self):
        if self.settle > 0:
            getattr(self.observer, "sleep", time.sleep)(self.settle)

    def __getattr__(self, name):
        if name == "observer":
            raise AttributeError(name)
        return getattr(self.observer, name)


class LearningEngine(Engine):
    """``Engine`` de ``json``/``mcp --screen`` : identification **paresseuse et bornée par mission** (ID4, 10.54).

    Un ``transfer_exact`` du catalogue refusé ``item_unidentified`` (refus du moteur ou de la validation du backend,
    donc avant toute entrée et avant l'enregistrement de la proposition) déclenche, **une seule fois par appel**, le
    survol des piles qui pourraient être l'objet demandé (``ScreenControl.learn_for_transfer``) : menu de coffre lu
    ouvert, rien en attente ni suspendu, budget de mission et ``max_hover_per_read`` respectés, jamais de clic. Si au
    moins un survol a été tenté, le moteur décide **une** fois de plus sur une lecture neuve (jamais celle d'avant les
    survols). Une pile qui reste non identifiée garde le refus ``item_unidentified`` ; le résultat porte alors la clé
    additive ``learning`` (motifs, survols, empreintes apprises, budget restant) et le motif en fin de ``reason``. Tout
    autre résultat est rendu tel quel. Le protocole v1 est inchangé : ``learning`` est un champ additif du détail."""

    def propose(self, name, args, observation, *, before_execute=None, internal=False):
        outcome = super().propose(name, args, observation, before_execute=before_execute, internal=internal)
        learner = getattr(type(self.backend), "learn_for_transfer", None)
        if (learner is None or name != "transfer_exact" or outcome.get("status") != "refused"
                or not str(outcome.get("reason", "")).startswith("item_unidentified")
                or self.pending is not None or self.latest is None):
            return outcome
        try:
            report = learner(self.backend, self.latest, args["item"])
        except Stopped as error:
            return {**outcome, "reason": f"{outcome['reason']} Apprentissage interrompu : {error}", "code": "stopped",
                    "learning": {"status": "stopped", "reason": "stopped"}}
        except (Uncertain, InputRefused) as error:
            report = LearnReport("refused", type(error).__name__)
        if report is None:  # apprentissage désactivé : comportement inchangé
            return outcome
        note = {**report.to_dict(), "item": args["item"]}
        if report.attempts:
            try:
                fresh = self.observe()  # lecture neuve : l'ancienne est périmée par les survols
            except Stopped as error:
                return {**outcome, "reason": f"{outcome['reason']} Apprentissage interrompu : {error}",
                        "code": "stopped", "learning": note}
            except Uncertain as error:
                note["after"] = f"unreadable: {error}"
            else:
                second = super().propose(name, args, fresh, before_execute=before_execute, internal=internal)
                if second.get("status") == "refused" and str(second.get("reason", "")).startswith("item_unidentified"):
                    return {**second, "reason": second["reason"] + learning_motive(report), "learning": note}
                return {**second, "learning": note}
        return {**outcome, "reason": outcome["reason"] + learning_motive(report), "learning": note}


def learning_motive(report):
    """Phrase de motif de l'apprentissage en mission, ajoutée au refus ``item_unidentified`` qui subsiste."""
    if not report.attempts:
        return f" Apprentissage par survol : aucun survol ({report.reason}, budget restant {report.budget_left})."
    states = ", ".join(status for _, status in report.attempts)
    return (f" Apprentissage par survol : {len(report.attempts)} survol(s) ({states}), "
            f"{len(report.learned)} apprise(s), budget restant {report.budget_left}.")


def screen_managed_session(engine, memory, world, source, agent, control):
    """``ManagedSession`` dont ``mission_create`` réarme le budget de survols d'apprentissage de ``control`` : une
    mission enregistrée (réponse sans erreur) repart avec ``max_hover_per_mission`` survols et sans empreinte déjà
    tentée ; jamais entre deux actions d'une même mission (``mission_advance``, ``mission_plan``)."""
    from minecraftia.manager import ManagedSession

    class ScreenManagedSession(ManagedSession):
        def mission_create(self, mission_id, objective, transfer, night=None):
            try:  # une création rejouée (même identifiant, même contenu) ne réarme jamais le budget
                known = self.memory.get_mission(*self.scope, mission_id) is not None
            except Uncertain:
                known = False
            result = super().mission_create(mission_id, objective, transfer, night)
            if not known:
                control.reset_hover_budget()
            return result

    session = ScreenManagedSession(engine, memory, world, source, agent)
    # Cassage d'un bloc : les temps appris sont mémorisés pour ce monde seulement (table ``break_times``, additive).
    attach, store = getattr(control, "attach_break_memory", None), getattr(memory, "break_time_store", None)
    if callable(attach) and callable(store) and getattr(control, "breaking", None) is not None:
        attach(store(session.world))
        drops, drop_store = getattr(control, "attach_drop_memory", None), getattr(memory, "drop_store", None)
        if callable(drops) and callable(drop_store):
            drops(drop_store(session.world))  # objet obtenu appris (table ``drop_outcomes``, additive)
    # E8.5 lot 2 : sous-missions asynchrones (``delegate`` avec ``criteria.goal``) et ``recipe`` sur le backend écran.
    # Seul le backend écran les exécute ; avec un contrôleur sans livre de recettes, ``recipe`` refuse proprement.
    if hasattr(control, "internal") and hasattr(control, "_recipes"):
        from runtime.screen_goals import ScreenGoalEnv

        session.goal_env_factory = lambda performer: ScreenGoalEnv(engine, control, performer=performer)
        session.recipe_book = control._recipes
    return session


def build_screen_control(hwnd=None, *, observer=None, desktop=None, target=None, inputs=None, monitor=None,
                         qualified=(), planner=None, limits=DEFAULT_LIMITS, settle=0.0, start=True,
                         fixed=DEFAULT_FIXED_KEYS, max_rereads=MAX_REREADS, reread_delay=REREAD_DELAY,
                         aim_path=None, aim_limits=DEFAULT_AIM_LIMITS, open_settle=OPEN_SETTLE, internal=(),
                         recipe_book=None, breaking=None, drop_check=None, break_times=None, fighting=None,
                         prime_mouse=True, **observer_options):
    """``ScreenControl`` prêt pour ``Engine``. Tout se fournit déjà construit (tests) ou se construit :

    - ``observer`` ou les options de ``build_screen_observer`` (``hwnd``, ``instance_dir``, ``source``…) ;
    - ``inputs`` ou ``desktop`` (``Windows`` par défaut) + ``target`` (fenêtre choisie par ``hwnd``) + ``monitor``
      (``SessionMonitor`` par défaut) ;
    - ``start`` : prend le verrou d'entrées et démarre le moniteur ; le fermer par ``close()`` ou ``with`` ;
    - ``open_settle`` : s entre l'entrée d'ouverture et sa rafale de preuve (réglable pour la qualification) ;
    - ``breaking`` : ``BreakPermissions`` de la session (clé ``breaking``) ; sans elles ``break_block`` n'existe pas ;
      ``drop_check`` et ``break_times`` : vérificateur d'objet obtenu et temps de cassage (tests) ;
    - ``aim_path`` : fichier local ignoré de la calibration du regard (aucune écriture sans lui) ;
    - ``internal`` : capacités internes de sous-mission exécutables (``INTERNAL_QUALIFIED``), ``recipe_book`` :
      appelable sans argument qui rend le ``RecipeBook`` de la session (E8.5 lot 1).

    Le HWND du ``target`` doit être celui de la source de trames de l'observateur."""
    instance_dir = observer_options.get("instance_dir") or getattr(observer_options.get("screen"), "instance_dir", None)
    if observer is None:
        if "source" not in observer_options and "api" not in observer_options:
            desktop = Windows() if desktop is None else desktop
            observer_options["api"] = DesktopApi(desktop)
        observer = build_screen_observer(hwnd, **observer_options)
    if inputs is None:
        hwnd = hwnd if hwnd is not None else getattr(observer.source, "hwnd", None)
        if type(hwnd) is not int or hwnd <= 0:
            raise Uncertain("Indiquer le HWND de la fenêtre du jeu.")
        desktop = Windows() if desktop is None else desktop
        target = desktop.choose(hwnd) if target is None else target
        monitor = SessionMonitor() if monitor is None else monitor
        inputs = ScreenInputs(desktop, target, observer.source, monitor=monitor, limits=limits)
    source_hwnd = getattr(observer.source, "hwnd", None)
    if source_hwnd is not None and inputs.target.get("hwnd") != source_hwnd:
        raise Uncertain("La fenêtre des entrées doit être celle de la source de trames.")
    control = ScreenControl(observer, inputs, qualified=qualified, planner=planner, limits=limits, settle=settle,
                            prime_mouse=prime_mouse,
                            fixed=fixed, max_rereads=max_rereads, reread_delay=reread_delay, aim_path=aim_path,
                            aim_limits=aim_limits, open_settle=open_settle, internal=internal,
                            recipe_book=recipe_book, instance_dir=instance_dir, breaking=breaking,
                            drop_check=drop_check, break_times=break_times, fighting=fighting)
    return control.start() if start else control


# ---------------------------------------------------------------------------------------------------
# Session interactive d'opérateur (E6.4, ligne E1 de la section 5.1 de docs/execution-ecran.md)
# ---------------------------------------------------------------------------------------------------

SESSION_HELP = (
    "maintain [pause_exit|f3_open|park]   un cycle d'entretien (au plus une entrée), relecture et preuve",
    "look <lacet°> <tangage°>             regard en un mouvement, prouvé par F3",
    "open | close                         coffre visé / fermeture, par Engine.propose (même circuit de validation)",
    "sleep                                coucher dans le lit autorisé visé, de nuit établie (clic droit, par "
    "Engine.propose) ; attend ensuite le réveil, lectures seules",
    "day-sync                             solo seulement : Échap (pause), lit l'heure exacte dans level.dat, adopte la "
    "base, ferme la pause",
    "time [<secondes>]                    lecture seule : heure du jeu estimée, temps avant la nuit ; avec une durée, "
    "la tâche finit-elle avant la nuit",
    "pickup <case>                        prise de la pile de la case (clic gardé), preuve par relecture garée",
    "place <case> [<objet> <quantité>]    pose de la pile portée dans la case vide, preuve par relecture garée",
    "transfer <case>                      Maj + clic gardé : pile entière de la case vers l'autre inventaire, preuve "
    "par relecture garée",
    "split <source> <quantité> <case>…    prise partielle : <quantité> objets par case de destination (clics droits), "
    "preuve par relecture garée",
    "craft <objet> <n>                    fabrication rapide de <n> exemplaires (établi ou grille 2 x 2 ouvert), "
    "résultat lu avant la prise",
    "smelt <objet> <n> [combustible]      cuisson au four ouvert : charge combustible et entrée, répond tout de suite "
    "(durée annoncée), n'attend pas",
    "smelt_status                         lecture seule de la cuisson en cours (progression, temps écoulé et restant)",
    "collect                              prend la sortie du four (Maj + clic) si tout est cuit ou si l'échéance est "
    "passée, preuve par relecture",
    "smelt_forget                         oublie la cuisson mémorisée (aucune entrée)",
    "hover <case>                         survole la case (aucun clic), lit l'infobulle, regare le pointeur",
    "learn [<quantité>…]                  apprend par survol les piles non identifiées (budget borné, ID4)",
    "reconcile                            relit sans entrée l'effet resté sans preuve",
    "resume                               lève la suspension (décision de l'opérateur)",
    "observe | status | help | quit       lecture seule, état, aide, fin",
)
_ACTIONS = {"maintain", "day-sync", "look", "open", "close", "sleep", "pickup", "place", "transfer", "hover", "learn",
            "split", "craft", "smelt", "collect"}


def _plain(value):
    try:
        return jsonable(value)
    except Uncertain:
        return str(value)


def write_png(path, frame):
    """Écrit une trame RGB 8 bits en PNG (Pillow), sans surcharger un fichier existant."""
    from PIL import Image

    width, height = frame.width, frame.height
    if (type(width) is not int or type(height) is not int or width <= 0 or height <= 0
            or len(frame.rgb) < width * height * 3):
        raise Uncertain("Trame invalide : aucune trace écrite.")
    image = Image.frombytes("RGB", (width, height), bytes(frame.rgb[:width * height * 3]))
    with Path(path).open("xb") as out:
        image.save(out, format="PNG", compress_level=1)


def _journal_line(log, event):
    log.write(json.dumps(event, ensure_ascii=True, allow_nan=False, default=str) + "\n")
    log.flush()


def _number(text):
    value = float(text)
    if value != value or abs(value) > 360:
        raise ValueError("Degrés finis attendus.")
    return value


def _craft_command(control, recipes, rest):
    """``craft <objet> <n>`` : recettes de l'objet dans le livre de la session, première réalisable avec le stock lu."""
    if len(rest) != 2 or not rest[1].isdigit() or int(rest[1]) < 1:
        return {"status": "refused", "reason": "craft <objet> <n> : objet (minecraft:hopper ou hopper) et quantité "
                                               "entière positive."}
    if recipes is None:
        return {"status": "refused", "reason": "Aucun livre de recettes branché sur cette session."}
    try:
        book = recipes()
    except (Uncertain, OSError, ValueError) as error:
        return {"status": "refused", "reason": f"Recettes illisibles : {error}"}
    item = rest[0] if ":" in rest[0] else f"minecraft:{rest[0]}"
    candidates = book.recipes_for(item)
    if not candidates:
        return {"status": "refused", "reason": f"Aucune recette façonnée ou sans forme pour {item}."}
    return control.craft_items(candidates, int(rest[1]), book=book).to_dict()


def _smelt_command(control, recipes, rest):
    """``smelt <objet> <n> [combustible]`` : cuisson de ``n`` exemplaires de l'objet à cuire (ou produit) au four
    ouvert, avec le livre de recettes de la session."""
    if len(rest) not in (2, 3) or not rest[1].isdigit() or int(rest[1]) < 1:
        return {"status": "refused", "reason": "smelt <objet> <n> [combustible] : objet (raw_iron ou "
                                               "minecraft:raw_iron), quantité entière positive, combustible "
                                               "facultatif."}
    if recipes is None:
        return {"status": "refused", "reason": "Aucun livre de recettes branché sur cette session."}
    try:
        book = recipes()
    except (Uncertain, OSError, ValueError) as error:
        return {"status": "refused", "reason": f"Recettes illisibles : {error}"}
    names = [name if ":" in name else f"minecraft:{name}" for name in (rest[0], *rest[2:])]
    return control.smelt_items(names[0], int(rest[1]), book=book, fuel=names[1] if len(names) > 1 else None).to_dict()


def _day(control, **options):
    """Heure du jeu estimée par l'observateur (lecture seule), ou ``None`` si le backend ne la fournit pas."""
    estimate = getattr(control, "day_estimate", None)
    return None if estimate is None else estimate().to_dict(**options)


def _time_command(control, rest):
    """``time [<secondes>]`` : lecture (aucune entrée) puis heure estimée ; avec une durée, la tâche finit-elle avant la
    nuit et faut-il dormir. Météo inconnue : la nuit la plus proche est retenue."""
    if len(rest) > 1:
        return {"status": "refused", "reason": "time [<secondes>]"}
    seconds = None
    if rest:
        try:
            seconds = float(rest[0])
        except ValueError:
            seconds = None
        if seconds is None or not seconds >= 0 or seconds == float("inf"):
            return {"status": "refused", "reason": "time [<secondes>] : durée finie positive ou nulle attendue."}
    try:
        control.observe_report(False)
    except Uncertain as error:  # lecture impossible : l'estimation reste étendue par ce que l'on sait déjà
        read_error = str(error)
    else:
        read_error = None
    estimate = getattr(control, "day_estimate", None)
    if estimate is None:
        return {"status": "refused", "reason": "Ce backend ne fournit pas l'heure du jeu."}
    estimate = estimate()
    result = {"status": "info", "day": estimate.to_dict(), "read_error": read_error}
    if seconds is not None:
        result["task"] = finishes_before_night(estimate, seconds).to_dict()
        result["advice"] = sleep_advice(estimate, seconds).to_dict()
    return result


def await_wake(control, desktop, *, wait=SLEEP_WAIT, poll=SLEEP_POLL):
    """Après un coucher prouvé (écran du lit lu) : **lectures seules**, aucune entrée, jusqu'au réveil reconnu ou à
    ``wait`` s. Le réveil est établi quand la vue de jeu revient avec la phase « jour » et le compteur dérivés (le
    lecteur exige le séjour au lit et le même lit ; un ciel de jour le confirme, un ciel de nuit l'abandonne ; sans
    ciel décidable à l'horizontale, le réveil est inféré de la sortie du lit). Rend ``woke``, ``asleep`` (encore au
    lit à l'échéance) ou ``unconfirmed`` (vue de jeu sans réveil recoupé, ou lectures impossibles)."""
    deadline = control.inputs.clock() + wait
    reads, last, seen_bed = 0, "aucune lecture", False
    while True:
        desktop.check_stop()
        control.guard()
        try:
            read = control.observe_report(False)
        except Uncertain as error:
            last = str(error)
        else:
            reads += 1
            observation = read.observation
            interface = observation.interface.value if observation.interface.ok else None
            if interface is Interface.BED:
                seen_bed, last = True, "encore au lit"
            elif interface is Interface.WORLD:
                phase = observation.confirmed_phase()
                if phase == "jour" and observation.world.day_tick.ok:
                    return {"status": "woke", "reads": reads, "day_tick": observation.world.day_tick.value}
                last = f"vue de jeu sans réveil recoupé : {observation.world.phase.evidence}"
                seen_bed = False
            else:
                last = f"interface {interface.value if interface is not None else 'illisible'}"
        if control.inputs.clock() >= deadline:
            return {"status": "asleep" if seen_bed else "unconfirmed", "reads": reads, "reason": last}
        control._pause(poll)


@dataclass(frozen=True)
class SkyLook:
    """Issue de ``look_for_sky`` : ``night`` ou ``day`` (ciel lu regard levé, rafale valide), ``undecided`` (ciel
    indécidable), ``failed`` (regard levé non obtenu ou lecture impossible), ``too_slow`` (durée au-delà de
    ``budget``). ``restored`` : le retour sur l'orientation d'origine est aligné (la preuve du lit reste à faire)."""

    status: str
    reason: str
    seconds: float
    restored: bool
    budget: float = SKY_BUDGET
    read: object = field(default=None, repr=False, compare=False)  # ``SkyRead`` de la rafale du ciel

    def to_dict(self):
        return {"status": self.status, "reason": self.reason, "seconds": round(self.seconds, 2),
                "restored": self.restored, "budget": self.budget}


def look_for_sky(control, desktop, origin, *, pitch=RAISED_PITCH, budget=None, read_before=None):
    """Lève le regard, lit le ciel sur une rafale neuve, puis revient à ``origin = (lacet, tangage)`` : **trois**
    étapes bornées, chaque mouvement par ``ScreenControl.look_by`` (un mouvement continu vérifié par F3, même circuit
    d'entrées : garde, focus, F8, relâchement), chaque lecture distincte après le mouvement. Durée totale mesurée et
    bornée : au-delà de ``read_before`` s le ciel n'est plus lu (retour immédiat), au-delà de ``budget`` s le verdict
    est ``too_slow`` (aucun clic ensuite). F8 et perte de focus (``InputAborted``, ``Stopped``) remontent après le
    relâchement : le regard n'est alors pas rendu, l'opérateur reprend la main."""
    budget = SKY_BUDGET if budget is None else budget
    read_before = SKY_READ_BEFORE if read_before is None else read_before
    clock = control.inputs.clock
    started = clock()
    desktop.check_stop()
    control.guard()
    status, reason, sky, read = "failed", "", None, None
    raised = control.look_by(0.0, min(0.0, pitch - origin[1]))
    if raised.status != "aligned":
        reason = f"regard levé non obtenu ({raised.status} : {raised.reason})"
    elif clock() - started > read_before:
        status, reason = "too_slow", f"regard levé trop lent ({clock() - started:.1f} s) : ciel non lu"
    else:
        try:
            read = control.read_sky()
        except Stopped:
            raise
        except Uncertain as error:
            reason = f"lecture du ciel impossible : {error}"
        else:
            sky, reason = read.sky, read.reason
            status = {"nuit": "night", "jour": "day"}.get(sky, "undecided")
    restored = _look_back(control, origin)
    seconds = clock() - started
    if seconds > budget and status == "night":
        status, reason = "too_slow", f"durée du regard levé {seconds:.1f} s au-delà de {budget:g} s"
    return SkyLook(status, reason, seconds, restored, budget, read)


def _look_back(control, origin):
    """Retour sur l'orientation d'origine depuis l'orientation relue par F3 ; vrai si le regard est aligné. Jamais
    de renvoi sur un échec : le moteur refusera ensuite faute de lit visé relu."""
    try:
        read = control.observe_report(False)
    except Stopped:
        raise
    except Uncertain:
        return False
    orientation, _ = f3_orientation(read)
    if orientation is None:
        return False
    back = control.look_by(angle_difference(origin[0], orientation[0]), origin[1] - orientation[1])
    return back.status == "aligned"


def _sleep_command(control, engine, config, desktop, rest):
    """``sleep`` : une seule action bornée (clic droit sur le lit) par ``Engine.propose`` ; refus lisible avant toute
    entrée ; preuve par l'écran du lit lu sur une observation distincte, puis réveil attendu par lectures seules.

    Phase (E8.4) : confirmée par le compteur (réveil observé), elle suffit. Sinon, l'estimation de l'heure tranche
    d'abord : jour certain, ``not_night`` sans bouger ; **nuit certaine avec sa marge** (tout l'intervalle dans la
    fenêtre de sommeil au seuil clair), on s'y fie sans regard levé ni ciel ; heure inconnue, abandonnée ou
    ambiguë (intervalle à cheval sur le début ou la fin de la nuit) : le regard est levé pour lire le ciel
    (``look_for_sky``, bornée) et revient sur le lit : le clic n'est proposé que si le ciel levé est « nuit » **et**
    si le lit autorisé est de nouveau le bloc visé relu par F3 (``sleep_blocker`` complet sur une lecture neuve). Un
    ciel « jour » refuse ``not_night`` ; un ciel indécidable, un retour manqué ou une durée dépassée refusent sans
    clic. La nuit retenue (ciel ou heure)
    n'est retenue que pour ce clic (``SKY_VALIDITY`` s, même session) puis oubliée."""
    if rest:
        return {"status": "refused", "reason": "sleep : aucun argument."}
    before = engine.observe()
    sky_reading = None
    if before.reading.phase is None:
        blocker = sleep_blocker(config, before, check_phase=False)
        if blocker is not None:
            return {"status": "refused", "code": blocker[0], "reason": blocker[1], "day": _day(control)}
        estimate = getattr(control, "day_estimate", None)
        current = estimate() if estimate is not None else None
        # Une heure reprise de la mémoire du monde (``origin: restored``) ne décide rien ici, ni clic ni refus : seule
        # une base d'un réveil observé le fait ; sinon le ciel levé est lu comme pour une session neuve.
        known = current.night() if current is not None and getattr(current, "origin", "wake") != "restored" else None
        if known is False:
            return {"status": "refused", "code": "not_night", "day": _day(control),
                    "reason": "L'heure estimée dit certainement « jour » : le jeu refuserait (« You can only sleep at "
                              "night »). Aucun regard levé."}
        if known is True:
            # Heure connue (base d'un réveil observé) qui annonce la nuit avec sa marge : tout l'intervalle est dans la
            # fenêtre de sommeil, seuil clair (le plus tardif, météo non lue). On s'y fie : ni regard levé ni ciel.
            control.observer.attest_night(before.session_id, "heure estimée : nuit établie avec sa marge")
            try:
                return _sleep_click(control, engine, config, desktop, None,
                                    clock={"night": True, "source": "day_clock", "day": _day(control)})
            finally:
                control.observer.clear_sky()
        origin = (before.reading.yaw, before.reading.pitch)
        look = look_for_sky(control, desktop, origin)
        sky_reading = look.to_dict()
        if look.status != "night":
            code = {"day": "not_night", "undecided": "sky_undecided", "too_slow": "sky_too_slow"}.get(
                look.status, "sky_look_failed")
            reason = ("Le ciel lu regard levé est « jour » : le jeu refuserait (« You can only sleep at night »)."
                      if look.status == "day" else look.reason)
            return {"status": "refused", "code": code, "reason": reason, "sky": sky_reading, "day": _day(control)}
        sky = look.read
        if sky is None or sky.sky != "nuit":
            return {"status": "refused", "code": "sky_look_failed", "sky": sky_reading,
                    "reason": "Lecture du ciel absente.", "day": _day(control)}
        control.observer.attest_sky(sky)
    try:
        return _sleep_click(control, engine, config, desktop, sky_reading)
    finally:
        clear = getattr(control.observer, "clear_sky", None)
        if clear is not None:
            clear()


def _sleep_click(control, engine, config, desktop, sky_reading, clock=None):
    """Dernière lecture, blocage complet puis le clic unique : le lit autorisé doit être visé sur une lecture neuve."""
    before = engine.observe()
    blocker = sleep_blocker(config, before)
    if blocker is not None:
        refused = {"status": "refused", "code": blocker[0], "reason": blocker[1], "day": _day(control)}
        if clock is not None:
            refused["clock"] = clock
        if sky_reading is not None:
            refused["sky"] = sky_reading
            if blocker[0] in ("bed_not_targeted", "bed_not_authorized"):
                refused["reason"] += " Le retour sur le lit n'est pas confirmé : aucun clic."
        return refused
    result = _plain(engine.propose("sleep", {}, before))
    if sky_reading is not None:
        result["sky"] = sky_reading
    if clock is not None:
        result["clock"] = clock
    if result.get("status") == "confirmed":
        result["wake"] = await_wake(control, desktop, wait=SLEEP_WAIT, poll=SLEEP_POLL)
        result["day"] = _day(control)
    elif result.get("code") == "effect_unverified":
        result["hint"] = ("Écran du lit non lu : causes possibles (message de la barre d'action non lu) : monstres "
                          "proches, lit occupé ou trop loin, pas la nuit. reconcile relit sans renvoyer le clic.")
    return result


def screen_session(control, config, *, reports, hwnd=None, focus=False, read_line=input, write=print,
                   arm_word=ARM_WORD, recipes=None):
    """Session interactive journalisée pour l'opérateur, sur le modèle de ``qualify_game`` : **armée par saisie
    explicite** (aucune lecture ni entrée avant), une commande = une action bornée, arrêt par F8 ou fichier d'arrêt
    (vérifiés avant chaque commande, puis avant chaque étape par l'exécuteur), journal JSON dans ``reports``.

    ``control`` : ``ScreenControl`` démarré (verrou d'entrées pris, moniteur actif) ; ``config`` : ``Config`` de la
    session (zone, coffres) pour ``Engine`` ; ``focus`` : donne le premier plan avant chaque commande (aucune entrée
    de jeu). ``open`` et ``close`` passent par ``Engine.propose`` ; entretien, regard, prise et pose appellent le
    backend directement. Tant qu'un effet reste sans preuve (``Engine.pending``, ``stack_pending``), seules la
    réconciliation, la levée de suspension, la lecture et l'état sont acceptés : jamais de renvoi.

    ``recipes`` (facultatif) : appelable sans argument qui rend le ``RecipeBook`` de la session (lu une fois, à la
    première commande ``craft`` ; ``scripts/mc.py`` le branche sur les jars du client). Sans lui, ``craft`` est
    refusé."""
    write("Session d'opérateur MinecraftIA (essais en jeu, monde de qualification isolé et restauré).")
    write("Qualification : " + "; ".join(f"{name} {text}" for name, text in SESSION_QUALIFICATION.items()))
    write("Vérifiez : monde isolé restauré, F8 à portée de main, aucun autre joueur ni autre fenêtre à saisir.")
    if read_line(f"Saisir {arm_word} pour armer cette session > ").strip() != arm_word:
        raise Uncertain("Session annulée avant toute entrée.")
    reports = Path(reports)
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"screen-session-{uuid4().hex}.jsonl"
    engine, desktop = Engine(config, control), control.inputs.desktop
    sent = 0
    write(f"Journal de session {path}")
    write("Commandes : " + " | ".join(SESSION_HELP))
    with path.open("x", encoding="utf-8") as log:
        _journal_line(log, {"event": "start", "version": 1, "hwnd": hwnd, "focus": focus,
                            "qualified": sorted(control.qualified), "qualification": SESSION_QUALIFICATION,
                            "at": time.time()})

        def finish(status, **extra):
            _journal_line(log, {"event": "closed", "status": status, "at": time.time(), **extra})
            return {"receipt": str(path), "status": status, **extra}

        def run(name, rest):
            if name == "help":
                return {"status": "info", "commands": list(SESSION_HELP)}
            if name == "status":
                return {"status": "info", "capabilities": list(control.capabilities), "suspended": control.suspended,
                        "engine_pending": engine.pending is not None,
                        "stack_pending": control.stack_pending is not None,
                        "batch_pending": control.batch_pending is not None, "carried": control.carried,
                        "smelting": (control.smelt_job.to_dict(control.inputs.clock())
                                     if control.smelt_job is not None else None),
                        "day": _day(control)}
            if name == "observe":
                read = control.observe_report(False)
                return {"status": "info", "interface": _plain(read.observation.interface),
                        "needs_parking": read.needs_parking,
                        "problems": [problem.code for problem in read.observation.problems]}
            if name == "time":
                return _time_command(control, rest)
            if name == "resume":
                control.resume_maintenance()
                return {"status": "info", "suspended": control.suspended}
            if name == "smelt_status":  # lecture seule : jamais bloquée par une suspension, aucun clic
                return control.smelt_status().to_dict()
            if name == "smelt_forget":
                return control.forget_smelt()
            if name == "reconcile":
                if engine.pending is not None:
                    return _plain(engine.reconcile())
                if control.stack_pending is not None:
                    return _plain(control.reconcile_stack())
                if control.batch_pending is not None:
                    return _plain(control.reconcile_batch().to_dict())
                return {"status": "refused", "reason": "Aucun effet en attente."}
            if name not in _ACTIONS:
                return {"status": "refused", "reason": f"Commande inconnue : {name} (help)."}
            if engine.pending is not None or control.stack_pending is not None or control.batch_pending is not None:
                return {"status": "refused", "reason": "Un effet reste sans preuve : reconcile d'abord (aucun renvoi)."}
            if name == "maintain":  # donne lui-même le premier plan (``focus``) avant sa lecture
                return _plain(control.maintain_once(rest[0] if rest else None, focus=focus))
            if name == "day-sync":  # idem : le premier plan se donne avant sa lecture
                if rest:
                    return {"status": "refused", "reason": "day-sync : aucun argument."}
                return control.sync_day_from_save(focus=focus).to_dict()
            if focus:  # N10 : le premier plan se donne avant la lecture, jamais pendant un plan d'entrées
                _, refusal = control.focus_before_read()
                if refusal is not None:
                    return _plain(refusal)
            if name == "look":
                if len(rest) != 2:
                    return {"status": "refused", "reason": "look <lacet°> <tangage°>"}
                return _plain(control.look_by(_number(rest[0]), _number(rest[1])))
            if name == "sleep":
                return _sleep_command(control, engine, config, desktop, rest)
            if name in ("open", "close"):
                # Même lecture que ``json --screen`` : un menu de coffre lu avec des cases sous le curseur déclenche
                # un stationnement borné et prouvé avant la lecture (``observe_idle``), sinon ``close`` n'est pas
                # offert. Levé pour cette seule lecture : ``observe``, ``status`` et les autres commandes ne bougent
                # rien.
                previous, control.auto_park = control.auto_park, True
                try:
                    before = engine.observe()
                finally:
                    control.auto_park = previous
                return _plain(engine.propose(name, {}, before))
            if name == "learn":
                if any(not item.isdigit() or int(item) < 1 for item in rest):
                    return {"status": "refused", "reason": "learn [<quantité>…] : entiers positifs attendus."}
                return control.learn_by_hover(frozenset(int(item) for item in rest) or None).to_dict()
            if name == "split":
                if len(rest) < 3 or any(not item.isdigit() for item in rest) or int(rest[1]) < 1:
                    return {"status": "refused", "reason": "split <source> <quantité> <destination>… : entiers, "
                                                           "quantité positive, au moins une destination."}
                return control.split_slots(int(rest[0]), int(rest[1]), tuple(int(item) for item in rest[2:])).to_dict()
            if name == "craft":
                return _craft_command(control, recipes, rest)
            if name == "smelt":
                return _smelt_command(control, recipes, rest)
            if name == "collect":
                if rest:
                    return {"status": "refused", "reason": "collect : aucun argument."}
                return control.collect_smelt().to_dict()
            if not rest or not rest[0].isdigit():
                return {"status": "refused", "reason": f"{name} <case> : indice entier attendu."}
            if name == "hover":
                return control.hover_slot(int(rest[0])).to_dict()
            if name == "pickup":
                return _plain(control.pickup_slot(int(rest[0])))
            if name == "transfer":
                if len(rest) != 1:
                    return {"status": "refused", "reason": "transfer <case>"}
                return _plain(control.transfer_slot(int(rest[0])))
            carried = None
            if len(rest) == 3 and rest[2].isdigit():
                carried = (rest[1], int(rest[2]))
            elif len(rest) != 1:
                return {"status": "refused", "reason": "place <case> [<objet> <quantité>]"}
            return _plain(control.place_slot(int(rest[0]), carried=carried))

        while True:
            try:
                desktop.check_stop()
            except ControlError as error:  # F8 ou fichier d'arrêt : fin de session, rien n'est envoyé
                write(str(error))
                return finish("stopped", reason=str(error))
            try:
                line = read_line("Commande > ").strip()
            except (EOFError, KeyboardInterrupt):
                return finish("closed", reason="input_closed")
            if not line:
                continue
            name, *rest = line.split()
            if name == "quit":
                return finish("closed", reason="quit")
            event = {"event": "command", "line": line, "at": time.time()}
            try:
                result = run(name, rest)
            except Stopped as error:  # F8 pendant la commande : relâché par l'exécuteur, fin de session
                event["result"] = {"status": "stopped", "reason": str(error)}
                event["journal"] = [e for e in control.journal_dicts() if e["index"] > sent]
                _journal_line(log, event)
                write(str(error))
                return finish("stopped", reason=str(error))
            except InputAborted as error:  # entrée interrompue : l'effet possible reste à prouver (reconcile)
                result = {"status": "interrupted", "code": error.code, "reason": str(error),
                          "emitted": error.emitted, "released": list(error.released),
                          "release_errors": list(error.release_errors)}
            except (ValueError, OSError, ControlError) as error:  # refus, lecture impossible, commande mal formée
                result = {"status": "error", "reason": str(error) or type(error).__name__}
            entries = [entry for entry in control.journal_dicts() if entry["index"] > sent]
            sent = max([sent, *(entry["index"] for entry in entries)])
            event["result"], event["journal"] = result, entries
            _journal_line(log, event)
            write(json.dumps({key: result[key] for key in ("status", "reason", "code", "effect") if key in result},
                             ensure_ascii=True, default=str))
            if result.get("code") == "stopped":  # arrêt d'urgence rendu par Engine : fin de session
                return finish("stopped", reason=str(result.get("reason", "")))


__all__ = [
    "ARM_WORD", "INTERNAL_QUALIFIED", "OPERATOR_QUALIFIED", "SESSION_QUALIFICATION", "SESSION_QUALIFIED",
    "ClickRecord", "Holds",
    "HoverResult", "InputAborted",
    "InputReport", "InputStopped", "LearnReport", "LookResult", "MaintenanceCycle", "MaintenanceEntry", "DaySync",
    "MaintenanceResult", "ScreenControl", "ScreenInputs", "SessionMonitor", "StackPending", "StackResult",
    "await_wake", "build_screen_control", "load_aim", "monitor_loop", "release_codes", "run_monitor", "save_aim",
    "screen_session",
]
