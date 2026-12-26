"""Provider-independent state and one-action contract."""

import math
import re
import time
from dataclasses import asdict, dataclass, replace

from .interactions import near, plan, verify
from .navigation import ORIGIN_ERROR, POSITION_ERROR, Action, bed_distance, check_state, verify_motion
from .state import FocusLost, Reading, Uncertain, start_anywhere, vector
from .survival import SurvivalLimits, damage_between
from .terrain import MAX_DROP, MIN_SEGMENT, PROBE_RANGE, STANDING_EYE, direction, floor_level, same_floor, traversed
from .transaction import transact

VERSION = 1
MAX_AGE = 1.5
# Récolte en 20 s au plus (décision du joueur, 2026-12-18) : une lecture neuve de moins de ``REUSE_AGE`` s, prise
# **sans aucune exécution depuis**, sert directement de lecture de départ d'un pas **interne** de sous-mission (au lieu
# d'une relecture identique) ; une proposition du protocole est toujours relue. ``MAX_AGE`` borne toujours l'envoi.
REUSE_AGE = 0.35
HANDS_RETRIES = 4  # relectures de la main après une action (objet ramassé pendant l'appui, fond sombre dans l'eau)
HANDS_RETRY_DELAY = 0.25
# Essai 10.102 (2026-12-18) : une bulle (recette débloquée au premier ramassage, succès) recouvre quelques secondes la
# ligne du bloc visé ; la lecture de confirmation de la cible est relue sans entrée, jusqu'à ~10 s (une bulle : 5 s).
TARGET_FIELDS = frozenset({"target_block", "target_type"})
TARGET_RETRIES = 20
TARGET_RETRY_DELAY = 0.5
ITEM = re.compile(r"[a-z0-9_.-]+:[a-z0-9_./-]+")
BLOCK = {"type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3}


def integer(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


RULES = {
    "walk": ("Avancer brièvement dans la vue de jeu.", {"ms": integer(50, 120)}),
    "look": ("Ajuster brièvement la caméra.", {"dx": integer(-12, 12), "dy": integer(-12, 12)}),
    "navigate": ("Faire un pas vers un bloc connu sur le trajet dégagé du backend.", {"target": BLOCK}),
    "target": ("Viser un bloc connu et à portée. Avec la clé de session breaking, aussi un bloc cassable autorisé "
               "(son identifiant est vérifié ensuite par break_block).", {"target": BLOCK}),
    "open": ("Ouvrir le coffre (de jour), l'établi ou le four autorisé effectivement visé.", {}),
    "close": ("Quitter le coffre, l'établi ou le four avec le curseur vide.", {}),
    "sleep": ("Utiliser de nuit le lit autorisé et effectivement visé.", {}),
    "transfer_exact": ("Transférer une quantité exacte et vérifier les deux inventaires.", {
        "direction": {"type": "string", "enum": ["take", "deposit"]},
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
        "quantity": integer(1, 2304),
    }),
    # Cassage d'un bloc (docs/monde-casser.md, C2) : n'existe que si la session l'autorise (clé ``breaking``) ; absente
    # du catalogue sinon. ``block`` est l'identifiant attendu : le backend refuse si F3 lit autre chose.
    "break_block": ("Casser le bloc visé, autorisé par la session, par un appui maintenu surveillé.", {
        "target": BLOCK,
        "block": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
        # ``collect`` (défaut faux, ajout additif v1, décision du joueur 2026-12-18) : après un cassage prouvé, la
        # session enchaîne le but ``collect_drops`` comme étape suivante distincte (propre observation, propre preuve).
        "collect": {"type": "boolean", "optional": True},
    }),
    # Poser un bloc (docs/monde-poser.md) : offerte seulement si la session porte une permission ``placing``.
    "place_block": ("Poser l'objet tenu (bloc autorisé par la session) dans une case libre autorisée, contre un appui "
                    "plein ou, accroupi, contre un bloc interactif (coffre, établi, four…).",
                    {"target": BLOCK, "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"}}),
}

ACTION_EVIDENCE = {
    "walk": ("Phase connue, vue de jeu, trajet dégagé et marge du pas. De nuit, direction du lit.",
             "Déplacement vers l’avant dans la marge, caméra stable, joueur arrêté."),
    "look": ("Vue de jeu, deltas non nuls dans les limites et hors butée.",
             "Position stable, variation des angles dans le sens demandé."),
    "navigate": ("Bloc autorisé (coffre, lit, établi, four), trajet dégagé et marge du pas. Un coffre exige le jour.",
                 "Un pas horizontal d’au plus un bloc dans la direction du bloc, dans la zone."),
    "target": ("Bloc autorisé (coffre, lit, établi, four) à portée en vue de jeu. Un coffre exige le jour. Avec la "
               "clé breaking (docs/monde-recolter.md) : aussi un bloc permis par la zone et la permission de cassage "
               "(jamais une station), œil à au plus la portée du cassage du centre du bloc.",
               "Position stable, coordonnées et type du bloc visé confirmés. Bloc cassable : coordonnées seules (le "
               "type n'est pas une station ; break_block vérifie l'identifiant lu par F3)."),
    "open": ("Vue de jeu, mains vides et bloc autorisé effectivement visé à portée, relu par F3 (coffre, de jour ; "
             "établi ou four déclarés).",
             "Position et caméra stables, menu du même coffre, ou menu d'établi ou de four reconnu."),
    "close": ("Menu de coffre, d'établi ou de four, curseur vide.",
              "Position et caméra stables, retour en vue de jeu."),
    "sleep": ("Nuit, mains vides, lit autorisé visé à portée avec marge de réveil.",
              "Sommeil ou cycle sommeil/réveil observé dans la marge du lit."),
    "transfer_exact": ("Jour, coffre autorisé identifié à portée, curseur vide, stocks et place vérifiés.",
                       "Même menu, curseur vide, variations opposées exactes des deux inventaires."),
    "break_block": ("Vue de jeu prouvée (aucun menu), bloc visé lu égal à la cible et à l'identifiant attendu, bloc "
                    "autorisé par les permissions de la session (zone, liste, tags, jamais une station), à portée, "
                    "objet tenu connu quand l'objet obtenu est exigé, aucun effet en attente.",
                    "Lecture complète distincte après stabilisation : le bloc visé n'est plus la cible (cassé, "
                    "confirmed), ou le même bloc (intact prouvé : status failed, code action_failed, à retenter ou "
                    "à changer d'approche), ou illisible ou rétabli (incertain). Le résultat détaillé est dans le "
                    "champ « break » de la réponse ; avec collect vrai, le ramassage est enchaîné ensuite (champ "
                    "« collect »)."),
    "place_block": ("Vue de jeu, case cible dans la zone et la permission de la session (jamais une station), objet "
                    "tenu lu et égal à l'objet demandé, appui plein voisin à portée dont la face est prouvée par le "
                    "regard (appui interactif : touche Sneak du profil liée).",
                    "Position stable ; bloc visé relu égal à la cible avec l'identifiant de l'objet, et quantité tenue "
                    "réduite de un par des lectures distinctes. Bloc toujours absent et quantité inchangée : échec "
                    "prouvé (status failed, code action_failed, champ « place »), rien en attente, l'agent local "
                    "peut réessayer."),
}


# Capacités du catalogue qui n'existent que si la session les autorise (``break_block`` : clé ``breaking``). Les listes
# de capacités d'un observateur (``context.observation``) ne les comptent par défaut pas : rien ne change sans la clé.
OPT_IN = frozenset({"break_block"})
DEFAULT_NAMES = tuple(name for name in RULES if name not in OPT_IN)


# Capacités **internes** (E8.5 lot 1) : réservées aux sous-missions de l'agent local, validées par le même circuit que
# le catalogue (``Engine.propose(..., internal=True)``) mais jamais listées dans ``Engine.capabilities()`` (catalogue de
# la manageuse) ni atteignables sans ``internal=True`` (le protocole JSON/MCP ne le passe jamais). Paramètres
# ``optional`` : absents admis. ``craft`` compte des **fabrications** (``times``), pas des produits.
MAX_SCAN_CELLS = 64  # cases au plus par balayage (``scan_area`` avec ``targets``)
MAX_AFLOAT_SECONDS = 600  # s au plus par action de maintien à la surface, que l'appelant peut renouveler
MAX_AFLOAT_CELLS = 16  # cases au plus par observation depuis la surface (``look_afloat``)
INTERNAL_RULES = {
    "craft": ("Fabriquer ``times`` fois une recette dans l'établi ouvert par le moteur.", {
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"}, "times": integer(1, 2304),
        "recipe": {"type": "string", "pattern": f"^{ITEM.pattern}$", "optional": True},
        "prefer": {"type": "array", "items": {"type": "string"}, "maxItems": 16, "optional": True}}),
    "smelt": ("Charger le four ouvert par le moteur et démarrer la cuisson (réponse immédiate, aucune attente).", {
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"}, "quantity": integer(1, 64),
        "fuel": {"type": "string", "pattern": f"^{ITEM.pattern}$", "optional": True}}),
    "collect": ("Prendre la sortie du four ouvert par le moteur quand tout est cuit ou l'échéance passée.", {}),
    # Déplacement (docs/deplacement.md, N2) : une ligne droite surveillée vers le centre d'une colonne de blocs, à la
    # hauteur lue. Interne : la manageuse ne pilote jamais les touches (principe 5) ; ``navigate`` s'en servira (N3).
    "walk_segment": ("Marcher en ligne droite surveillée jusqu'au centre d'une colonne de blocs, à la même hauteur.", {
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
        # Passage de blocs sur la lave (docs/eau-et-bateaux.md, B3) : accroupi, colonnes prouvées, jusqu'au bord.
        "edge": {"type": "boolean", "optional": True}}),
    # Marche d'un bloc (docs/deplacement.md, montées) : vers la colonne voisine (côté, pas diagonale), un bloc plus haut
    # (avant et saut) ou plus bas (avant seul). ``to`` : bloc des pieds à l'arrivée.
    "step_segment": ("Monter d'un bloc ou descendre de 1 à 3 blocs vers la colonne voisine (côté), pieds au bloc "
                     "indiqué.", {
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 3, "maxItems": 3}}),
    # Barre rapide (docs/monde-barre-rapide.md, lot C) : une impulsion de ``key.hotbar.<slot + 1>`` du profil, vue de
    # jeu seulement. Interne : la manageuse ne pilote jamais les touches.
    "select_hotbar": ("Choisir une case de la barre rapide par sa touche (vue de jeu seulement).", {
        "slot": integer(0, 8)}),
    # Objet tenu (docs/monde-barre-rapide.md, lot D) : suite bornée et prouvée d'actions du backend (inventaire ouvert
    # au besoin, pile déplacée dans la barre, fermeture, choix de la case). Exactement l'un des deux paramètres.
    "hold_item": ("Tenir en main principale un objet, ou le meilleur outil pour un bloc.", {
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$", "optional": True},
        "for_block": {"type": "string", "pattern": f"^{ITEM.pattern}$", "optional": True},
        # Barre pleine (QB2) : case que l'agent local choisit de libérer (sa pile va dans l'inventaire principal).
        "free_slot": {**integer(0, 8), "optional": True}}),
    # Balayage du regard sur place (lot B du déplacement, ``explore.scan_plan``) : une sonde F3 par regard, inscrite
    # sur la carte du terrain ; aucune touche de marche, monde non modifié. Interne : la manageuse ne pilote jamais
    # les touches. ``step`` : degrés entre deux regards d'une rangée ; ``band`` : bande de tangage.
    "scan_area": ("Balayer le tour du regard sur place, une sonde F3 par regard inscrite sur la carte du terrain.", {
        "step": {**integer(15, 90), "optional": True},
        "band": {"type": "string", "enum": ["level", "ground", "all"], "optional": True},
        # Cases précises à regarder, au lieu du tour complet (récolte d'arbre) : chacune une fois, sauf déjà apprise.
        "targets": {"type": "array", "items": {"type": "array"}, "maxItems": MAX_SCAN_CELLS, "optional": True},
        # Avec ``targets`` : une lecture complète par regard, qui alimente aussi la carte des fluides (A4).
        "water": {"type": "boolean", "optional": True}}),
    # Revérification d'une case (docs/monde-construire.md, B7) : regarder le centre de la case et la relire par la
    # lecture réduite de F3. Aucune modification du monde ; résultat dans le champ additif ``inspect``.
    "inspect_block": ("Regarder le centre d'une case et la relire (lecture réduite de F3) : bloc plein et son "
                      "identifiant, case vide ou masquée. Ne modifie pas le monde.", {"target": BLOCK}),
    # Pilier (docs/monde-recolter.md, « Grands arbres ») : monter d'un bloc posé sous soi, redescendre en cassant ce
    # même bloc. Internes ; le backend refuse tout bloc qu'il n'a pas lui-même posé.
    "pillar_up": ("Sauter et poser sous soi le bloc tenu, pour monter d'un bloc.", {
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"}}),
    "pillar_down": ("Casser le bloc du pilier posé par la session sous le joueur, pour descendre d'un bloc.", {}),
    # Nage de surface (docs/eau-et-bateaux.md, A2) : internes, jamais au catalogue. ``to`` : colonne ``[x, z]``.
    "swim_segment": ("Nager droit, tête hors de l'eau, jusqu'au centre d'une colonne d'eau vue.", {
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}}),
    "enter_water": ("Entrer dans la case d'eau vue qui touche un côté de la case du joueur.", {
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}}),
    # ``seconds`` : temps que la session accorde encore (l'appelant le tire de son échéance). Après une sortie manquée,
    # ce qu'il en reste se passe tête hors de l'eau ; ``stay_afloat`` renouvelle ce maintien.
    # ``to`` : colonne ``[x, z]`` de la berge à essayer d'abord ; les autres berges connues la suivent.
    "leave_water": ("Sortir de l'eau par une berge connue, trois essais par berge.", {
        "seconds": {**integer(1, MAX_AFLOAT_SECONDS), "optional": True},
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2, "optional": True}}),
    "stay_afloat": ("Tenir la tête hors de l'eau pendant la durée donnée ; renouvelable.", {
        "seconds": integer(1, MAX_AFLOAT_SECONDS)}),
    # Observation depuis la surface (A4) : le regard tourne pendant que le saut tient la tête hors de l'eau.
    # ``scan_area`` exige toujours un joueur immobile.
    "look_afloat": ("Regarder des cases depuis la surface de l'eau, tête hors de l'eau, sans nager.", {
        "targets": {"type": "array", "items": {"type": "array"}, "maxItems": MAX_AFLOAT_CELLS}}),
    # Plongée (A3) : aller et remontée dans ``water.max_dive_seconds``. ``to`` : case d'eau ``[x, y, z]``.
    "dive_to": ("Plonger jusqu'à une case d'eau vue, puis ressortir la tête, dans la durée admise.", {"to": BLOCK}),
    # Bateau (A5) : ``at`` : case d'eau de surface ``[x, y, z]`` ; ``seconds`` : comme ``leave_water``.
    "place_boat": ("Poser le bateau tenu au centre d'une case d'eau vue.", {"at": BLOCK}),
    "board_boat": ("Monter dans le bateau posé par la session.", {}),
    "leave_boat": ("Descendre du bateau vers une berge connue.", {
        "seconds": {**integer(1, MAX_AFLOAT_SECONDS), "optional": True}}),
    # Navigation et reprise du bateau (A6). ``to`` : colonne d'eau ``[x, z]`` ; contre une berge connue, accostage.
    "sail_segment": ("Naviguer droit, assis dans le bateau de la session, jusqu'à une colonne d'eau vue.", {
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}}),
    "recover_boat": ("Reprendre en inventaire le bateau posé par la session, et lui seul.", {}),
    # Survie (docs/monde-survie.md S7, S8) : manger l'aliment tenu ; frapper une fois l'entité visée autorisée par la
    # permission ``fighting`` de la session. Internes : hors catalogue tant qu'elles ne sont pas qualifiées.
    "eat": ("Manger l'aliment tenu en main principale (maintien borné de « utiliser »).", {
        "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"}}),
    "attack_entity": ("Frapper une fois l'entité visée, autorisée par la session (un seul clic court).", {
        "entity": {"type": "string", "pattern": f"^{ITEM.pattern}$"}}),
    # Combat enchaîné (docs/monde-survie.md, lot C) : coups vérifiés un à un jusqu'à la disparition de l'entité visée,
    # bornés en coups et en durée ; même permission ``fighting``. ``weapon`` faux : garder l'objet tenu.
    "fight_entity": ("Frapper l'entité visée autorisée jusqu'à ce qu'elle disparaisse (coups vérifiés un à un, "
                     "bornés), en la cherchant du regard si elle bouge.", {
        "entity": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
        "max_hits": {**integer(1, 20), "optional": True},
        "max_seconds": {**integer(1, 30), "optional": True},
        "weapon": {"type": "boolean", "optional": True},
        # D8 : rester tête sous l'eau, l'objet tenu étant gardé ; sans lui, le combat dans l'eau remonte d'abord (D2).
        "immersed": {"type": "boolean", "optional": True}}),
}
# Capacités internes de la vue de jeu : offertes par le backend seul (``internal_capabilities``), sans station.
GAME_VIEW_INTERNAL = ("walk_segment", "step_segment", "select_hotbar", "hold_item", "scan_area", "inspect_block", "eat",
                      "attack_entity", "fight_entity", "pillar_up", "pillar_down", "swim_segment", "enter_water",
                      "leave_water", "stay_afloat", "look_afloat", "dive_to", "place_boat", "board_boat",
                      "leave_boat", "sail_segment", "recover_boat")
# Bateau (A5, A6) : mêmes règles d'issue que la nage, champ ``boat``. Un joueur assis dérive avec son bateau ; il peut
# reprendre celui-ci depuis l'eau. ``BOAT_MOVING`` : immobilité non exigée. ``SAIL_SEGMENT_MAX`` : blocs, à qualifier.
BOAT_ACTIONS = frozenset({"place_boat", "board_boat", "leave_boat", "sail_segment", "recover_boat"})
BOAT_SUCCESS = frozenset({"placed", "boarded", "landed", "arrived", "recovered"})
BOAT_MOVING = frozenset({"leave_boat", "sail_segment", "recover_boat"})
SAIL_SEGMENT_MAX = 16.0
# Nage (A2) : un nageur monte, descend et dérive ; son immobilité n'est jamais exigée. ``enter_water`` part de la terre
# ferme. Issues réussies ; toute autre issue connue est rendue ``failed`` avec le champ ``swim``. ``SWIM_SPAN`` : blocs
# horizontaux au plus entre deux lectures d'une demande (à qualifier).
SWIM_ACTIONS = frozenset({"swim_segment", "enter_water", "leave_water", "stay_afloat", "look_afloat", "dive_to"})
SWIM_SUCCESS = frozenset({"arrived", "entered", "landed", "afloat", "looked", "dived"})
SWIM_SPAN = 24.0
# Recul (lot C) : un coup reçu déplace le joueur. Combat : la stabilité de position n'est jamais exigée (vue de jeu,
# même dimension, déplacement d'au plus ``RECOIL_MAX`` blocs, à qualifier). Autres actions restées en attente à cause
# d'un dégât (S6) : ``reconcile`` applique la même tolérance, puis la preuve propre du backend.
RECOIL_MAX = 3.0
RECOIL_ACTIONS = frozenset({"attack_entity", "fight_entity"})
RECOIL_RECONCILE = RECOIL_ACTIONS | frozenset({"break_block", "place_block", "select_hotbar", "hold_item", "eat",
                                               "scan_area", "inspect_block", "craft", "smelt", "collect"})
FIGHT_DEFAULTS = (8, 15)  # max_hits, max_seconds (combat.MAX_HITS, combat.MAX_SECONDS)
# Combat dans l'eau (docs/eau-et-bateaux.md, D2) : ``kind`` d'un ``fight_entity`` dont le backend dit, sur la lecture de
# départ (``fights_in_water``), que le joueur est dans une eau vue. Mêmes tolérances de mouvement que la nage.
WATER_FIGHT = {False: "water", True: "water_keep_weapon",  # clé : garder l'objet tenu
               "immersed": "immersed"}  # D8 : combat tête sous l'eau, demandé par ``immersed``
WALK_SEGMENT_MAX = 12.0  # blocs : borne de longueur d'un tronçon (la borne de durée du backend s'y ajoute)
WALK_SEGMENT_MIN = 0.4
WALK_ZONE_MARGIN = 0.5
INTERNAL_READS = {"smelt_status": "Lire sans entrée l'état de la cuisson mémorisée du four ouvert par le moteur."}
INTERNAL_EVIDENCE = {
    "craft": ("Établi ouvert par le moteur (menu d'établi reconnu), curseur vide, grille et résultat vides, stock et "
              "place vérifiés, case résultat lue avant la prise.",
              "Lot prouvé par une lecture complète distincte : consommation et produits exacts, grille vide."),
    "smelt": ("Four ouvert par le moteur, curseur vide, entrée, combustible et place vérifiés.",
              "Chargement exact prouvé, démarrage prouvé (flamme, flèche ou conservation), tâche mémorisée."),
    "walk_segment": ("Vue de jeu, position et angles lus, départ et arrivée dans la zone avec marge, longueur bornée. "
                     "De nuit, l'arrivée doit rapprocher du lit.",
                     "Lecture distincte : même hauteur, avance le long de la ligne sans la dépasser, écart latéral "
                     "borné, dans la zone ; arrivée ou arrêt prouvé par le backend (motif rendu)."),
    "step_segment": ("Vue de jeu, position et angles lus, pieds à une hauteur entière, arrivée dans la colonne "
                     "voisine (côté), un bloc plus haut ou 1 à 3 blocs plus bas (chute bornée), dans la zone "
                     "avec marge. De nuit, rapprocher du "
                     "lit.",
                     "Lecture distincte : pieds à la hauteur d'arrivée dans la colonne visée, ou à la hauteur de "
                     "départ sans avoir quitté la colonne de départ (arrêt connu)."),
    "pillar_up": ("Vue de jeu, pieds à une hauteur entière au centre d'une colonne, bloc tenu permis par placing, rien "
                  "de connu au-dessus, arrivée dans la zone avec marge.",
                  "Lecture distincte : pieds un bloc plus haut dans la même colonne, bloc posé lu sous eux."),
    "pillar_down": ("Vue de jeu, bloc sous les pieds posé et prouvé par le pilier de cette session, bloc plein en "
                    "dessous.",
                    "Lecture distincte : pieds un bloc plus bas dans la même colonne."),
    "swim_segment": ("Vue de jeu, joueur dans une eau vue, arrivée dans la zone à au plus WALK_SEGMENT_MAX blocs, "
                     "ligne droite de cases d'eau de surface vues, sans bloc ni lave connus.",
                     "Lecture distincte après l'arrêt des touches de déplacement : tête hors de l'eau, près du "
                     "centre visé (champ « swim ») ; ni hauteur entière ni immobilité exigées. "
                     "Autre issue connue : failed."),
    "enter_water": ("Vue de jeu, pieds posés à une hauteur entière, case d'eau de surface vue contre un côté, à au "
                    "plus un bloc sous les pieds ; santé et air lus au-dessus des seuils ; case du joueur utilisable "
                    "comme berge de retour.",
                    "Lecture distincte : joueur dans la case d'eau visée, tête hors de l'eau."),
    "leave_water": ("Vue de jeu, joueur dans une eau vue ; berge sans aucun doute ou case d'entrée encore ouverte.",
                    "Lecture distincte, touches relâchées : joueur posé à la hauteur de la berge. Sinon failed, motif "
                    "exit_failed après les essais et les autres berges, tête tenue hors de l'eau pendant le temps "
                    "accordé (seconds)."),
    "stay_afloat": ("Vue de jeu, joueur dans une eau vue.",
                    "Lecture distincte à la fin du temps donné : tête hors de l'eau. Lecture perdue, zone, dégât ou "
                    "tête restée sous l'eau : fin anticipée, rendue failed avec son motif."),
    "look_afloat": ("Vue de jeu, joueur dans une eau vue, cases à portée de F3 ; regard calibré.",
                    "Lecture distincte après le relâchement du saut : tête hors de l'eau, au moins un regard lu. "
                    "Santé, air, zone, lecture perdue ou tête restée sous l'eau : fin anticipée, rendue failed avec "
                    "son motif."),
    "dive_to": ("Vue de jeu, joueur dans une eau vue, case d'eau vue dans la zone, colonne de remontée entièrement vue "
                "et découverte, aller et remontée estimés dans water.max_dive_seconds.",
                "Lecture dans la case visée, puis lecture distincte tête hors de l'eau, dans la durée. Durée, air à 10 "
                "ou moins ou inconnu, dégât, avance insuffisante : remontée, rendue failed avec son motif."),
    "place_boat": ("Vue de jeu, joueur immobile, bateau tenu lu ; case et ses huit voisines : eau de surface vue ; à "
                   "portée, relue par F3 ; aucune entité visée.",
                   "Une impulsion de key.use, puis lecture distincte : bateau visé et quantité tenue réduite de un "
                   "(champ « boat »). Aucun des deux : failed. Un seul : incertain, rien de retenu, aucun renvoi."),
    "board_boat": ("Vue de jeu, joueur immobile à terre, bateau posé et prouvé par la session, visé et à portée.",
                   "Une impulsion de key.use, puis deux lectures concordantes espacées : déplacé depuis la lecture de "
                   "référence, près du point visé, à la hauteur assise. Resté à sa place : failed."),
    "leave_boat": ("Vue de jeu, joueur assis dans le bateau de la session, berge connue au ras de l'eau où la descente "
                   "mène, S'accroupir maintenu et non basculé.",
                   "Lectures distinctes après le relâchement de key.sneak : posé à la hauteur de la berge, au besoin "
                   "après leave_water. Encore assis ou debout sur le bateau : failed."),
    "sail_segment": ("Vue de jeu, joueur assis dans le bateau de la session, arrivée dans la zone à au plus "
                     "SAIL_SEGMENT_MAX blocs, ligne droite d'eau de surface vue avec une marge de chaque côté.",
                     "Lectures distinctes, touches relâchées : joueur assis, près du centre visé ou contre la berge "
                     "d'accostage. Avance perdue, cap perdu, hauteur changée : failed."),
    "recover_boat": ("Vue de jeu, bateau posé et prouvé par la session, visé à sa place et à portée avant chaque "
                     "coup ; barre rapide lue.",
                     "Clics bornés de key.attack, puis lecture distincte : un bateau de plus dans la barre rapide. "
                     "Sinon failed, bateau laissé."),
    "select_hotbar": ("Vue de jeu prouvée (aucun menu : la touche numérique y transférerait la pile survolée), lecture "
                      "récente, case choisie lue, raccourci key.hotbar.N résolu dans le profil.",
                      "Lecture distincte postérieure : repère de sélection sur la case demandée (case déjà choisie : "
                      "aucune entrée, effet déjà présent)."),
    "hold_item": ("Vue de jeu prouvée, lecture récente, case choisie lue, exactement un de item et for_block ; objet "
                  "ou outil trouvé dans la barre, ou dans l'inventaire (key.inventory du profil résolu, curseur "
                  "prouvé vide, place libre dans la barre, ou, barre pleine, free_slot = la case que l'agent local "
                  "choisit de libérer : sa pile va dans une case vide de l'inventaire principal) ; main vide seulement "
                  "si le "
                  "bloc donne son objet à main nue d'après les tags et n'est pas incassable ; jamais de touche "
                  "numérique sous un menu.",
                  "Lecture distincte postérieure : case choisie = case prévue et, si l'objet y est identifiable, objet "
                  "tenu concordant (sinon la lecture du menu juste avant sa fermeture) ; menu refermé."),
    "inspect_block": ("Vue de jeu prouvée (aucun menu), lecture récente, position et angles lus, reducedDebugInfo "
                      "absent, case dans la zone de la session, à au plus 20 blocs de l'œil (portée de F3), "
                      "différente des cases des pieds et de la tête du joueur.",
                      "Lecture réduite distincte après une seule rotation prouvée vers le centre de la case : le "
                      "champ « inspect » rend solid (bloc visé = la case, identifiant lu), empty (bloc visé plus loin "
                      "sur le rayon) ou occluded (bloc visé avant la case). Lecture inutilisable ou rotation non "
                      "prouvée : refus après rotation, rien en attente (le monde n'a pas changé)."),
    "collect": ("Four ouvert par le moteur, cuisson mémorisée, tout cuit ou échéance passée, place vérifiée.",
                "Sortie prise par un Maj + clic, conservation prouvée par lecture complète."),
    "scan_area": ("Vue de jeu, position et angles lus, regard calibré ; nombre de regards borné (MAX_SCAN_LOOKS).",
                  "Lecture distincte : vue de jeu, joueur immobile (position inchangée) ; balayage journalisé par le "
                  "backend (regards, cases, blocs et fluides vus) ; un regard non prouvé arrête le balayage."),
    "eat": ("Vue de jeu prouvée, faim lue sous 20, aliment de la liste prudente tenu en main principale (sinon "
            "hold_item d'abord), key.use du profil résolu.",
            "Lecture distincte après le maintien : faim lue en hausse et quantité tenue réduite de un (confirmé) ; "
            "les deux inchangées prouvées : échec (failed, action_failed, rien en attente) ; sinon incertain. Détail "
            "dans le champ « eat »."),
    "attack_entity": ("Permission fighting de la session, vue de jeu prouvée, F3 complet (pas de reducedDebugInfo), "
                      "entité visée lue sur F3 égale à entity, autorisée (jamais joueur, villageois, golem, animal "
                      "apprivoisable).",
                      "Un seul clic court de key.attack, puis lecture distincte : gone (plus visée), still_targeted ou "
                      "uncertain, dans le champ « attack » ; ni dégâts ni mort prouvables, rien en attente, aucune "
                      "relance automatique."),
    "fight_entity": ("Comme attack_entity ; avant chaque coup, lecture récente en vue de jeu montrant l'entité visée "
                     "égale à entity (sinon aucun clic) ; meilleure arme de la barre rapide tenue d'abord par "
                     "hold_item (sauf weapon faux).",
                     "Champ « fight » : status gone (plus visée ni retrouvée par la recherche bornée du regard), "
                     "lost_target (recherche non concluante : rendre la main), max_hits, max_seconds, low_health, "
                     "view_lost ou uncertain ; coups, coups non tirés faute de cible, arme, santé avant et après. "
                     "Recul toléré (au plus RECOIL_MAX blocs) ; rien en attente, aucune relance automatique. Joueur "
                     "dans une eau vue : créatures hostiles seulement, respiration d'abord, fuite vers la surface ou "
                     "une berge connue si l'air ou la santé baisse (in_water, head_out, escape). Avec immersed : le "
                     "joueur reste tête sous l'eau dans sa limite d'air, un repli étant garanti à chaque lecture, puis "
                     "se replie toujours."),
}
# Feu et lave (docs/eau-et-bateaux.md, B2) : interne, prioritaire sur toute autre action (``fire_first``). Seule issue
# réussie : ``extinguished`` ; toute autre issue connue est rendue ``failed`` avec le champ ``fire``. ``FIRE_SPAN`` :
# blocs horizontaux au plus entre deux lectures d'une demande (à qualifier).
FIRE_ACTIONS = frozenset({"escape_fire"})
FIRE_SUCCESS = frozenset({"extinguished"})
FIRE_SPAN = 48.0
# Respirer passe avant l'extinction : hors d'un contact lu avec la lave ou le feu, ``fire_first`` ne les refuse jamais
# (``look_afloat`` : A4 ; sortir d'une aspiration, de sous la glace ou par des bulles : B1). ``FIRE_KEEPS`` : effets
# d'inventaire, qu'une fuite ne permet jamais de clore.
FIRE_BREATHES = frozenset({"leave_water", "stay_afloat", "look_afloat", "leave_pull", "leave_ice", "ride_bubbles"})
FIRE_KEEPS = frozenset({"transfer_exact", "craft", "smelt", "collect"})
INTERNAL_RULES["escape_fire"] = (
    "Joueur en feu ou dans la lave : sortir vers le sol sûr connu le plus proche, puis s'éteindre dans l'eau "
    "connue.", {})
GAME_VIEW_INTERNAL += ("escape_fire",)
INTERNAL_EVIDENCE["escape_fire"] = (
    "Vue de jeu, position lue dans la zone, contact avec de la lave ou du feu lu à cette position ou retenu "
    "depuis peu ; sol sûr connu, puis eau connue, atteignables par des cases vues.",
    "Lecture distincte, touches relâchées : joueur dans une eau vue, tête hors de l'eau. Sans sol sûr ou sans eau "
    "connue : refus sans entrée, ou failed avec son motif. Les flammes à l'écran ne sont pas lues.")
# Coffre d'un bateau (docs/eau-et-bateaux.md, C4) : internes. L'ouverture suit le circuit du bateau (champ ``boat``) ;
# le transfert, la preuve exacte de ``transfer_exact`` : effet d'inventaire, jamais clos par une fuite.
BOAT_CHEST_ACTIONS = frozenset({"open_boat_chest", "transfer_boat_chest"})
INTERNAL_RULES["open_boat_chest"] = ("Ouvrir le coffre du bateau posé par la session, et lire son contenu.", {})
INTERNAL_RULES["transfer_boat_chest"] = (
    "Transférer une pile entière entre le joueur et le coffre du bateau ouvert.", RULES["transfer_exact"][1])
INTERNAL_EVIDENCE["open_boat_chest"] = (
    "Vue de jeu, joueur immobile à terre, mains vides, de jour ; bateau à coffre posé et prouvé par la session, visé "
    "et à portée ; S'accroupir maintenu et non basculé.",
    "Une impulsion de key.use accroupi, puis lecture distincte : menu de 27 cases, joueur resté à sa place. Resté en "
    "vue de jeu ou monté à bord : failed.")
INTERNAL_EVIDENCE["transfer_boat_chest"] = (
    "Coffre du bateau ouvert par la session, curseur vide, de jour, pile entière de cette quantité, place vérifiée.",
    "Même menu, curseur vide, variations opposées exactes des deux inventaires.")
GAME_VIEW_INTERNAL += ("open_boat_chest", "transfer_boat_chest")  # offertes par le backend seul
BOAT_ACTIONS |= {"open_boat_chest"}
BOAT_SUCCESS |= {"opened"}
FIRE_KEEPS |= {"transfer_boat_chest"}
# Passagers d'un bateau (docs/eau-et-bateaux.md, C5) : internes, même circuit que le bateau, champ ``boat``.
RIDER_ACTIONS = frozenset({"load_rider", "check_rider", "unload_rider"})
INTERNAL_RULES["load_rider"] = ("Attendre, en le regardant, qu'un animal monte dans le bateau posé par la session.", {
    "entity": {"type": "string", "pattern": f"^{ITEM.pattern}$"}, "seconds": {**integer(5, 60), "optional": True}})
INTERNAL_RULES["check_rider"] = ("Relire depuis la terre si le passager est encore dans le bateau de la session.", {})
INTERNAL_RULES["unload_rider"] = ("Faire descendre le passager du bateau avec la laisse tenue.", {})
INTERNAL_EVIDENCE["load_rider"] = (
    "Vue de jeu, joueur immobile à terre, bateau sans coffre posé et prouvé par la session, à portée, lu libre.",
    "Aucune touche. Animal lu à la place du passager, coque lue devant lui, par deux lectures espacées. Autre créature "
    "ou délai écoulé : failed.")
INTERNAL_EVIDENCE["check_rider"] = (
    "Vue de jeu, joueur immobile à terre, animal déjà monté par load_rider, bateau à portée.",
    "Aucune touche. Même preuve que load_rider. Place lue libre : failed, motif rider_lost, dernière place connue.")
INTERNAL_EVIDENCE["unload_rider"] = (
    "Comme check_rider, laisse tenue ; animal lu juste avant l'appui.",
    "Une impulsion de key.use, puis laisse consommée et place du passager relue libre. Sinon failed, présence à "
    "relire.")
GAME_VIEW_INTERNAL += tuple(sorted(RIDER_ACTIONS))
BOAT_ACTIONS |= RIDER_ACTIONS
BOAT_SUCCESS |= {"loaded", "rider_aboard", "unloaded"}
# Pêche (docs/eau-et-bateaux.md, C3) : interne, simulation seulement. ``seconds`` : attente maximale d'une touche.
INTERNAL_RULES["fish_once"] = (
    "Lancer la canne tenue vers l'eau visée, attendre la touche lue à l'écran, ramener.", {
        "seconds": {**integer(10, 60), "optional": True}})
GAME_VIEW_INTERNAL += ("fish_once",)
INTERNAL_EVIDENCE["fish_once"] = (
    "Vue de jeu, canne tenue et peu usée, santé lue au-dessus du seuil, eau visée (ligne de fluide de F3), aucun "
    "bouchon déjà visible.",
    "Une impulsion de key.use, touche lue sur le bouchon, une seconde impulsion, bouchon disparu. Le gain se relit "
    "en inventaire ; motif et ligne restée à l'eau dans le compte rendu du backend.")
RECOIL_RECONCILE |= {"fish_once"}  # coup reçu pendant l'attente : réconciliation avec recul toléré
FISH_SUCCESS = frozenset({"struck", "no_bite"})  # mêmes issues que ``fishing.FISH_SUCCESS`` (sans cycle d'import)
# Effets et potions (docs/eau-et-bateaux.md, D1) : internes, simulation seulement. ``seconds`` : durée d'effet dont la
# sous-mission a besoin ; déjà couverte, la potion n'est pas bue. ``POTION_SUCCESS`` : comme ``potions.POTION_SUCCESS``.
POTION_ACTIONS = frozenset({"drink_potion", "read_effects"})
POTION_SUCCESS = frozenset({"drunk", "read"})
INTERNAL_RULES["drink_potion"] = (
    "Boire la potion tenue si la sous-mission a besoin de son effet pendant la durée donnée.", {
        "effect": {"type": "string", "enum": ["water_breathing", "night_vision", "fire_resistance"]},
        "seconds": integer(1, 470)})
INTERNAL_RULES["read_effects"] = (
    "Lire dans l'inventaire les effets utiles, leur durée et les enchantements du casque et des bottes.", {})
INTERNAL_EVIDENCE["drink_potion"] = (
    "Vue de jeu, aucun bloc interactif ni entité visés ; dans l'inventaire : effets lisibles, effet absent ou trop "
    "court, infobulle de l'objet tenu lue et égale à la potion de cet effet.",
    "Un maintien borné de key.use, puis inventaire relu : effet présent ou prolongé et objet tenu changé (champ "
    "« potion »). Aucun des deux : failed. Un seul : incertain, puis failed à la relecture ; jamais de renvoi.")
INTERNAL_EVIDENCE["read_effects"] = (
    "Vue de jeu, inventaire du profil ouvert puis refermé.",
    "Champ « potion » : durées lues dans l'inventaire ; un effet non lu est absent, un enchantement non lu aussi.")
GAME_VIEW_INTERNAL += ("drink_potion", "read_effects")
RECOIL_RECONCILE |= POTION_ACTIONS
SURVIVAL_REPORTS = (("eat", "eat"), ("attack_entity", "attack"), ("fight_entity", "fight"))
STATION_MENU = {"chest": "chest", "crafting_table": "crafting", "furnace": "furnace"}
INTERNAL_MENU = {"craft": "crafting", "smelt": "furnace", "collect": "furnace", "smelt_status": "furnace"}

# Eaux difficiles (docs/eau-et-bateaux.md, B1) : internes, jamais au catalogue. Même circuit que la nage (vérification,
# champ ``swim``, réconciliation) : leurs noms et leurs issues réussies s'ajoutent donc à ceux de la nage.
RAPIDS_COLUMN = {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2}
RAPIDS_RULES = {
    "cross_current": ("Traverser un courant, en biais au besoin, vers une rive dont la sortie est connue.",
                      {"to": RAPIDS_COLUMN}),
    "follow_fall": ("Remonter ou descendre une chute d'eau vue, de hauteur bornée, jusqu'à la case de surface donnée.",
                    {"to": BLOCK}),
    "leave_pull": ("Quitter une colonne de bulles connue pour aspirer, puis ressortir la tête.", {}),
    "ride_bubbles": ("Remonter par la colonne de bulles où est le joueur, si sa poussée est prouvée.", {}),
    "swim_under_ice": ("Passer sous la glace d'un trou à un autre trou connu.", {"to": RAPIDS_COLUMN}),
    "leave_ice": ("Sortir de sous la glace par un trou connu, sinon en la cassant si la session le permet.", {}),
}
RAPIDS_SUCCESS = frozenset({"crossed", "climbed", "descended", "clear", "lifted", "emerged"})
RAPIDS_BEFORE = "Vue de jeu, joueur dans une eau vue, passage entièrement vu, sortie connue ; sinon refus sans entrée."
RAPIDS_AFTER = ("Lecture distincte, tête hors de l'eau à l'arrivée (champ « swim »). Autre issue connue : failed "
                "avec son motif, après une remontée bornée.")
RAPIDS_ACTIONS = frozenset(RAPIDS_RULES)
INTERNAL_RULES.update(RAPIDS_RULES)
INTERNAL_EVIDENCE.update(dict.fromkeys(RAPIDS_RULES, (RAPIDS_BEFORE, RAPIDS_AFTER)))
GAME_VIEW_INTERNAL += tuple(RAPIDS_RULES)
SWIM_ACTIONS |= RAPIDS_ACTIONS
SWIM_SUCCESS |= RAPIDS_SUCCESS
# Grottes noyées (docs/eau-et-bateaux.md, D3) : interne, même circuit et mêmes préconditions visibles que B1.
CAVE_ACTIONS = frozenset({"swim_to_pocket"})
INTERNAL_RULES["swim_to_pocket"] = (
    "Nager sous un plafond jusqu'à une poche d'air vue, en gardant l'air du retour.", {"to": BLOCK})
INTERNAL_EVIDENCE["swim_to_pocket"] = (
    "Vue de jeu, joueur à une surface d'eau vue ; poche vue, chemin d'eau entièrement vu ; aller, examen de la poche "
    "et retour dans water.max_dive_seconds ; air lu plein avant de partir.",
    "Lecture distincte dans la poche : tête hors de l'eau, air relu plein (champ « swim »). Tout autre arrêt : retour "
    "au dernier air prouvé, rendu failed avec son motif.")
GAME_VIEW_INTERNAL += tuple(CAVE_ACTIONS)
SWIM_ACTIONS |= CAVE_ACTIONS
SWIM_SUCCESS |= {"pocket"}
# Trajet sous respiration aquatique (docs/eau-et-bateaux.md, D7) : interne, même circuit. ``to`` : case des pieds.
BREATH_ACTIONS = frozenset({"swim_breathing"})
INTERNAL_RULES["swim_breathing"] = (
    "Aller sous l'eau à une case vue, y rester la durée donnée et revenir, sous respiration aquatique prouvée.", {
        "to": BLOCK, "seconds": {**integer(1, 100), "optional": True}})
INTERNAL_EVIDENCE["swim_breathing"] = (
    "Vue de jeu, joueur à une surface d'eau vue ; respiration aquatique vue, durée lue dans l'inventaire ; chemin "
    "d'eau entièrement vu ; aller, séjour, retour et marge dans la durée restante moins 10 s ; air lu plein avant de "
    "partir. Effet perdu d'un coup au loin : l'air ordinaire peut ne pas suffire au retour (airless_over_ordinary).",
    "Case atteinte et séjour tenu, puis lecture distincte tête hors de l'eau au départ (champ « swim »). Tout autre "
    "arrêt : retour immédiat, rendu failed avec son motif.")
GAME_VIEW_INTERNAL += tuple(BREATH_ACTIONS)
SWIM_ACTIONS |= BREATH_ACTIONS
SWIM_SUCCESS |= {"visited"}
# Monument sous-marin (docs/eau-et-bateaux.md, D5) : interne, un trajet de D7 dont les étapes sont un tour des gardiens
# et des cassages. ``targets`` et ``blocks`` : cases et identifiants attendus, dans le même ordre.
MONUMENT_ACTIONS = frozenset({"raid_monument"})
INTERNAL_RULES["raid_monument"] = (
    "Aller sous l'eau à une place posée, combattre un gardien montré ou casser les blocs demandés, et revenir, sous "
    "respiration aquatique prouvée.", {
        "to": BLOCK, "targets": {"type": "array", "items": {"type": "array"}, "maxItems": 8},
        "blocks": {"type": "array", "items": {"type": "string"}, "maxItems": 8}, "guardians": {"type": "boolean"}})
INTERNAL_EVIDENCE["raid_monument"] = (
    "Celles de swim_breathing, plus : sol plein lu sous la place, chaque bloc permis par breaking, permission fighting "
    "si guardians ; durée maximale de chaque étape tenue dans l'effet avec le retour et la marge.",
    "Comme swim_breathing ; le champ « work » de « swim » dit chaque combat et chaque cassage, prouvé ou non. Un "
    "combat mené ramène toujours le joueur : failed, motif retreated. Le gain se relit en inventaire, à terre.")
GAME_VIEW_INTERNAL += tuple(MONUMENT_ACTIONS)
SWIM_ACTIONS |= MONUMENT_ACTIONS


def plan_monument(config, reading, args, breaking, block_tags):
    """Préconditions de ``raid_monument`` visibles du moteur : vue de jeu, place dans la zone, un identifiant par bloc,
    chaque bloc permis par la clé ``breaking`` de la session. Effet, chemin et durée relèvent du backend."""
    from .block_break import permits

    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("Un trajet au monument exige la vue de jeu avec position et angles lus.")
    end, targets = block_center(args["to"]), tuple(tuple(cell) for cell in args["targets"])
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("La place à atteindre sort de la zone autorisée (avec marge).")
    if len(targets) != len(args["blocks"]) or len(set(targets)) != len(targets):
        raise Uncertain("Monument : un identifiant par bloc, chaque bloc une seule fois.")
    blocks = tuple(zip(targets, args["blocks"], strict=True))
    for at, name in blocks:
        allowed, code = permits(breaking, at, name, block_tags)
        if not allowed:
            raise Uncertain(f"{code} : cassage refusé par les permissions de la session.")
    return Action("raid_monument", target=end, prefer=blocks, kind="guarded" if args["guardians"] else None,
                  seconds=0.0)


# Coffre immergé (docs/eau-et-bateaux.md, D4) : interne, étape d'un trajet de D7, mêmes règles que tout coffre. Effet
# d'inventaire : jamais clos par une fuite.
WRECK_ACTIONS = frozenset({"loot_submerged"})
INTERNAL_RULES["loot_submerged"] = (
    "Aller sous l'eau devant un coffre autorisé, prendre des piles entières d'un objet, fermer et revenir.", {
        "to": BLOCK, "chest": BLOCK, "item": {"type": "string", "pattern": f"^{ITEM.pattern}$"},
        "quantity": integer(1, 2304)})
INTERNAL_EVIDENCE["loot_submerged"] = (
    "Celles de swim_breathing, la durée maximale du coffre comprise ; de plus, coffre déclaré dans la configuration, "
    "de jour, mains vides, à portée de la case des pieds.",
    "Coffre relu visé, menu du même coffre, variations opposées exactes des deux inventaires pour chaque pile, vue de "
    "jeu relue, puis lecture distincte tête hors de l'eau (champ « swim », sa clé « chest »). Tout échec : fermeture, "
    "retour, rendu failed avec son motif. Clic sans preuve : jamais renvoyé, signalé.")
GAME_VIEW_INTERNAL += tuple(WRECK_ACTIONS)
SWIM_ACTIONS |= WRECK_ACTIONS
FIRE_KEEPS |= WRECK_ACTIONS


def plan_rapids(config, reading, name, to=None):
    """Préconditions visibles du moteur : celles d'une nage vers la colonne, et la case visée dans la zone. L'eau
    vue, la sortie, l'air et la permission de casser la glace relèvent du backend."""
    if to is None or len(to) == 2:
        return plan_swim(config, reading, name, to)
    planned, end = plan_swim(config, reading, name, (to[0], to[2])), block_center(to)
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("La case à atteindre sort de la zone autorisée (avec marge).")
    return replace(planned, target=end)


# Seau (docs/eau-et-bateaux.md, C1) : internes, jamais au catalogue. ``explicit`` : la manageuse a demandé elle-même de
# verser de la lave. Issue connue mais non réussie : ``failed``, champ ``bucket``.
BUCKET_FLUID = {"type": "string", "enum": ["water", "lava"]}
BUCKET_RULES = {
    "fill_bucket": ("Remplir le seau vide tenu à la source vue à une case.", {
        "at": BLOCK, "fluid": BUCKET_FLUID, "underfoot": {"type": "boolean", "optional": True}}),
    "empty_bucket": ("Vider le seau tenu dans une case libre, contre un bloc plein.", {
        "at": BLOCK, "fluid": BUCKET_FLUID, "explicit": {"type": "boolean", "optional": True},
        "underfoot": {"type": "boolean", "optional": True}}),
}  # ``underfoot`` : de l'eau seulement, dans la case du joueur en feu (C2)
BUCKET_SUCCESS = frozenset({"filled", "emptied"})
BUCKET_ACTIONS = frozenset(BUCKET_RULES)
INTERNAL_RULES.update(BUCKET_RULES)
INTERNAL_EVIDENCE.update(dict.fromkeys(BUCKET_RULES, (
    "Vue de jeu, joueur immobile, seau tenu et quantité lus, case dans la zone et à portée ; source relue juste avant, "
    "ou case prouvée libre. Lave versée : demande explicite, loin du joueur, de son retrait et de tout ce qui brûle.",
    "Une impulsion de key.use, puis une lecture distincte : objet tenu changé et source disparue ou apparue (champ "
    "« bucket »). Eau qui se renouvelle : le seau relu plein suffit. Ni l'un ni l'autre : failed. Un seul : incertain, "
    "puis failed à la relecture ; jamais de renvoi.")))
GAME_VIEW_INTERNAL += tuple(BUCKET_RULES)


def plan_bucket(config, reading, name, args):
    """Préconditions du seau visibles du moteur ; ``item`` : fluide, ``kind`` ``explicit`` : lave demandée. Le reste
    relève du backend."""
    from .bucket import EVAPORATES, MESSAGES

    if reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None:
        raise Uncertain("Le seau exige la vue de jeu avec position et angles lus.")
    at, explicit = tuple(args["at"]), args.get("explicit") is True
    if not config.zone.contains(block_center(at)):
        raise Uncertain("La case du seau est hors de la zone autorisée.")
    if name == "empty_bucket" and args["fluid"] == "water" and reading.dimension in EVAPORATES:
        raise Uncertain("evaporates : " + MESSAGES["evaporates"])
    if name == "empty_bucket" and args["fluid"] == "lava" and not explicit:
        raise Uncertain("lava_not_requested : " + MESSAGES["lava_not_requested"])
    underfoot = args.get("underfoot") is True
    if underfoot and args["fluid"] != "water":
        raise Uncertain("underfoot : seule l'eau se verse ou se reprend dans la case du joueur.")
    return Action(name, target=at, item=args["fluid"], seconds=0.0,
                  kind="explicit" if explicit else "underfoot" if underfoot else None)


def with_bucket(result, backend):
    """Ajoute le champ additif ``bucket`` ; une issue connue qui n'est pas celle demandée devient ``failed``, comme
    ``with_swim``."""
    report = getattr(backend, "bucket_report", None)
    found = report() if callable(report) else None
    if found is None:
        return result
    result = {**result, "bucket": found}
    if result.get("status") == "confirmed" and found.get("status") not in BUCKET_SUCCESS:
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('status')} : {found.get('reason')} (seau tenu : {found.get('held')})."}
    return result


def station_kind(config, block):
    """``chest``, ``crafting_table`` ou ``furnace`` si ``block`` est déclaré dans la configuration, sinon ``None``."""
    block = None if block is None else tuple(block)
    if block is None:
        return None
    if block in config.chests:
        return "chest"
    if block in config.crafting_tables:
        return "crafting_table"
    if block in config.furnaces:
        return "furnace"
    return None


class Stopped(Uncertain):
    """The backend stop latch is set."""


class NotAtOrigin(Uncertain):
    """Le démarrage exige l'origine configurée : le joueur est en vue de jeu hors de l'origine. ``goal_reason`` est
    le motif additif lu par l'exécuteur de buts (``not_at_origin``) ; sans ``code``, le protocole est inchangé."""

    goal_reason = "not_at_origin"


def refused_before_input(error):
    """Vrai si ``error`` (levée par ``backend.execute``) prouve qu'**aucune entrée n'a été émise** : un refus de plan ou
    de garde (``InputRefused``) ou un plan interrompu avant sa première entrée (``InputAborted`` dont ``emitted`` est
    faux). L'action est alors refusée, sans incertitude ni état en attente. Une entrée émise, même partiellement
    (``emitted`` vrai), reste incertaine : l'effet possible est réconcilié par une observation distincte.

    Import tardif : ``screen_input`` importe ce module."""
    from .screen_input import InputRefused

    return isinstance(error, InputRefused) and getattr(error, "emitted", False) is False


@dataclass(frozen=True)
class UnidentifiedStack:
    """Pile **non identifiée** (lot ID3, I6 option B) : case occupée dont la quantité et la vignette sont lues, mais
    dont l'objet est inconnu. Jamais un objet : une entrée de vue d'inventaire interne, absente du protocole.

    ``reason`` : ``ambiguous``, ``conflict``, ``insufficient``, ``unmatched`` ou ``unknown`` (voir
    ``screen_observation.UNIDENTIFIED_REASONS``). ``candidates`` : objets dont le gabarit correspond à la case, ensemble
    complet (``()`` : le lecteur par gabarits n'en a trouvé aucun), ou ``None`` : aucun avis des gabarits."""

    count: int
    reason: str
    candidates: tuple | None = None


@dataclass(frozen=True)
class Unidentified:
    """Marqueur interne additif d'``Observation`` (lot ID3) : vue complète des inventaires qui contiennent des piles non
    identifiées. ``chest`` / ``player`` : une entrée par case (``None`` vide, ``(objet, quantité)`` ou
    ``UnidentifiedStack``), renseignée seulement quand le champ public du groupe est ``None`` à cause de ces piles ;
    sinon le moteur lit le champ public. ``chest_confirmed`` / ``player_confirmed`` : positions des piles identifiées
    dont un gabarit concorde. Absent (``None``) quand aucune pile n'est non identifiée, et jamais sérialisé
    (``Observation.public``)."""

    chest: tuple | None = None
    player: tuple | None = None
    chest_confirmed: frozenset = frozenset()
    player_confirmed: frozenset = frozenset()


class ItemUnidentified(Uncertain):
    """Refus avant toute entrée : une pile non identifiée pourrait être l'objet demandé (``item_unidentified``)."""

    code = "item_unidentified"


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
    unidentified: Unidentified | None = None  # interne : jamais dans ``public()`` (protocole v1 inchangé)
    # interne (E8.5 lot 1) : type du menu lu (``chest``, ``crafting``, ``furnace``, ``inventory``, ``bed``…), ``None``
    # en vue de jeu ; jamais dans ``public()``.
    menu_kind: str | None = None

    def public(self):
        state = asdict(replace(self, unidentified=None))
        del state["captured_at"], state["unidentified"], state["menu_kind"]
        if self.reading.screen == "jeu":
            # En vue de jeu, il n'y a pas de curseur d'inventaire : inconnu / non applicable (ajout v1, 2026-12-15).
            # La valeur interne reste fausse (le sens sûr) : aucune garde ne change, ``close`` et ``open`` exigent
            # toujours un curseur prouvé vide dans un menu.
            state["cursor_empty"] = None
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


def inventory_view(state, group):
    """Vue de l'inventaire ``group`` (``"chest"`` ou ``"player"``) : le champ public quand il est lu, sinon la vue du
    marqueur interne (piles non identifiées comprises) ; ``Uncertain`` si le groupe est inconnu."""
    public = state.chest_slots if group == "chest" else state.player_slots
    if public is not None:
        return public
    marker = getattr(state, "unidentified", None)
    view = None if marker is None else getattr(marker, group)
    if view is None:
        raise Uncertain("Les emplacements de l’inventaire sont inconnus.")
    return view


def known_counts(view):
    """Comptes des seules piles identifiées d'une vue ; les piles non identifiées n'y figurent pas."""
    return counts(tuple(None if isinstance(slot, UnidentifiedStack) else slot for slot in view))


def anonymous_signature(view):
    """Position et quantité de chaque pile non identifiée d'une vue : ce qui doit rester inchangé après un transfert."""
    return tuple((position, slot.count) for position, slot in enumerate(view) if isinstance(slot, UnidentifiedStack))


def comparable_slots(state):
    """Contenu des deux inventaires comparable entre deux lectures : champ public, sinon vue du marqueur avec les piles
    non identifiées réduites à leur quantité (motif, candidats et vignette d'une icône animée peuvent varier)."""
    out = []
    for group in ("chest", "player"):
        try:
            view = inventory_view(state, group)
        except Uncertain:
            out.append(None)
        else:
            out.append(tuple(("unidentified", slot.count) if isinstance(slot, UnidentifiedStack) else slot
                             for slot in view))
    return tuple(out)


def anonymous_blockers(state, item, source=None):
    """Piles non identifiées qui **pourraient être** ``item`` : ``((groupe, position, UnidentifiedStack), ...)``. Vide
    sans pile non identifiée. ``source`` : ``(groupe, position)`` de la pile qu'on déplace.

    Règle (docs/identification-objets.md, ID3). Une pile non identifiée peut être l'objet demandé (ambiguë entre des
    candidats qui l'incluent, ou totalement inconnue) : le stock de cet objet, et la fusion de la pile déplacée avec
    elle, ne sont alors pas établis. Elle n'est écartée que si l'on **prouve** qu'elle n'est pas cet objet :

    1. le lecteur par gabarits a lu la case et l'ensemble complet de ses candidats exclut l'objet
       (``candidates`` n'est pas ``None`` et ne le contient pas) ;
    2. le gabarit de l'objet est **confirmé** par une pile identifiée du même objet dont un gabarit concorde (la pile
       déplacée elle-même quand ``source`` est connue). Une pile qui rendrait comme cet objet serait donc elle aussi
       reconnue ; ne pas l'être prouve un rendu différent (reflet d'enchantement, teinte), donc pas une pile
       fusionnable avec la source.

    Sans gabarit confirmé, l'absence de correspondance ne prouve rien (le gabarit peut ne pas valoir pour ce client)."""
    marker = getattr(state, "unidentified", None)
    if marker is None:
        return ()
    views = {"chest": inventory_view(state, "chest"), "player": inventory_view(state, "player")}
    confirmed = {"chest": marker.chest_confirmed, "player": marker.player_confirmed}
    if source is not None:
        group, position = source
        proven = position in confirmed[group] and views[group][position][0] == item
    else:
        proven = any(views[group][position][0] == item for group in views for position in confirmed[group])
    blockers = []
    for group, view in views.items():
        for position, stack in enumerate(view):
            if isinstance(stack, UnidentifiedStack) and not (
                    proven and stack.candidates is not None and item not in stack.candidates):
                blockers.append((group, position, stack))
    return tuple(blockers)


def unidentified_message(item, blockers):
    """Message du refus ``item_unidentified`` : nombre et motifs, sans coordonnées ni case."""
    reasons = {}
    for _, _, stack in blockers:
        reasons[stack.reason] = reasons.get(stack.reason, 0) + 1
    detail = ", ".join(f"{reason} × {count}" for reason, count in sorted(reasons.items()))
    return (f"item_unidentified : {len(blockers)} pile(s) non identifiée(s) ({detail}) ne peuvent pas être écartées "
            f"comme {item} ; le stock et la destination de cet objet ne sont pas établis.")


def with_swim(result, backend):
    """Ajoute le champ additif ``swim`` (compte rendu de la nage, dont ``in_water``) à une réponse, même refusée ou
    incertaine. Une issue connue qui n'est pas celle demandée (arrêt, ``exit_failed``) devient ``failed``, code
    ``action_failed`` : rien n'est en attente et l'observation reste jointe."""
    report = getattr(backend, "swim_report", None)
    found = report() if callable(report) else None
    if found is None:
        return result
    result = {**result, "swim": found}
    if result.get("status") == "confirmed" and found.get("status") not in SWIM_SUCCESS:
        wet = {True: "oui", False: "non"}.get(found.get("in_water"), "inconnu")  # ``None`` n'est jamais « non »
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('status')} : {found.get('reason')} (dans l'eau : {wet})."}
    return result


def with_boat(result, backend):
    """Ajoute le champ additif ``boat`` ; une issue connue qui n'est pas celle demandée devient ``failed``, comme
    ``with_swim``."""
    report = getattr(backend, "boat_report", None)
    found = report() if callable(report) else None
    if found is None:
        return result
    result = {**result, "boat": found}
    if result.get("status") == "confirmed" and found.get("status") not in BOAT_SUCCESS:
        aboard = {True: "oui", False: "non"}.get(found.get("in_boat"), "inconnu")
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('status')} : {found.get('reason')} (à bord : {aboard})."}
    return result


def with_fire(result, backend):
    """Ajoute le champ additif ``fire`` (compte rendu de ``escape_fire``) à une réponse, même refusée ou incertaine. Une
    issue connue autre que l'extinction devient ``failed``, code ``action_failed`` : jamais une réussite."""
    report = getattr(backend, "fire_report", None)
    found = report() if callable(report) else None
    if found is None:
        return result
    result = {**result, "fire": found}
    if result.get("status") == "confirmed" and found.get("status") not in FIRE_SUCCESS:
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('status')} : {found.get('reason')} (joueur non prouvé éteint)."}
    return result


def with_fish(result, backend):
    """Ajoute le champ additif ``fish`` (compte rendu de ``fish_once``). Une issue connue autre que la touche ferrée ou
    le retrait sans prise devient ``failed``, code ``action_failed`` : jamais une réussite."""
    report = getattr(backend, "fish_report", None)
    found = report() if callable(report) else None
    if not found:
        return result
    result = {**result, "fish": dict(found)}
    if result.get("status") == "confirmed" and found.get("outcome") not in FISH_SUCCESS:
        wet = {True: "oui", False: "non"}.get(found.get("line_in_water"), "inconnu")
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('reason')} (ligne à l'eau : {wet})."}
    return result


def with_potion(result, backend):
    """Ajoute le champ additif ``potion`` ; une issue connue qui n'est pas celle demandée devient ``failed``, comme
    ``with_swim``."""
    report = getattr(backend, "potion_report", None)
    found = report() if callable(report) else None
    if found is None:
        return result
    result = {**result, "potion": found}
    if result.get("status") == "confirmed" and found.get("status") not in POTION_SUCCESS:
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"{found.get('status')} : {found.get('reason')} (effet non établi)."}
    return result


def plan_fire(config, state):
    """Préconditions de ``escape_fire`` visibles du moteur. Le contact, le sol et l'eau relèvent du backend."""
    reading = state.reading
    check_state(config, afloat(reading))
    if (state.metadata or {}).get("focused") is False:
        raise FocusLost("La fenêtre de jeu a perdu le focus.")
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("Fuir la lave ou le feu exige la vue de jeu avec position et angles lus.")
    return Action("escape_fire", seconds=0.0)


def with_break(result, found):
    """Ajoute le champ additif ``break`` à une réponse de ``break_block``. Un bloc **intact prouvé**
    (``not_broken``) est un échec : statut ``failed`` (additif v1, 2026-12-18), code ``action_failed``, rendu d'abord à
    l'agent local, qui réessaie ou change d'approche (``ManagedSession.delegate_steps``) ; la manageuse ne le voit qu'en
    blocage final. L'effet est connu (rien n'est en attente) : l'observation reste jointe. ``uncertain`` n'est jamais
    requalifié."""
    result = {**result, "break": found}
    if result.get("status") == "confirmed" and found.get("status") == "not_broken":
        result = {**result, "status": "failed", "code": "action_failed",
                  "reason": f"Bloc intact prouvé ({found.get('reason')}, relâché : {found.get('released')}) : le bloc "
                            "n'a pas été cassé ; rien n'est en attente."}
    return result


# Paramètres admis pour un pas interne seulement, absents du catalogue et du protocole. ``sneak`` : pose d'un passage au
# bord de la lave, accroupi même contre un appui plein (docs/eau-et-bateaux.md, B3).
INTERNAL_PARAMETERS = {"place_block": {"sneak": {"type": "boolean", "optional": True}}}


def parameters(name, args, internal=False):
    specs = (RULES[name] if name in RULES else INTERNAL_RULES[name])[1]
    if internal:
        specs = {**specs, **INTERNAL_PARAMETERS.get(name, {})}
    required = {key for key, spec in specs.items() if not spec.get("optional")}
    if not isinstance(args, dict) or not required <= args.keys() <= specs.keys():
        raise Uncertain("Paramètres obligatoires ou clés inattendues.")
    if name == "hold_item" and ("item" in args) == ("for_block" in args):
        raise Uncertain("Tenir un objet : exactement un de item et for_block.")
    for key, spec in specs.items():
        if key not in args:
            continue
        value = args[key]
        if spec["type"] == "integer":
            valid = type(value) is int and spec["minimum"] <= value <= spec["maximum"]
        elif spec["type"] == "boolean":
            valid = type(value) is bool
        elif spec["type"] == "array" and spec["items"]["type"] == "array":  # suite de cases
            valid = (isinstance(value, (list, tuple)) and 1 <= len(value) <= spec["maxItems"]
                     and all(type(part) is int for cell in value for part in vector(cell, 3)))
        elif spec["type"] == "array" and spec["items"]["type"] == "string":
            valid = (isinstance(value, (list, tuple)) and len(value) <= spec["maxItems"]
                     and all(isinstance(part, str) and ITEM.fullmatch(part) for part in value))
        elif spec["type"] == "array":
            valid = all(type(part) is int for part in vector(value, spec.get("maxItems", 3)))
        else:
            valid = isinstance(value, str) and (
                value in spec["enum"] if "enum" in spec else bool(ITEM.fullmatch(value))
            )
        if not valid:
            raise Uncertain(f"Paramètre invalide : {key}.")
    return args


def block_center(block):
    return tuple(value + 0.5 for value in block)


def walk_end(reading, to):
    return (to[0] + 0.5, reading.position[1], to[1] + 0.5)


def plan_walk_segment(config, reading, to):
    """Préconditions d'un tronçon (``walk_segment``) ; ``Action`` dont ``target`` est l'arrivée ``(x, y, z)``."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("Un tronçon de marche exige la vue de jeu avec position et angles lus.")
    end = walk_end(reading, to)
    length = math.hypot(end[0] - reading.position[0], end[2] - reading.position[2])
    if not WALK_SEGMENT_MIN <= length <= WALK_SEGMENT_MAX:
        raise Uncertain(f"Tronçon de {length:.2f} bloc hors des bornes ({WALK_SEGMENT_MIN} à {WALK_SEGMENT_MAX}).")
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("L'arrivée du tronçon sort de la zone autorisée (avec marge).")
    if reading.phase == "nuit" and config.bed is not None and (
            bed_distance(config, end) >= bed_distance(config, reading.position)):
        raise Uncertain("De nuit, seul un trajet qui rapproche du lit est permis.")
    return Action("walk_segment", target=end, seconds=0.0)


def afloat(reading):
    """``reading`` sans l'exigence d'immobilité, qu'un nageur ne remplit jamais ; une immobilité non lue reste
    refusée par ``check_state``."""
    return replace(reading, stationary=True) if type(reading.stationary) is bool else reading


def plan_swim(config, reading, name, to=None, seconds=None):
    """Préconditions visibles du moteur pour la nage ; ``target`` : centre de la colonne visée, à la hauteur lue ;
    ``quantity`` : temps accordé (s). L'eau vue, les berges, la santé et l'air relèvent du backend."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("La nage exige la vue de jeu avec position et angles lus.")
    if to is None:
        return Action(name, quantity=seconds, seconds=0.0)
    end = walk_end(reading, to)
    if math.hypot(end[0] - reading.position[0], end[2] - reading.position[2]) > WALK_SEGMENT_MAX:
        raise Uncertain(f"Tronçon de nage de plus de {WALK_SEGMENT_MAX:g} blocs.")
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("L'arrivée de la nage sort de la zone autorisée (avec marge).")
    return Action(name, target=end, quantity=seconds, seconds=0.0)


def plan_look_afloat(reading, targets):
    """Préconditions de ``look_afloat`` visibles du moteur : vue de jeu, cases à portée de F3. L'immobilité n'est pas
    exigée ; l'eau vue sous le joueur, la santé et l'air relèvent du backend."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None:
        raise Uncertain("Regarder depuis l'eau exige la vue de jeu avec position et angles lus.")
    x, y, z = reading.position
    cells = tuple(dict.fromkeys(tuple(cell) for cell in targets))
    if any(math.dist((x, y + STANDING_EYE, z), block_center(cell)) > INSPECT_RANGE for cell in cells):
        raise Uncertain(f"Une case à regarder est à plus de {INSPECT_RANGE:g} blocs de l'œil (portée de F3).")
    return Action("look_afloat", target=cells, seconds=0.0)


def plan_dive_to(config, reading, to):
    """Préconditions de ``dive_to`` visibles du moteur : celles d'une nage vers la colonne, puis la case visée dans la
    zone. ``target`` : centre de cette case. L'eau vue, la remontée et la durée relèvent du backend."""
    planned, end = plan_swim(config, reading, "dive_to", (to[0], to[2])), block_center(to)
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("La case à atteindre en plongée sort de la zone autorisée (avec marge).")
    return replace(planned, target=end)


def plan_boat(config, reading, name, at=None, seconds=None, to=None):
    """Préconditions du bateau visibles du moteur ; ``target`` : case d'eau de la pose, ou centre de la colonne ``to``
    d'une navigation. Le reste relève du backend."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None:
        raise Uncertain("Le bateau exige la vue de jeu avec position et angles lus.")
    if to is not None:
        end = walk_end(reading, to)
        if math.dist(end[::2], reading.position[::2]) > SAIL_SEGMENT_MAX:
            raise Uncertain(f"Tronçon de navigation de plus de {SAIL_SEGMENT_MAX:g} blocs.")
        if not config.zone.contains(end, WALK_ZONE_MARGIN):
            raise Uncertain("L'arrivée de la navigation sort de la zone autorisée (avec marge).")
        return Action(name, target=end, seconds=0.0)
    if at is not None and not config.zone.contains(block_center(at), WALK_ZONE_MARGIN):
        raise Uncertain("La case d'eau du bateau sort de la zone autorisée (avec marge).")
    return Action(name, target=None if at is None else tuple(at), quantity=seconds, seconds=0.0)


def plan_pillar(config, reading, name, item=None):
    """Préconditions d'un pas de pilier ; ``Action`` dont ``target`` est la position d'arrivée des pieds."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("Un pas de pilier exige la vue de jeu avec position et angles lus.")
    x, y, z = reading.position
    if abs(y - round(y)) > POSITION_ERROR:
        raise Uncertain("Un pas de pilier part de pieds à une hauteur entière.")
    end = (x, round(y) + (1.0 if name == "pillar_up" else -1.0), z)
    if not config.zone.contains(end, WALK_ZONE_MARGIN if name == "pillar_up" else 0.0):
        raise Uncertain("L'arrivée du pas de pilier sort de la zone autorisée.")
    return Action(name, target=end, item=item, seconds=0.0)


def plan_step_segment(config, reading, to):
    """Préconditions d'une marche (``step_segment``) ; ``Action`` dont ``target`` est l'arrivée ``(x, y, z)`` (centre de
    la colonne, pieds au bloc ``to[1]``). Montée d'un bloc au plus ; descente de 1 à ``MAX_DROP`` blocs (chute bornée,
    lot A du déplacement : changement additif, une descente de 2 blocs naguère refusée est admise) ; au-delà, refus
    ``drop_too_high`` sans entrée. La carte (colonne d'arrivée praticable, cases de chute vides) est vérifiée par
    l'itinéraire et par le backend."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None:
        raise Uncertain("Une marche d'un bloc exige la vue de jeu avec position et angles lus.")
    x, y, z = reading.position
    feet = round(y)
    if abs(y - feet) > POSITION_ERROR:
        raise Uncertain("Une marche d'un bloc part de pieds à une hauteur entière.")
    column = (math.floor(x), math.floor(z))
    rise = to[1] - feet
    if abs(to[0] - column[0]) + abs(to[2] - column[1]) != 1 or rise == 0 or rise > 1:
        raise Uncertain("Marche d'un bloc : colonne voisine de côté, un bloc plus haut ou de 1 à "
                        f"{MAX_DROP} blocs plus bas.")
    if rise < -MAX_DROP:
        raise Uncertain(f"drop_too_high: descente de {-rise} blocs au-delà de la chute bornée ({MAX_DROP}).")
    end = (to[0] + 0.5, float(to[1]), to[2] + 0.5)
    if not config.zone.contains(end, WALK_ZONE_MARGIN):
        raise Uncertain("L'arrivée de la marche sort de la zone autorisée (avec marge).")
    if reading.phase == "nuit" and config.bed is not None and (
            bed_distance(config, end) >= bed_distance(config, reading.position)):
        raise Uncertain("De nuit, seul un trajet qui rapproche du lit est permis.")
    return Action("step_segment", target=end, seconds=0.0)


def plan_scan_area(config, reading, args):
    """Préconditions d'un balayage sur place (``scan_area``) : vue de jeu, position et angles lus, plan de regards
    borné. ``Action`` dont ``quantity`` est le pas de lacet et ``kind`` la bande de tangage. Permis de nuit (aucun
    déplacement)."""
    from .explore import DEFAULT_YAW_STEP, MAX_SCAN_LOOKS, scan_plan

    if reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None:
        raise Uncertain("Un balayage exige la vue de jeu avec position et angles lus.")
    if "targets" in args:
        x, y, z = reading.position
        cells = tuple(dict.fromkeys(tuple(cell) for cell in args["targets"]))
        if any(math.dist((x, y + STANDING_EYE, z), block_center(cell)) > INSPECT_RANGE for cell in cells):
            raise Uncertain(f"Une case à regarder est à plus de {INSPECT_RANGE:g} blocs de l'œil (portée de F3).")
        return Action("scan_area", target=cells, kind="water" if args.get("water") is True else "cells", seconds=0.0)
    if "water" in args:
        raise Uncertain("Lire l'eau exige les cases à regarder (targets).")
    step, band = args.get("step", DEFAULT_YAW_STEP), args.get("band", "all")
    if len(scan_plan(reading.yaw, step, band)) > MAX_SCAN_LOOKS:
        raise Uncertain(f"Balayage de plus de {MAX_SCAN_LOOKS} regards : pas trop fin pour cette bande.")
    return Action("scan_area", quantity=step, kind=band, seconds=0.0)


INSPECT_RANGE = PROBE_RANGE  # blocs : portée de la lecture réduite de F3 (essai 10.85)


def plan_inspect_block(config, reading, target):
    """Préconditions de ``inspect_block`` visibles du moteur (B7) : vue de jeu, position et angles lus, case dans la
    zone, œil à au plus ``INSPECT_RANGE`` du centre, case différente de celles des pieds et de la tête. Le contrôle de
    ``reducedDebugInfo`` relève du backend. ``Action`` dont ``target`` est la case."""
    if reading.screen != "jeu" or reading.position is None or reading.yaw is None or reading.pitch is None:
        raise Uncertain("Revérifier une case exige la vue de jeu prouvée (aucun menu) avec position et angles lus.")
    target = tuple(target)
    center = block_center(target)
    if not config.zone.contains(center):
        raise Uncertain("La case à revérifier est hors de la zone autorisée.")
    x, y, z = reading.position
    eye = (x, y + STANDING_EYE, z)
    if math.dist(eye, center) > INSPECT_RANGE:
        raise Uncertain(f"La case est à plus de {INSPECT_RANGE:g} blocs de l'œil (portée de F3).")
    feet = (math.floor(x), floor_level(y), math.floor(z))
    if target in (feet, (feet[0], feet[1] + 1, feet[2])):
        raise Uncertain("La case est celle des pieds ou de la tête du joueur.")
    return Action("inspect_block", target=target, seconds=0.0)


def inspect_outcome(target, position, yaw, pitch, hit, hit_id):
    """Issue de ``inspect_block`` (pure) d'après une lecture réduite : ``position`` (pieds), angles, bloc visé ``hit``
    (``None`` : rien n'est visé dans la portée) et son identifiant. ``{"status": "solid" | "empty" | "occluded",
    "target", "block", "seen", "seen_block"}``. ``solid`` : le bloc visé est la case (identifiant exigé) ; ``empty`` :
    le rayon traverse la case (au moins ``MIN_SEGMENT``) avant le bloc visé, ou rien n'est visé ; ``occluded`` : le bloc
    visé est avant la case. ``Uncertain`` si le rayon ne traverse pas la case ou si l'identifiant manque."""
    target = tuple(target)
    answer = {"target": list(target), "block": None, "seen": None, "seen_block": hit_id}
    if hit is None:
        return {**answer, "status": "empty", "seen_block": None}
    hit = tuple(hit)
    if hit == target:
        if not hit_id:
            raise Uncertain("Identifiant du bloc visé illisible : la case n'est pas relue.")
        return {**answer, "status": "solid", "block": hit_id, "seen": list(hit)}
    eye = (position[0], position[1] + STANDING_EYE, position[2])
    start, spans = 0.0, {}
    for cell, length in traversed(eye, direction(yaw, pitch), INSPECT_RANGE + 2):
        spans.setdefault(cell, (start, length))
        start += length
    if hit not in spans or target not in spans:
        raise Uncertain("Le rayon du regard ne traverse pas la case ou le bloc visé : lecture non concluante.")
    answer = {**answer, "seen": list(hit)}
    if spans[hit][0] < spans[target][0]:
        return {**answer, "status": "occluded"}
    if spans[target][1] < MIN_SEGMENT:
        raise Uncertain("Le rayon ne fait qu'effleurer la case : lecture non concluante.")
    return {**answer, "status": "empty"}


def plan_break_block(state, args, breaking, block_tags):
    """Préconditions de ``break_block`` visibles du moteur (docs/monde-casser.md, C3) : vue de jeu, bloc visé lu égal à
    la cible, cible autorisée par les permissions de session. Portée, identifiant lu, objet tenu et dureté relèvent du
    backend, qui les lit. ``Action`` dont ``target`` est le bloc et ``item`` l'identifiant attendu."""
    from .block_break import permits

    reading, target = state.reading, tuple(args["target"])
    if reading.screen != "jeu" or reading.position is None:
        raise Uncertain("not_game_view : casser un bloc exige la vue de jeu prouvée (aucun menu) avec la position lue.")
    if reading.target is None or tuple(reading.target) != target:
        raise Uncertain("target_mismatch : le bloc visé n'est pas celui demandé ; viser d'abord le bloc à casser.")
    allowed, code = permits(breaking, target, args["block"], block_tags)
    if not allowed:
        raise Uncertain(f"{code} : cassage refusé par les permissions de la session.")
    return Action("break_block", target=target, item=args["block"], seconds=0.0, collect=args.get("collect") is True)


def plan_target_breakable(reading, target, breaking, reach=None):
    """Visée d'un bloc **cassable** (ajout, docs/monde-recolter.md) : bloc non déclaré, permis par la partie spatiale
    des permissions de cassage (zone, ``area`` ou ``radius``, jamais une station), œil à au plus ``reach`` (portée du
    cassage) de la face visée. Le type n'est pas vérifié à la visée : ``break_block`` vérifie l'identifiant lu
    ensuite."""
    from .harvest import BLOCK_KIND, DEFAULT_REACH, block_reach, place_permitted

    if reading.screen != "jeu" or reading.position is None:
        raise Uncertain("Ce bloc ne peut pas être approché ou visé dans ce contexte.")
    allowed, code = place_permitted(breaking, target)
    if not allowed:
        raise Uncertain(f"not_permitted : bloc non cassable dans cette session ({code}).")
    reach = DEFAULT_REACH if reach is None else reach
    distance = block_reach(reading.position, target)
    if distance > reach:
        raise Uncertain(f"out_of_reach : bloc hors de portée ({distance:.2f} > {reach}).")
    return Action("target", target=target, kind=BLOCK_KIND)


def plan_observed(config, state, name, args, opened=None, *, breaking=None, block_tags=None, reach=None,
                  water_fight=False):
    """Action planifiée pour ``name`` d'après ``state``. ``opened`` : ``(type, bloc)`` de l'établi ou du four ouvert
    **par le moteur** (``Engine.opened``), exigé par les capacités internes ``craft``, ``smelt`` et ``collect``.
    ``breaking`` : ``BreakPermissions`` de la session et ``block_tags`` : ``(bloc, tag) -> bool | None``, pour
    ``break_block`` ; ``breaking`` rend aussi visable (``target``) un bloc cassable à au plus ``reach`` de l'œil."""
    reading = state.reading
    if name in FIRE_ACTIONS:
        return plan_fire(config, state)
    moving = name in SWIM_ACTIONS - {"enter_water"} | BOAT_MOVING or water_fight  # ``water_fight`` : D2
    # Reprendre l'eau versée : elle pousse le joueur dès 0,7 s (vu en jeu). Le backend relit la source avant le clic.
    moving = moving or name == "fill_bucket" and args.get("fluid") == "water"
    check_state(config, afloat(reading) if moving else reading)
    if (state.metadata or {}).get("focused") is False:
        raise FocusLost("La fenêtre de jeu a perdu le focus.")
    if name == "dive_to":
        return plan_dive_to(config, reading, args["to"])
    if name == "look_afloat":
        return plan_look_afloat(reading, args["targets"])
    if name in RAPIDS_ACTIONS or name in CAVE_ACTIONS:
        return plan_rapids(config, reading, name, args.get("to"))
    if name in BREATH_ACTIONS:
        return replace(plan_rapids(config, reading, name, args["to"]), quantity=args.get("seconds"))
    if name in MONUMENT_ACTIONS:
        return plan_monument(config, reading, args, breaking, block_tags)
    if name in WRECK_ACTIONS:
        from .wreck import plan_loot

        return plan_loot(config, state, args)
    if name in SWIM_ACTIONS:
        return plan_swim(config, reading, name, args.get("to"), args.get("seconds"))
    if name in BOAT_CHEST_ACTIONS:
        from .boat_chest import plan_chest

        return plan_chest(config, state, name, args)
    if name in RIDER_ACTIONS:
        return replace(plan_boat(config, reading, name, seconds=args.get("seconds")), item=args.get("entity"))
    if name in BOAT_ACTIONS:
        return plan_boat(config, reading, name, args.get("at"), args.get("seconds"), args.get("to"))
    if name in BUCKET_ACTIONS:
        return plan_bucket(config, reading, name, args)
    if name == "walk_segment":
        planned = plan_walk_segment(config, reading, args["to"])
        return replace(planned, kind="edge") if args.get("edge") is True else planned
    if name == "step_segment":
        return plan_step_segment(config, reading, args["to"])
    if name in ("pillar_up", "pillar_down"):
        return plan_pillar(config, reading, name, args.get("item"))
    if name == "scan_area":
        return plan_scan_area(config, reading, args)
    if name == "break_block":
        return plan_break_block(state, args, breaking, block_tags)
    if name == "select_hotbar":
        if reading.screen != "jeu":
            raise Uncertain("Choisir une case de la barre rapide exige la vue de jeu prouvée (aucun menu).")
        return Action("select_hotbar", quantity=args["slot"], seconds=0.0)
    if name == "inspect_block":
        return plan_inspect_block(config, reading, args["target"])
    if name == "fish_once":
        if reading.screen != "jeu":
            raise Uncertain("not_game_view : pêcher exige la vue de jeu prouvée (aucun menu).")
        return Action(name, seconds=float(args.get("seconds", 45)))
    if name in POTION_ACTIONS:
        if reading.screen != "jeu":
            raise Uncertain("not_game_view : boire ou lire les effets part de la vue de jeu prouvée (aucun menu).")
        return Action(name, item=args.get("effect"), quantity=args.get("seconds"), seconds=0.0)
    if name in ("eat", "attack_entity"):
        if reading.screen != "jeu":
            raise Uncertain("not_game_view : manger ou frapper exige la vue de jeu prouvée (aucun menu).")
        return Action(name, item=args.get("item", args.get("entity")), seconds=0.0)
    if name == "fight_entity":
        if reading.screen != "jeu":
            raise Uncertain("not_game_view : combattre exige la vue de jeu prouvée (aucun menu).")
        immersed = args.get("immersed") is True
        if immersed and not water_fight:
            raise Uncertain("not_in_water : le combat immergé exige un joueur lu dans une eau vue.")
        # ``quantity`` : coups au plus ; ``seconds`` : durée maximale ; ``kind`` ``keep_weapon`` : objet tenu gardé.
        return Action(name, item=args["entity"], quantity=args.get("max_hits", FIGHT_DEFAULTS[0]),
                      seconds=float(args.get("max_seconds", FIGHT_DEFAULTS[1])),
                      kind=WATER_FIGHT["immersed" if immersed else args.get("weapon") is False] if water_fight
                      else "keep_weapon" if args.get("weapon") is False else None)
    if name == "hold_item":
        if reading.screen != "jeu":
            raise Uncertain("Tenir un objet exige la vue de jeu prouvée (aucun menu).")
        # ``kind`` porte ici le bloc pour lequel on veut le meilleur outil (champ générique de ``Action``).
        # ``quantity`` porte ici la case à libérer (``free_slot``) quand la barre est pleine.
        return Action("hold_item", item=args.get("item"), kind=args.get("for_block"), quantity=args.get("free_slot"),
                      seconds=0.0)
    if name in INTERNAL_RULES:
        menu = INTERNAL_MENU[name]
        kind = {"crafting": "crafting_table", "furnace": "furnace"}[menu]
        if (reading.screen != "autre" or state.menu_kind != menu or opened is None or opened[0] != kind
                or station_kind(config, opened[1]) != kind):
            raise Uncertain(f"{name} exige le menu {menu} d'un bloc déclaré, ouvert par le moteur.")
        if not state.cursor_empty:
            raise Uncertain("Le curseur doit être prouvé vide.")
        return Action(name, item=args.get("item"), quantity=args.get("times", args.get("quantity")),
                      fuel=args.get("fuel"), recipe=args.get("recipe"), prefer=tuple(args.get("prefer", ())))
    if name in {"navigate", "target"}:
        target = tuple(args["target"])
        kind = "bed" if target == config.bed else station_kind(config, target)
        if name == "target" and kind is None and breaking is not None:
            return plan_target_breakable(reading, target, breaking, reach)
        if (reading.screen != "jeu" or kind is None
                or config.require_day and reading.phase != "jour" and kind == "chest"):
            raise Uncertain("Ce bloc ne peut pas être approché ou visé dans ce contexte.")
        if name == "target" and not near(reading, target):
            raise Uncertain("Bloc hors de portée.")
        if name == "navigate" and (
            not config.zone.contains(reading.position, config.zone.travel + ORIGIN_ERROR + POSITION_ERROR)
            or target == config.bed and bed_distance(config, reading.position) <= 2
        ):
            raise Uncertain("Marge insuffisante pour un pas.")
        return Action(name, target=target, kind=kind)
    if name == "place_block":
        target = tuple(args["target"])
        if reading.screen != "jeu" or not config.zone.contains(block_center(target)):
            raise Uncertain("La pose exige la vue de jeu et une case cible dans la zone autorisée.")
        return Action("place_block", target=target, item=args["item"],
                      keys=("key.sneak",) if args.get("sneak") is True else ())  # touche maintenue pendant l'impulsion
    if name == "transfer_exact":
        partner = (state.metadata or {}).get("open_chest_partner")
        if (reading.screen != "coffre" or config.require_day and reading.phase != "jour" or not state.cursor_empty
                or state.open_chest not in config.chests or partner is not None and partner not in config.chests
                or not any(near(reading, block) for block in (state.open_chest, partner) if block is not None)):
            raise Uncertain("Le transfert exige un coffre autorisé à portée, de jour, et un curseur vide.")
        chest_view, player_view = inventory_view(state, "chest"), inventory_view(state, "player")
        blockers = anonymous_blockers(state, args["item"])
        if blockers:
            raise ItemUnidentified(unidentified_message(args["item"], blockers))
        chest, player = known_counts(chest_view), known_counts(player_view)
        source = chest if args["direction"] == "take" else player
        if source.get(args["item"], 0) < args["quantity"]:
            raise Uncertain("Stock source insuffisant.")
        return Action(name, target=state.open_chest, **args)
    if name == "open":
        # Le bloc visé (type lu par F3) doit être déclaré **sous ce type** : un autre bloc ou un bloc hors configuration
        # est refusé avant toute entrée.
        if (state.target_type not in STATION_MENU or reading.target is None
                or station_kind(config, reading.target) != state.target_type):
            raise Uncertain("Le type du bloc visé doit être confirmé et le bloc déclaré dans la configuration.")
    elif name == "sleep" and state.target_type != "bed":
        raise Uncertain("Le type du bloc visé doit être confirmé.")
    if name == "open" and state.target_type == "chest":
        partner = (state.metadata or {}).get("target_chest_partner")
        if partner is not None and partner not in config.chests:
            raise Uncertain("Les deux moitiés du double coffre doivent être autorisées.")
    if name == "close" and not state.cursor_empty:
        raise Uncertain("La fermeture exige un curseur vide.")
    if name == "close" and reading.screen == "autre":
        # L'inventaire du joueur n'est lié à aucun bloc : Échap suffit ; l'établi et le four doivent être déclarés.
        declared = {"crafting": config.crafting_tables, "furnace": config.furnaces,
                    "inventory": True}.get(state.menu_kind)
        if not declared:
            raise Uncertain("Ce menu n'est ni un coffre, ni l'inventaire, ni un établi ou un four déclarés.")
        return Action("close", keys=("esc",))
    line = " ".join((name, *(str(args[key]) for key in RULES[name][1])))
    action = plan(config, reading, line, state.size)
    return replace(action, target=reading.target) if name in {"open", "sleep"} else action


WALK_LATERAL = 0.5  # écart latéral admis à la ligne (couloir de surveillance 0,35 + incertitude)
WALK_OVERSHOOT = 0.35  # dépassement admis de l'arrivée


def verify_walk(old, new, end):
    """Effet observé d'un tronçon, indépendant du backend : vue de jeu, même hauteur, avance le long de la ligne
    entre zéro (arrêt immédiat) et l'arrivée plus ``WALK_OVERSHOOT``, écart latéral borné. Un arrêt avant l'arrivée
    (mur, bord) est un effet connu : la nouvelle position le montre à l'appelant."""
    start = old.position
    vx, vz = end[0] - start[0], end[2] - start[2]
    length = math.hypot(vx, vz)
    dx, dz = new.position[0] - start[0], new.position[2] - start[2]
    progress, lateral = (dx * vx + dz * vz) / length, abs(dx * vz - dz * vx) / length
    if (new.screen != "jeu" or not same_floor(new.position[1], floor_level(start[1]), tolerance=POSITION_ERROR)
            or not -POSITION_ERROR <= progress <= length + WALK_OVERSHOOT or lateral > WALK_LATERAL):
        raise Uncertain("Le déplacement observé ne correspond pas au tronçon prévu.")


def verify_step(old, new, end):
    """Effet observé d'une marche d'un bloc : vue de jeu et soit les pieds à la hauteur d'arrivée dans la colonne visée,
    soit à la hauteur de départ sans avoir quitté la colonne de départ (arrêt avant la marche, effet connu)."""
    if new.screen != "jeu":
        raise Uncertain("La marche d'un bloc n'a pas laissé la vue de jeu.")
    x, y, z = new.position
    arrived = (abs(y - end[1]) <= POSITION_ERROR and math.floor(x) == math.floor(end[0])
               and math.floor(z) == math.floor(end[2]))
    stayed = (abs(y - old.position[1]) <= POSITION_ERROR and math.floor(x) == math.floor(old.position[0])
              and math.floor(z) == math.floor(old.position[2]))
    if not (arrived or stayed):
        raise Uncertain("La position observée ne correspond ni à l'arrivée ni au départ de la marche d'un bloc.")


def verify_recoil(before, after, action):
    """Effet observé toléré après un recul (lot C) : écran attendu (vue de jeu, ou même menu et curseur vide pour une
    capacité de menu), même dimension, déplacement d'au plus ``RECOIL_MAX`` blocs ; caméra libre. ``place_block`` garde
    son bloc visé. L'effet lui-même reste prouvé par le backend (``effect_proven``)."""
    old, new = before.reading, after.reading
    menu = action.label in INTERNAL_MENU
    if menu:
        if new.screen != "autre" or after.menu_kind != before.menu_kind or not after.cursor_empty:
            raise Uncertain("Le menu a changé ou le curseur contient un objet.")
    elif new.screen != "jeu":
        raise Uncertain("La vue de jeu n'est plus prouvée après l'action.")
    if old.dimension != new.dimension:
        raise Uncertain("La dimension a changé pendant l'action.")
    if old.position is None or new.position is None:
        if not menu:
            raise Uncertain("Position non lue avant ou après l'action : recul non mesurable.")
    elif math.dist(old.position, new.position) > RECOIL_MAX:
        raise Uncertain(f"recoil_exceeded : déplacement de plus de {RECOIL_MAX:g} blocs pendant l'action.")
    if action.label == "place_block" and new.target != action.target:
        raise Uncertain("La pose n'est pas confirmée : bloc visé différent de celui attendu.")


def verify_observed(config, before, after, action, *, recoil=False, turned=False):
    """Effet observé de ``action``. ``recoil`` (réconciliation d'une action restée en attente à cause d'un dégât, S6) :
    pour ``RECOIL_RECONCILE``, la stabilité de position n'est plus exigée (``verify_recoil``) ; ``attack_entity`` et
    ``fight_entity`` la tolèrent toujours. ``turned`` (``break_block`` seulement) : le backend a lui-même tourné la vue
    vers le bloc suivant après la preuve du cassage ; la caméra n'est plus comparée, la position reste exigée."""
    old, new = before.reading, after.reading
    old_meta, new_meta = before.metadata or {}, after.metadata or {}
    if (before.size != after.size or new_meta.get("focused") is False
            or any(old_meta.get(k) != new_meta.get(k) for k in ("window", "pid", "hwnd"))):
        raise Uncertain("La fenêtre de jeu a changé ou perdu le focus.")
    if action.label in SWIM_ACTIONS:  # le backend compare ensuite cette lecture à sa preuve (``effect_proven``)
        check_state(config, afloat(new))
        span = 0.0 if action.target is None else math.dist(old.position[::2], new.position[::2])
        if new.screen != "jeu" or span > SWIM_SPAN:  # sans cible (sortie, maintien) : la dérive n'a que la zone
            raise Uncertain("La vue de jeu ou la position lue ne correspond pas à la nage demandée.")
        return
    if action.label in BOAT_ACTIONS:  # de même : preuve du backend (``effect_proven``)
        check_state(config, afloat(new))
        screens = ("jeu", "coffre") if action.label in BOAT_CHEST_ACTIONS else ("jeu",)
        if new.screen not in screens or math.dist(old.position[::2], new.position[::2]) > SWIM_SPAN:
            raise Uncertain("La vue de jeu ou la position lue ne correspond pas à l'action du bateau.")
        return
    if action.label in BUCKET_ACTIONS:  # de même ; l'eau versée peut pousser le joueur
        check_state(config, afloat(new))
        if new.screen != "jeu" or math.dist(old.position, new.position) > RECOIL_MAX:
            raise Uncertain("La vue de jeu ou la position lue ne correspond pas à l'usage du seau.")
        return
    if action.label in FIRE_ACTIONS:  # de même : le backend compare ensuite cette lecture à sa preuve
        check_state(config, afloat(new))
        if new.screen != "jeu" or math.dist(old.position[::2], new.position[::2]) > FIRE_SPAN:
            raise Uncertain("La vue de jeu ou la position lue ne correspond pas à la réaction demandée.")
        return
    if action.label == "fight_entity" and action.kind in WATER_FIGHT.values():  # de même : fuite et dérive comprises
        check_state(config, afloat(new))
        if new.screen != "jeu" or math.dist(old.position[::2], new.position[::2]) > SWIM_SPAN:
            raise Uncertain("La vue de jeu ou la position lue ne correspond pas au combat dans l'eau.")
        return
    check_state(config, new)
    if action.label in RECOIL_ACTIONS or recoil and action.label in RECOIL_RECONCILE:
        verify_recoil(before, after, action)
        return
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
        expected = "bed" if action.target == config.bed else station_kind(config, action.target)
        typed = action.kind != "breakable"  # bloc cassable : coordonnées seules, break_block vérifie l'identifiant
        if (new.screen != "jeu" or new.target != action.target or typed and after.target_type != expected
                or math.dist(old.position, new.position) > POSITION_ERROR):
            raise Uncertain("La cible attendue n’est pas confirmée.")
    elif action.label == "place_block":
        if (new.screen != "jeu" or math.dist(old.position, new.position) > POSITION_ERROR
                or new.target != action.target):
            raise Uncertain("La pose n'est pas confirmée : bloc visé ou position différents de ceux attendus.")
    elif action.label in ("transfer_exact", "transfer_boat_chest"):
        verify_motion(config, old, new, action)
        if (new.screen != "coffre" or before.open_chest != after.open_chest or not after.cursor_empty
                or any(old_meta.get(k) != new_meta.get(k) for k in ("menu_id", "open_chest_partner"))):
            raise Uncertain("Le coffre a changé ou le curseur contient un objet.")
        if old_meta.get("server_inventory_tick") is not None:
            server_tick = new_meta.get("server_inventory_tick")
            if server_tick is None or server_tick <= old_meta["server_inventory_tick"]:
                raise Uncertain("Les deux inventaires attendent une nouvelle preuve du serveur intégré.")
        delta = action.quantity if action.direction == "deposit" else -action.quantity
        for group, change in (("chest", delta), ("player", -delta)):
            earlier, later = inventory_view(before, group), inventory_view(after, group)
            if anonymous_signature(earlier) != anonymous_signature(later):
                raise Uncertain("Une pile non identifiée a changé : le transfert exact n’est pas prouvé.")
            expected = known_counts(earlier)
            expected[action.item] = expected.get(action.item, 0) + change
            if expected[action.item] == 0:
                del expected[action.item]
            if known_counts(later) != expected:
                raise Uncertain("Les deux inventaires ne confirment pas le transfert exact.")
    elif action.label == "walk_segment":
        verify_walk(old, new, action.target)
    elif action.label == "step_segment":
        verify_step(old, new, action.target)
    elif action.label in ("pillar_up", "pillar_down"):  # regard baissé par le pas lui-même : caméra non comparée
        if new.screen != "jeu" or new.position is None or math.dist(new.position, action.target) > POSITION_ERROR:
            raise Uncertain("Le pas de pilier n'est pas confirmé : position ou vue différentes de celles attendues.")
    elif action.label == "scan_area":
        # Seul le regard a tourné : vue de jeu et position inchangée ; le balayage lui-même est journalisé par le
        # backend (``effect_proven``). Le monde n'est pas modifié.
        if new.screen != "jeu" or new.position is None or old.position is None or (
                math.dist(old.position, new.position) > POSITION_ERROR):
            raise Uncertain("Le joueur a bougé ou la vue de jeu n'est plus prouvée après le balayage.")
    elif action.label == "break_block":
        # Le joueur ne bouge pas, la caméra non plus (sauf ``turned``), et la vue de jeu reste : le cassage lui-même est
        # prouvé par le backend (``effect_proven``, lecture distincte postérieure à l'appui).
        if not turned:
            verify_motion(config, old, new, action)
        elif old.position is None or new.position is None or math.dist(old.position, new.position) > POSITION_ERROR:
            raise Uncertain("La position a changé ou n'est plus lue après le cassage et le regard suivant.")
        if new.screen != "jeu":
            raise Uncertain("La vue de jeu n'est plus prouvée après le cassage.")
    elif action.label == "select_hotbar":
        # La touche ne déplace rien : vue de jeu conservée et position inchangée ; la case choisie est prouvée par le
        # backend (``effect_proven``, lecture distincte postérieure).
        verify_motion(config, old, new, action)
        if new.screen != "jeu":
            raise Uncertain("La vue de jeu n'est plus prouvée après le choix de la case.")
    elif action.label == "fish_once":
        # Aucun déplacement ; le regard peut rester relevé après un arrêt. L'issue est jugée par ``effect_proven``.
        if new.screen != "jeu" or new.position is None or math.dist(old.position, new.position) > POSITION_ERROR:
            raise Uncertain("La vue de jeu ou la position a changé pendant le lancer.")
    elif action.label == "eat":
        # Le repas ne déplace pas le joueur : vue de jeu, position et caméra stables ; l'effet est jugé par le backend
        # (``effect_proven``). Un recul (coup reçu) rend la preuve incertaine (sauf réconciliation après dégât).
        verify_motion(config, old, new, action)
        if new.screen != "jeu":
            raise Uncertain("La vue de jeu n'est plus prouvée après le repas ou le clic.")
    elif action.label in POTION_ACTIONS:  # comme un repas, inventaire refermé : l'effet est jugé par le backend
        verify_motion(config, old, new, action)
        if new.screen != "jeu":
            raise Uncertain("La vue de jeu n'est plus prouvée après la lecture des effets.")
    elif action.label == "hold_item":
        # L'inventaire éventuellement ouvert est refermé : vue de jeu, position inchangée ; la case choisie et l'objet
        # tenu sont prouvés par le backend (``effect_proven``).
        verify_motion(config, old, new, action)
        if new.screen != "jeu":
            raise Uncertain("La vue de jeu n'est plus prouvée après avoir tenu l'objet.")
    elif action.label == "inspect_block":
        # Seul le regard a tourné : vue de jeu conservée et position inchangée ; la lecture réduite qui prouve l'issue
        # a eu lieu pendant l'exécution (``screen_inspect``), sans effet sur le monde.
        if new.screen != "jeu" or math.dist(old.position, new.position) > POSITION_ERROR:
            raise Uncertain("La vue de jeu ou la position a changé pendant la revérification.")
    elif action.label in INTERNAL_RULES:
        # Capacités internes : le menu reste le même (type et fenêtre), rien ne bouge ; l'effet lui-même est prouvé par
        # le backend (``effect_proven``, lecture complète du lot) dans ``Engine.confirm``.
        verify_motion(config, old, new, action)
        if new.screen != "autre" or after.menu_kind != before.menu_kind or not after.cursor_empty:
            raise Uncertain("Le menu a changé ou le curseur contient un objet.")
    else:
        wake = "reveil" if new_meta.get("sleep_and_wake_confirmed") is True else ""
        station = action.label == "open" and station_kind(config, action.target) in ("crafting_table", "furnace")
        verify(config, old, new, action, wake, screen="autre" if station else None)
        if station:
            if after.menu_kind != STATION_MENU[station_kind(config, action.target)]:
                raise Uncertain("Le menu ouvert n'est pas celui du bloc visé.")
        elif action.label == "open":
            expected = {action.target, old_meta.get("target_chest_partner")}
            observed = {after.open_chest, new_meta.get("open_chest_partner")}
            if expected != observed or after.open_chest is None:
                raise Uncertain("L’identité du coffre ouvert n’est pas confirmée.")


def same_evidence(first, second):
    fields = ("session_id", "size", "target_type", "open_chest",
              "chest_slots", "player_slots", "cursor_empty", "menu_kind")
    old_meta, new_meta = first.metadata or {}, second.metadata or {}
    if comparable_slots(first) != comparable_slots(second):  # piles non identifiées : champ public ``None``
        return False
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
        self._executions = 0  # exécutions lancées (entrées possibles) : une lecture antérieure n'est plus réutilisée
        self._latest_executions = 0  # valeur de ``_executions`` à la prise de ``latest``
        self._closing = False  # une fermeture (``close``) est en cours de proposition ou de réconciliation
        self._leftover_seen = False  # un menu fermable a été toléré hors de l'origine (démarrage en attente)
        self.mission_checkpoints = {}
        self.opened = None  # ``(type, bloc)`` de l'établi ou du four ouvert **par le moteur** (E8.5 lot 1)
        self._proposed = None  # action de la proposition en cours, pour suivre ``opened``
        # Survie (docs/monde-survie.md) : seuils de la session (``SurvivalLimits`` lus par ``state.load_survival`` ;
        # ``None`` : valeurs par défaut) et baisse de santé du dernier ``propose`` (S6), lue par les sous-missions.
        limits = getattr(backend, "survival_limits", None)  # posé par ``prepare_screen_control`` (clé ``survival``)
        self.survival = limits if isinstance(limits, SurvivalLimits) else None
        self.last_damage = None
        self.pending_damage = None  # baisse de santé de l'action en attente (S6) : réconciliation avec recul toléré
        # B2 : effets incertains mis de côté le temps de fuir ou de respirer ; ceux qu'une fuite au contact prouvé a
        # laissés derrière elle (``_settle_passed``).
        self._fire_held, self._fire_passed = [], ()
        attach = getattr(backend, "attach_zone", None)
        if callable(attach):  # la nage surveille la zone à chaque lecture, pendant l'exécution
            attach(getattr(config, "zone", None))
        attach = getattr(backend, "attach_config", None)
        if callable(attach):  # D4 : mêmes règles pour un coffre ouvert pendant un trajet immergé
            attach(config)

    def permits(self, name, *, internal=False):
        """Capacité offerte. ``internal`` : appel de sous-mission (``craft``, ``smelt``, ``collect``, ``smelt_status``
        n'existent que pour lui) ; le catalogue de la manageuse n'en passe jamais."""
        if name in GAME_VIEW_INTERNAL:
            return internal and name in getattr(self.backend, "internal_capabilities", ())
        if name in INTERNAL_RULES or name in INTERNAL_READS:
            offered = getattr(self.backend, "internal_capabilities", ())
            stations = self.config.crafting_tables if name == "craft" else self.config.furnaces
            return internal and name in offered and bool(stations)
        if name not in RULES or name not in self.backend.capabilities:
            return False
        if name == "break_block":  # offert seulement si la session l'autorise (clé ``breaking``) : sinon absent
            return getattr(self.backend, "breaking", None) is not None
        if name == "sleep":
            return self.config.bed is not None
        if name == "open":
            return bool(self.config.chests or self.config.crafting_tables or self.config.furnaces)
        if name == "transfer_exact":
            return bool(self.config.chests)
        if name == "place_block":
            return getattr(self.backend, "placing", None) is not None
        if name in {"target", "navigate"}:
            declared = (self.config.bed is not None or bool(self.config.chests or self.config.crafting_tables
                                                            or self.config.furnaces))
            # ``target`` vise aussi un bloc cassable quand la session autorise le cassage (docs/monde-recolter.md).
            return declared or name == "target" and getattr(self.backend, "breaking", None) is not None
        return True

    def internal_capabilities(self):
        """Capacités internes offertes aux sous-missions (même forme que ``capabilities``) : jamais au catalogue de la
        manageuse."""
        entries = []
        for name, (description, specs) in INTERNAL_RULES.items():
            if self.permits(name, internal=True):
                entries.append({
                    "name": name, "description": description, "preconditions": INTERNAL_EVIDENCE[name][0],
                    "evidence": INTERNAL_EVIDENCE[name][1],
                    "reconcile": ("Relire la position ; jamais de renvoi." if name in (
                        "walk_segment", "step_segment", "pillar_up", "pillar_down", *SWIM_ACTIONS, *BOAT_ACTIONS)
                                  else "Relire la position ; le balayage ne modifie rien, jamais de renvoi."
                                  if name == "scan_area"
                                  else "Relire la case choisie ; jamais de renvoi." if name == "select_hotbar"
                                  else "Relire la case choisie, l'objet tenu et le menu ; jamais de renvoi."
                                  if name == "hold_item"
                                  else "Relire sans rotation ; aucun effet sur le monde, jamais de renvoi."
                                  if name == "inspect_block"
                                  else "Relire la faim et l'objet tenu ; jamais de renvoi." if name == "eat"
                                  else "Rien en attente : relire l'entité visée ; jamais de relance automatique."
                                  if name in ("attack_entity", "fight_entity")
                                  else "Relire sans clic l'effet du lot ; jamais de renvoi."),
                    "qualification": getattr(self.backend, "qualification", "backend_declared"),
                    "parameters": {"type": "object", "properties": specs,
                                   "required": [key for key, spec in specs.items() if not spec.get("optional")],
                                   "additionalProperties": False}})
        return entries

    def _limits(self, name):
        """Limites d'une capacité du catalogue : celles du backend, plus les permissions de session de ``break_block``
        (``breaking``, pour informer la manageuse). ``None`` si le backend n'en rend aucune."""
        limits = getattr(self.backend, "capability_limits", None)
        found = limits(name) if limits is not None else None
        if name == "break_block":
            found = {**(found or {}), "breaking": self.backend.breaking.to_dict()}
        return found

    def capabilities(self):
        return [
            {"name": name, "description": description,
             "preconditions": ACTION_EVIDENCE[name][0], "evidence": ACTION_EVIDENCE[name][1],
             "reconcile": ("Relire un tick distinct et revérifier l’effet avant toute nouvelle entrée ; jamais de "
                           "renvoi de l'appui." if name == "break_block" else
                           "Relire un tick distinct et revérifier l’effet avant toute nouvelle entrée."),
             "qualification": getattr(self.backend, "qualification", "backend_declared"),
             **({"limits": found} if (found := self._limits(name)) is not None else {}),
             "parameters": {"type": "object", "properties": specs,
                            "required": [key for key, spec in specs.items() if not spec.get("optional")],
                            "additionalProperties": False}}
            for name, (description, specs) in RULES.items() if self.permits(name)
        ]

    def observe(self):
        # Sans effet en attente, un backend peut préparer sa lecture par une entrée d'entretien bornée (ScreenControl :
        # stationnement du pointeur d'un coffre ouvert). Jamais pendant ou après une action non prouvée.
        idle = getattr(self.backend, "observe_idle", None) if self.pending is None else None
        return self._accept((idle or self.backend.observe)())

    def _accept(self, state):
        """Contrôles d'une lecture du backend avant qu'elle devienne ``latest`` (session, séquence, âge, démarrage)."""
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
        self._latest_executions = self._executions
        if self.opened is not None and (
                state.reading.screen == "jeu" or state.menu_kind != STATION_MENU.get(self.opened[0])):
            self.opened = None  # le menu ouvert par le moteur n'est plus à l'écran
        if not self.started and self.capabilities():
            check_state(self.config, state.reading)
            leftover = self.closable_menu(state)
            position = state.reading.position
            # Menu fermable resté ouvert (établi, four, inventaire, coffre) : lu sans exiger l'origine (position
            # inconnue sous F3 recouvert, ou joueur hors de l'origine). Seul ``close`` est offert, par le même
            # circuit de validation ; l'origine se vérifie sur une lecture neuve en vue de jeu, après la fermeture.
            # DP7 (clé facultative ``start_anywhere``) : toute position lue dans la zone (``check_state`` ci-dessus,
            # avec sa marge) vaut l'origine pour le démarrage ; l'origine reste le centre du rayon.
            off = (position is not None and math.dist(position, self.config.zone.origin) > ORIGIN_ERROR
                   and not start_anywhere(self.config))
            if (leftover or state.reading.screen == "coffre" and self.permits("close")) and (position is None or off):
                self._leftover_seen = True
                return state
            if state.reading.screen == "jeu" and off:
                if self._closing and self._leftover_seen:  # preuve de la fermeture : retour en vue de jeu, hors origine
                    return state
                raise NotAtOrigin("Le démarrage exige la vue de jeu à l’origine configurée.")
            if state.reading.screen not in ("jeu", "coffre") and not leftover or off:
                raise Uncertain("Le démarrage exige la vue de jeu à l’origine configurée.")
            if state.reading.screen == "jeu":  # coffre déjà ouvert : lecture rendue, démarrage après le retour en jeu
                self.started = True
        return state

    def recent(self, age=None):
        """``latest`` s'il est réutilisable comme lecture de départ : pris depuis moins de ``REUSE_AGE`` s, aucune
        exécution lancée depuis (aucune entrée possible entre la lecture et son usage), rien en attente, session
        démarrée. Sinon ``None`` : l'appelant relit. ``age`` : borne plus courte que ``REUSE_AGE``."""
        state = self.latest
        if (state is None or self.pending is not None or not self.started  # démarrage : contrôles de chaque lecture
                or self._latest_executions != self._executions
                or not 0 <= time.monotonic() - state.captured_at <= (REUSE_AGE if age is None else age)):
            return None
        return state

    def note_inputs(self):
        """Entrées émises hors de ``execute`` (lecture de l'inventaire par son menu…) : aucune lecture antérieure n'est
        plus réutilisée."""
        self._executions += 1

    def closable_menu(self, state):
        """Menu resté ouvert que le moteur peut fermer lui-même (Échap) : inventaire du joueur, établi ou four déclarés.
        Jamais la pause, le lit, le chat ni un écran inconnu. Le curseur n'est pas jugé ici : ``close`` l'exige prouvé
        vide à la planification, et l'exécuteur de buts refuse (``carried_stack``) sans entrée."""
        reading = state.reading
        declared = {"crafting": bool(self.config.crafting_tables), "furnace": bool(self.config.furnaces),
                    "inventory": True}.get(state.menu_kind, False)
        return bool(reading.screen == "autre" and declared and self.permits("close"))

    def state(self):
        return {"observation": self.observe().public(), "suspended": self.pending is not None}

    def confirm(self, before, action, *, recoil=False):
        after = self._observe_after(action, before)
        if after.tick <= before.tick or after.captured_at < before.captured_at:
            raise Uncertain("Aucune observation distincte après l’action.")
        verify_observed(self.config, before, after, action, recoil=recoil,
                        turned=getattr(self.backend, "break_turned", False) is True)
        if action.label == "place_block":
            proof = getattr(self.backend, "effect_proven", None)
            if proof is None:
                raise Uncertain("Le backend ne prouve pas l'effet de la pose.")
            proof(action, before, after)  # identifiant et quantité tenue : ``Uncertain`` si non prouvés
        elif action.label == "inspect_block":
            pass  # aucun effet à prouver : l'issue est rendue par la lecture réduite de l'exécution (champ ``inspect``)
        elif action.label in INTERNAL_RULES or action.label == "break_block":
            proof = getattr(self.backend, "effect_proven", None)
            if proof is None:
                raise Uncertain("Le backend ne prouve pas l'effet de cette capacité interne.")
            proof(action, before, after)  # ``Uncertain`` si le lot n'est pas prouvé par sa lecture complète
        return after.public()

    def _observe_after(self, action, before=None):
        """Lecture de confirmation. L'objet ramassé pendant l'appui change la main, dont la case peut être illisible un
        instant (essai en jeu 10.98) ; après un pas dans l'eau ou en bateau, un fond sombre passe derrière la barre
        (2026-12-24) ; après le feu, ce sont les flammes (2026-12-25). Dans ces cas, une lecture refusée **pour ce
        seul champ** (``empty_hands`` illisible ou masqué) est relue, au plus ``HANDS_RETRIES`` fois espacées de
        ``HANDS_RETRY_DELAY`` s, sans aucune entrée. Après toute action (essai 10.102), un refus portant **seulement**
        sur les champs du bloc visé (``TARGET_FIELDS`` illisibles ou masqués : une bulle recouvre la ligne) est relu de
        même, au plus ``TARGET_RETRIES`` fois espacées de ``TARGET_RETRY_DELAY`` s. Tout autre refus, ou le même
        après la dernière relecture, est rendu inchangé (``effect_unverified``). Dans l'eau, le corps monte et
        descend : un bloc visé incohérent avec la position est relu aussi."""
        hands = SWIM_ACTIONS | FIRE_ACTIONS | BOAT_ACTIONS | {"break_block"}
        allowed = TARGET_FIELDS | ({"empty_hands"} if action.label in hands else set())
        # Lecture complète déjà prise par le backend **après sa dernière entrée** (visée relue, cassage prouvé) : elle
        # est la lecture distincte de confirmation, sans nouvelle capture (récolte en 20 s, 2026-12-18).
        proof = getattr(self.backend, "proof_after", None)
        if callable(proof):
            try:
                state = proof()
                # Action sans entrée (objet déjà en main) : cette lecture peut être ``before`` lui-même, donc relire.
                if state is not None and (before is None or state.tick > before.tick):
                    return self._accept(state)
            except Stopped:
                raise
            except Uncertain:
                pass  # lecture déjà prise inutilisable : une lecture neuve, comme sans elle
        attempt = 0
        while True:
            try:
                return self.observe()
            except Uncertain as error:
                names = set(getattr(error, "names", None) or ())
                codes = ("unreadable", "masked", *(("inconsistent",) if action.label in SWIM_ACTIONS else ()))
                retry = names and names <= allowed and getattr(error, "code", None) in codes
                limit = TARGET_RETRIES if names & TARGET_FIELDS else HANDS_RETRIES
                if not retry or attempt >= limit:
                    raise
                guard = getattr(self.backend, "guard", None)
                if guard is not None:
                    guard()  # arrêt d'urgence ou perte du premier plan : jamais de relecture
                time.sleep(TARGET_RETRY_DELAY if names & TARGET_FIELDS else HANDS_RETRY_DELAY)
                attempt += 1

    def _track_opened(self, action):
        """Suit l'établi ou le four ouvert par le moteur : ``open`` confirmé, ``close`` confirmé."""
        if action.label == "open":
            kind = station_kind(self.config, action.target)
            self.opened = (kind, tuple(action.target)) if kind in ("crafting_table", "furnace") else None
        elif action.label == "close":
            self.opened = None

    def query(self, name):
        """Lecture interne sans entrée (``smelt_status``), même précondition que ``craft`` : four ouvert par le moteur.
        Rend le dictionnaire du backend, ou lève ``Uncertain`` (aucune lecture ne sert alors de preuve)."""
        if name not in INTERNAL_READS or not self.permits(name, internal=True):
            raise Uncertain("Lecture indisponible dans cette session.")
        if self.pending is not None:
            raise Uncertain("Réconcilier l’effet incertain avant toute lecture de cuisson.")
        self.backend.guard()
        state = self.observe()
        check_state(self.config, state.reading)
        if (state.reading.screen != "autre" or state.menu_kind != INTERNAL_MENU[name] or self.opened is None
                or self.opened[0] != "furnace"):
            raise Uncertain("Le four doit être ouvert par le moteur.")
        return self.backend.read_smelt_status()

    def propose(self, name, args, observation, *, before_execute=None, internal=False):
        self._closing = name == "close"
        if internal and self.pending is not None and self._sets_aside(name):
            # Priorité (B2) : un effet incertain n'empêche ni de fuir la lave ni de respirer : il attend de côté.
            self._fire_held.append((self.pending, self.pending_damage))
            self.pending = self.pending_damage = None
        try:
            result = self._propose(name, args, observation, before_execute=before_execute, internal=internal)
            if internal and name in FIRE_ACTIONS and (result.get("fire") or {}).get("cause") is not None:
                self._fire_passed = tuple(held for held, _ in self._fire_held)  # contact prouvé : le joueur a dû partir
            return result
        finally:
            self._closing = False
            if self.pending is None:
                self._leftover_seen = False
            self._restore_held()

    def _restore_held(self):
        """Le dernier effet incertain mis de côté (B2) redevient l'effet en attente, à réconcilier."""
        if self.pending is None and self._fire_held:
            self.pending, self.pending_damage = self._fire_held.pop()

    def _passed(self):
        """L'effet en attente a-t-il été laissé derrière lui par un joueur qui a fui un contact prouvé ?"""
        return any(self.pending is held for held in self._fire_passed)

    def _sets_aside(self, name):
        """``escape_fire`` passe devant tout effet incertain d'une autre action ; respirer, devant celui de la fuite et
        ceux qu'elle a laissés."""
        label = self.pending[1].label
        if name in FIRE_ACTIONS:
            return label not in FIRE_ACTIONS
        return name in FIRE_BREATHES - {label} and (label in FIRE_ACTIONS or self._passed())

    def _settle_passed(self):
        """Clôt un effet laissé par la fuite et que sa preuve ordinaire ne peut plus établir, le joueur étant parti :
        lecture distincte en vue de jeu, issue ``failed``, effet ``unknown``, jamais une réussite. ``None`` : rien n'est
        clos (lecture refusée, effet d'inventaire de ``FIRE_KEEPS``)."""
        before, action = self.pending
        if not self._passed() or action.label in FIRE_KEEPS:
            return None
        try:
            after = self.observe()
            check_state(self.config, afloat(after.reading))
        except (ValueError, RuntimeError, OSError):
            return None
        if after.reading.screen != "jeu" or after.tick <= before.tick:
            return None
        self.pending = self.pending_damage = None
        self._leftover_seen = False
        self._restore_held()
        return {"status": "failed", "code": "action_failed", "effect": "unknown", "observation": after.public(),
                "reason": f"left_by_fire : le joueur a dû fuir la lave ou le feu ; l'effet de {action.label} n'est pas "
                          "établi, relire la cible avant toute reprise."}

    def _settle_walk(self):
        """Clôt une marche dont l'arrivée n'est pas prouvée, ou un balayage pendant lequel le joueur a bougé (poussé,
        dans l'eau ; vu en jeu) : leur seul effet est la place du joueur, relue ici, immobile
        en vue de jeu, dans la zone et sans dégât. Issue ``failed``, jamais une réussite : l'appelant repart de la
        place lue. Vu en jeu : un tronçon fini à 0,6 bloc du but bloquait toute la suite. ``None`` : rien n'est clos
        (lecture refusée, passage sur la lave)."""
        before, action = self.pending
        if action.label not in ("walk_segment", "step_segment", "scan_area") or action.kind == "edge" \
                or self.pending_damage is not None:
            return None
        try:
            after = self.observe()
            check_state(self.config, after.reading)
        except (ValueError, RuntimeError, OSError):
            return None
        reading, levels = after.reading, [before.reading.position[1]]
        if action.label == "step_segment":
            levels.append(action.target[1])
        if (reading.screen != "jeu" or after.tick <= before.tick or reading.stationary is not True
                or reading.position is None or self._damage_taken() is not None
                or action.label != "scan_area"
                and min(abs(reading.position[1] - level) for level in levels) > 0.1):  # chute : jamais close ici
            return None
        self.pending = None
        self._leftover_seen = False
        return {"status": "failed", "code": "action_failed", "effect": "known", "observation": after.public(),
                "reason": ("moved : le joueur a bougé pendant le balayage ; repartir de la place lue."
                           if action.label == "scan_area" else
                           f"end_missed : {action.label} n'a pas fini à l'arrivée ; repartir de la place lue.")}

    def _damage_taken(self):
        """Baisse de santé lue entre la lecture qui précède l'action (``pending``) et celle qui la confirme
        (``latest``), constantes connues des deux côtés (S6), ou ``None``."""
        if self.pending is None or self.latest is None:
            return None
        return damage_between(self.pending[0], self.latest)

    def _propose(self, name, args, observation, *, before_execute=None, internal=False):
        self.last_damage = None

        def authorize():
            if self.pending is not None:
                raise Uncertain("Réconcilier l’effet incertain avant toute autre action.")
            if not isinstance(name, str) or not self.permits(name, internal=internal):
                raise Uncertain("Capacité indisponible dans cette session.")
            self.backend.guard()
            if (not isinstance(observation, Observation)
                    or observation != self.latest
                    or not 0 <= time.monotonic() - observation.captured_at <= MAX_AGE):
                raise Uncertain("Une lecture récente de la session est nécessaire.")
            # Pas interne d'une sous-mission (jamais le protocole) : une lecture neuve (``recent``) sert de lecture de
            # départ sans relecture identique. Une proposition externe est toujours relue.
            before = observation if internal and self.recent() is observation else self.observe()
            if not self.started and self._leftover_seen and name != "close":
                raise Uncertain("Avant le démarrage, hors de l’origine ou sans position lue, "
                                "seule la fermeture du menu est permise.")
            if not same_evidence(observation, before):
                raise Uncertain("L’état a changé depuis la proposition.")
            alert = getattr(self.backend, "fire_alert", None)
            cause = alert(before, name) if callable(alert) and name not in FIRE_ACTIONS else None
            douses = getattr(self.backend, "fire_douses", None)  # seau d'eau versé aux pieds, sans eau connue (C2)
            if isinstance(cause, str) and not (callable(douses) and douses(before, name, args)):
                raise Uncertain(f"fire_first : contact prouvé avec {'la lave' if cause == 'lava' else 'le feu'} ; "
                                "escape_fire passe avant toute autre action.")
            afloat_fight = getattr(self.backend, "fights_in_water", None) if name == "fight_entity" else None
            action = plan_observed(self.config, before, name, parameters(name, args, internal), self.opened,
                                   breaking=getattr(self.backend, "breaking", None),
                                   block_tags=getattr(self.backend, "block_tags", None),
                                   reach=getattr(getattr(self.backend, "break_limits", None), "reach", None),
                                   water_fight=callable(afloat_fight) and afloat_fight(before) is True)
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
                if not internal or self.recent() is not before:  # relecture, même preuve exigée
                    fresh = self.observe()
                    if not same_evidence(before, fresh):
                        raise Uncertain("L’état a changé pendant l’enregistrement de la proposition.")
                    before = fresh  # même preuve, lecture plus récente : c’est elle dont l’âge borne l’envoi
            if time.monotonic() - before.captured_at > MAX_AGE:
                raise Uncertain("La lecture a expiré avant l’envoi.")
            return before, action

        refusals, ran = [], []

        def execute(prepared):
            before, action = prepared
            self.pending = prepared
            self.pending_damage = None
            self._proposed = action
            self._executions += 1
            ran.append(action)
            try:
                self.backend.execute(action, before)
            except Exception as error:
                # Rien n'a été émis, ou l'absence d'effet est prouvée (``effect_absent``, QP3 : pose sans effet) : ni
                # incertitude ni état en attente ; l'échec est rendu à l'agent local, qui peut réessayer.
                if refused_before_input(error) or getattr(error, "effect_absent", False):
                    self.pending = None
                    refusals.append(error)
                raise

        def finish(result):
            """Champ additif ``break`` (résultat détaillé de ``break_block``, lot « ramasser ») : seulement quand
            l'appui a été tenté et que le backend rend un compte rendu ; réponse inchangée sinon."""
            report = getattr(self.backend, "break_report", None)
            if ran and ran[0].label == "break_block" and report is not None and (found := report()) is not None:
                result = with_break(result, found)
            placed = getattr(self.backend, "place_report", None)
            if ran and ran[0].label == "place_block" and placed is not None and (found := placed()) is not None:
                result = {**result, "place": found}  # champ additif : compte rendu de la pose (posée ou échec prouvé)
            inspected = getattr(self.backend, "inspect_report", None)
            if ran and ran[0].label == "inspect_block" and inspected is not None and (found := inspected()) is not None:
                result = {**result, "inspect": found}  # champ additif : issue de la revérification (B7)
            if ran and ran[0].label in SWIM_ACTIONS:
                result = with_swim(result, self.backend)
            if ran and ran[0].label in BOAT_ACTIONS:
                result = with_boat(result, self.backend)
            if ran and ran[0].label in BUCKET_ACTIONS:
                result = with_bucket(result, self.backend)
            if ran and ran[0].label in FIRE_ACTIONS:
                result = with_fire(result, self.backend)
            if ran and ran[0].label == "fish_once":
                result = with_fish(result, self.backend)
            if ran and ran[0].label in POTION_ACTIONS:
                result = with_potion(result, self.backend)
            for label, key in SURVIVAL_REPORTS:  # comptes rendus additifs (survie)
                survived = getattr(self.backend, f"{key}_report", None)
                if ran and ran[0].label == label and survived is not None and (found := survived()) is not None:
                    result = {**result, key: found}
            return result

        outcome = transact(authorize, execute, lambda prepared, _: self.confirm(*prepared))
        if outcome.status == "confirmed":
            # Combat enchaîné (lot C) : les coups reçus sont attendus et rendus dans le champ « fight » ; le combat
            # terminé ne laisse rien en attente. Fuir la lave (B2) : de même, champ « fire ».
            damage = (None if ran and (ran[0].label == "fight_entity" or ran[0].label in FIRE_ACTIONS)
                      else self._damage_taken())
            if damage is not None:
                # S6 : un dégât pendant l'action rend l'effet incertain ; il reste en attente et ``reconcile`` le
                # prouve par relecture seule (sans regarder la santé). Jamais de renvoi.
                self.last_damage = self.pending_damage = damage
                drop = f"{damage['health_before']} -> {damage['health_after']} points"
                return finish({"status": "uncertain", "code": "effect_unverified", "damage": damage,
                               "reason": f"damage_taken : santé lue en baisse pendant l'action ({drop}) ; effet à "
                                         "réconcilier, aucun renvoi."})
            self.pending = None
            if self._proposed is not None:
                self._track_opened(self._proposed)
            return finish({"status": "confirmed", "observation": outcome.value})
        if isinstance(outcome.error, KeyboardInterrupt):
            raise outcome.error
        # ``focus_lost`` (ajout v1, 2026-12-15) : refus avant toute entrée dû à la perte du premier plan. Un effet
        # possiblement produit reste ``effect_unverified`` (jamais requalifié en simple refus).
        focus_lost = getattr(outcome.error, "code", None) == "focus_lost"
        if outcome.status == "uncertain" and any(outcome.error is error for error in refusals):
            if getattr(outcome.error, "effect_absent", False):
                # Absence d'effet prouvée (pose sans effet, QP3) : même échec que le bloc intact, rendu d'abord à
                # l'agent local (``ManagedSession.delegate_steps``) ; rien n'est en attente.
                return finish({"status": "failed", "code": "action_failed", "reason": str(outcome.error)})
            refused = {"status": "refused", "reason": str(outcome.error),
                       "code": "stopped" if isinstance(outcome.error, Stopped) else
                       "focus_lost" if focus_lost else "precondition"}
            if isinstance(getattr(outcome.error, "hotbar", None), dict):  # refus structuré (QB2), additif
                refused["hotbar"] = outcome.error.hotbar
            detail = getattr(outcome.error, "code", None)
            if isinstance(detail, str) and detail and refused["code"] == "precondition":
                # Ajout v1 (2026-12-18) : motif précis du refus (``no_support``, ``out_of_reach``…), ``code`` inchangé.
                refused["detail_code"] = detail
            if ran[0].label in BOAT_ACTIONS:
                return with_boat(refused, self.backend)
            if ran[0].label in BUCKET_ACTIONS:
                return with_bucket(refused, self.backend)
            if ran[0].label in FIRE_ACTIONS:
                return with_fire(refused, self.backend)
            if ran[0].label in POTION_ACTIONS:
                return with_potion(refused, self.backend)
            return with_swim(refused, self.backend) if ran[0].label in SWIM_ACTIONS else refused
        result = {"status": outcome.status, "reason": str(outcome.error),
                  "code": "stopped" if isinstance(outcome.error, Stopped) else
                  "effect_unverified" if outcome.status == "uncertain" else
                  "focus_lost" if focus_lost else "precondition"}
        if self.pending is not None and outcome.status == "uncertain":
            # Lot C : effet incertain et santé lue en baisse (un coup reçu a pu déplacer le joueur) : champ additif
            # ``damage`` (S6) et tolérance au recul en réconciliation. Le combat enchaîné rend ses coups reçus à part.
            damage = None if ran and ran[0].label == "fight_entity" else self._damage_taken()
            if damage is not None:
                self.last_damage = self.pending_damage = damage
                result["damage"] = damage
        return finish(result)

    def reconcile(self):
        if self.pending is None:
            return {"status": "refused", "reason": "Aucun effet en attente."}
        try:
            prepare = getattr(self.backend, "before_reconcile", None)
            if prepare is not None:  # lecture et stationnement du pointeur seulement : jamais de renvoi
                prepare()
            self._closing = self.pending[1].label == "close"
            observation = self.confirm(*self.pending, recoil=self.pending_damage is not None)
        except (ValueError, RuntimeError, OSError) as exc:
            return self._settle_passed() or self._settle_walk() or {"status": "uncertain", "reason": str(exc)}
        finally:
            self._closing = False
        _, action = self.pending
        self.pending = self.pending_damage = None
        self._leftover_seen = False
        self._track_opened(action)
        released = getattr(self.backend, "after_reconcile", None)
        # la preuve des deux inventaires libère aussi l'attente propre au backend ; fuir le feu ne prouve rien d'eux
        if released is not None and action.label not in FIRE_ACTIONS:
            released()
        result = {"status": "confirmed", "observation": observation}
        report = getattr(self.backend, "break_report", None)
        if action.label == "break_block" and report is not None and (found := report()) is not None:
            result = with_break(result, found)  # champ additif : résultat du cassage réconcilié par relecture
        if action.label in SWIM_ACTIONS:
            result = with_swim(result, self.backend)
        if action.label in BOAT_ACTIONS:
            result = with_boat(result, self.backend)
        if action.label in BUCKET_ACTIONS:
            result = with_bucket(result, self.backend)
        if action.label in FIRE_ACTIONS:
            result = with_fire(result, self.backend)
        if action.label == "fish_once":
            result = with_fish(result, self.backend)
        if action.label in POTION_ACTIONS:
            result = with_potion(result, self.backend)
        self._restore_held()
        for label, key in SURVIVAL_REPORTS:  # comptes rendus additifs (survie)
            survived = getattr(self.backend, f"{key}_report", None)
            if action.label == label and survived is not None and (found := survived()) is not None:
                result = {**result, key: found}
        return result
