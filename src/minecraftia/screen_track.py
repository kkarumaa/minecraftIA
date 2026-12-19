"""Lecture réduite de F3 pour suivre un mouvement (lot N1 du déplacement, docs/deplacement.md).

Une lecture complète (``read_screen``) lit deux trames entières, l'interface et toutes les lignes de F3 : 0,157 s en
jeu à 2752×1104 (mesure N0, 10.85), trop lent pour surveiller une marche. La lecture réduite ne lit qu'une **bande**
horizontale de la trame, celle des lignes utiles de F3 : position (``XYZ`` recoupé par ``Block``), orientation
(``Facing``), bloc visé (``Targeted Block``) et son identifiant (ligne suivante).

- ``track_layout`` déduit la bande d'une lecture complète de F3 (lignes reconnues et leur rang) ; une ligne absente
  du bloc visé laisse la bande sans bloc visé (suivi de la position seulement).
- ``read_track`` lit la bande capturée avec le **même** lecteur de lignes et les **mêmes** recoupements que la lecture
  complète (``scan_f3``, ``assemble_f3`` : XYZ contre Block, lacet contre direction, bloc visé contre le rayon du
  regard). Rien n'est deviné : une ligne sortie de la bande, recouverte ou illisible rend le champ inconnu, et la
  lecture n'est pas ``usable`` ; l'appelant refait alors une lecture complète.
- L'absence de la ligne du bloc visé dans la bande ne prouve jamais « rien n'est visé » (la zone au-dessus n'est pas
  lue) : le bloc visé est alors inconnu.
- L'identifiant brut du bloc visé (``minecraft:stone_slab``…) est rendu tel quel pour la carte du terrain ; le type du
  moteur (``chest``, ``bed``…) reste celui de ``F3Format.block_type``.
- Sur demande (``track_layout(..., target_state=True)``, pose contre un appui de forme partielle, QP2b), la bande
  comprend aussi les lignes de propriétés d'état du bloc visé repérées à l'étalonnage et la ligne qui les suit :
  ``target_state`` n'est validé que si le même nombre de propriétés est relu et que leur fin est établie (ligne de tag,
  ou rangée vide sans aucune cellule illisible de cette colonne). Par défaut, rien ne change (``target_state`` non lu).

Le module est pur (aucune capture, aucune entrée) et n'importe jamais ``runtime/``.
"""

from dataclasses import dataclass, replace

import numpy as np

from .screen_contracts import Rect, frame_ok
from .screen_f3 import (
    DEFAULT_CHECKS,
    DEFAULT_FORMAT,
    DEFAULT_GEOMETRY,
    LINE_CONFIDENCE,
    MAX_STATE_ROWS,
    TOAST_MIN_RUN,
    TOAST_WIDTH,
    F3Checks,
    F3Format,
    F3Geometry,
    TargetRow,
    _plan_row,
    _Scan,
    assemble_f3,
    f3_reader,
    find_target_row,
    scan_f3,
    target_state_lines,
)
from .screen_observation import NOT_READ, Field, Problem, Quality, Source
from .state import Uncertain

POSITION_KEYS = ("xyz", "block", "facing")
TRACK_FIELDS = ("position", "yaw", "pitch", "target_block", "target_id")


@dataclass(frozen=True)
class TrackLayout:
    """Bande de F3 à capturer, en pixels de la trame : rangs ``first_slot`` à ``last_slot`` inclus (lignes de F3
    comptées depuis la première), pour une fenêtre ``size`` à l'échelle ``scale``. ``target_slot`` : rang de la ligne
    du bloc visé dans la colonne de droite (``None`` : pas de bloc visé lors de l'étalonnage)."""

    size: tuple
    scale: int
    first_slot: int
    last_slot: int
    target_slot: int | None
    geometry: F3Geometry = DEFAULT_GEOMETRY
    cells: tuple = ()  # (côté, rang) des seules lignes lues ; vide : toutes les lignes de la bande, deux colonnes
    # Lignes de propriétés du bloc visé repérées à l'étalonnage (QP2b), lues avec la ligne suivante ; ``None`` : non
    # lues.
    state_rows: int | None = None
    target_row: TargetRow | None = None  # rangée du bloc visé et son ancre (preuve que plus rien n'est visé)

    def __post_init__(self):
        width, height = self.size
        if (type(self.scale) is not int or self.scale < 1 or not 0 <= self.first_slot <= self.last_slot
                or self.state_rows is not None and (
                    type(self.state_rows) is not int or not 0 <= self.state_rows <= MAX_STATE_ROWS
                    or self.target_slot is None or self.target_slot + 2 + self.state_rows > self.last_slot)
                or self.target_slot is not None and not self.first_slot <= self.target_slot < self.last_slot
                or self.band[0] < 0 or self.band[0] + self.band[1] > height or width < 1
                or any(side not in ("left", "right") or not self.first_slot <= slot <= self.last_slot
                       for side, slot in self.cells)):
            raise Uncertain("Bande de lecture réduite invalide.")

    @property
    def rows(self):
        return self.last_slot - self.first_slot + 1

    @property
    def band(self):
        """``(haut, hauteur)`` en pixels : un pixel d'interface au-dessus de la première ligne, jusqu'au bas de la
        dernière cellule de ligne."""
        geometry, scale = self.geometry, self.scale
        top = (geometry.first_line_y + self.first_slot * geometry.pitch - 1) * scale
        return top, (self.rows * geometry.pitch + 1) * scale

    def band_geometry(self):
        """Géométrie de lecture de la bande seule : première ligne à un pixel d'interface du haut."""
        return replace(self.geometry, first_line_y=1, max_lines=self.rows)


def track_layout(texts, size, scale, *, fmt: F3Format = DEFAULT_FORMAT, geometry: F3Geometry = DEFAULT_GEOMETRY,
                 target_state=False, lead=False):
    """Bande déduite des lignes d'une lecture complète (``texts`` : ``{(côté, rang): texte}`` de ``scan_f3``).

    Exige ``XYZ``, ``Block`` et ``Facing``, chacun une seule fois dans la colonne de position. La ligne du bloc visé
    (et la suivante, son identifiant) s'y ajoute quand elle est présente. ``Uncertain`` sinon : sans ces lignes, aucun
    suivi n'est possible (F3 fermé, ``reducedDebugInfo``, format inconnu). ``target_state`` : ajoute les lignes de
    propriétés consécutives qui suivent l'identifiant (au plus ``MAX_STATE_ROWS``) et la ligne d'après (fin de la liste)
    ; si la bande ainsi agrandie sort de la fenêtre, elle reste sans propriétés (``state_rows`` ``None``)."""
    found = {}
    for (side, slot), text in texts.items():
        classified = fmt.classify(text)
        if classified:
            found.setdefault(classified[0], []).append((side, slot))
    slots, cells = [], []
    for key in POSITION_KEYS:
        entries = found.get(key, [])
        if len(entries) != 1 or fmt.position_side != "any" and entries[0][0] != fmt.position_side:
            raise Uncertain(f"Lecture réduite impossible : ligne {key} de F3 absente, en double ou mal placée.")
        slots.append(entries[0][1])
        cells.append(entries[0])
    target_slot = None
    entries = found.get("target", [])
    if len(entries) == 1 and (fmt.target_side == "any" or entries[0][0] == fmt.target_side):
        target_slot = entries[0][1]
        slots += [target_slot, target_slot + 1]
        cells += [(entries[0][0], target_slot), (entries[0][0], target_slot + 1)]
    elif len(entries) > 1:
        raise Uncertain("Lecture réduite impossible : ligne du bloc visé en double.")
    if lead and target_slot is not None:
        slots.append(target_slot + 2)
        cells.append((entries[0][0], target_slot + 2))
    row = None if target_slot is None else find_target_row(texts, size, scale, fmt)
    if row is not None:
        slots.append(row.anchor_slot)  # capturée avec la bande, lue seulement quand la ligne du bloc visé manque
    plain = TrackLayout(tuple(size), scale, min(slots), max(slots), target_slot, geometry, tuple(sorted(set(cells))),
                        target_row=row)
    if not target_state or target_slot is None:
        return plain
    side, rows = entries[0][0], 0
    while rows < MAX_STATE_ROWS and fmt.target_property.fullmatch(texts.get((side, target_slot + 2 + rows)) or ""):
        rows += 1
    extra = [(side, target_slot + 2 + row) for row in range(rows + 1)]  # propriétés et ligne qui les suit
    try:
        return TrackLayout(tuple(size), scale, min(slots), max(slots + [slot for _, slot in extra]), target_slot,
                           geometry, tuple(sorted(set(cells + extra))), rows, row)
    except Uncertain:
        return plain  # bande trop haute pour la fenêtre : propriétés non lues, jamais devinées


@dataclass(frozen=True)
class TrackReading:
    """Lecture réduite d'une bande : champs de F3 validés ou inconnus, jamais devinés."""

    position: Field
    yaw: Field
    pitch: Field
    target_block: Field
    target_type: Field
    target_id: Field
    captured_at: float | None
    seq: int | None
    problems: tuple = ()
    target_state: Field = NOT_READ  # propriétés du bloc visé (QP2b, interne ; absent de ``to_dict``)
    # Prouvé que plus rien n'est visé (``_nothing_targeted``) ; ``target_block`` reste inconnu pour les autres usages.
    nothing_targeted: bool = False
    # Texte de la ligne qui suit l'identifiant (première propriété, ``distance: 7`` d'une feuille), si elle est lue.
    lead: str | None = None

    @property
    def usable(self):
        """Position et orientation validées : la lecture peut surveiller un mouvement."""
        return self.position.ok and self.yaw.ok and self.pitch.ok

    def to_dict(self):
        """Forme journalisable (sans texte brut des lignes)."""
        def value(f):
            return f.value if f.ok else None
        return {"position": value(self.position), "yaw": value(self.yaw), "pitch": value(self.pitch),
                "target_block": value(self.target_block), "target_id": value(self.target_id),
                "usable": self.usable, "problems": [p.code for p in self.problems]}


def _unknown_reading(captured_at, seq, quality, evidence, code=None):
    unknown = Field.unknown(quality, captured_at, evidence)
    problem = Problem(code or quality.value, "track", evidence)
    return TrackReading(unknown, unknown, unknown, unknown, unknown, unknown, captured_at, seq, (problem,))


def _scan_band(frame, reader, layout, captured_at):
    scan = scan_f3(frame, reader, layout.band_geometry(), captured_at)
    # Rangs de la bande -> rangs de F3 ; la zone au-dessus de la bande n'est pas lue : aucune absence n'est prouvée.
    scan.texts = {(side, slot + layout.first_slot): text for (side, slot), text in scan.texts.items()}
    scan.layout, scan.toasts = None, ()
    return scan


def _scan_cells(frame, reader, layout, captured_at):
    """Comme ``scan_f3``, mais seulement les cellules ``layout.cells`` : même découpage des colonnes par rangée
    (``_plan_row``), une rangée dont les deux lignes se touchent reste illisible."""
    scale, height = reader.scale, reader.line_height
    geometry = layout.band_geometry()
    cols = frame.width // scale
    mid = int(frame.width * geometry.split) // scale
    gap = reader.word_gap if geometry.gap is None else geometry.gap
    scan = _Scan()
    wanted = {}
    for side, slot in layout.cells:
        wanted.setdefault(slot, set()).add(side)
    for slot, sides in sorted(wanted.items()):
        top = (geometry.first_line_y + (slot - layout.first_slot) * geometry.pitch) * scale
        ink = reader.ink_columns(frame, Rect(0, top, cols * scale, height)) if gap > 0 else None
        bands, overlap = _plan_row(ink, cols, mid, gap)
        if overlap:
            for side in sides:
                scan.unreadable[side] += 1
                scan.unreadable_slots.add((side, slot))
                scan.lines += 1
            continue
        for side, x0, x1 in bands:
            if side not in sides or x1 - x0 < 1:
                continue
            result = reader.read_aligned(frame, Rect(x0 * scale, top, (x1 - x0) * scale, height),
                                         captured_at=captured_at)
            if result.ok:
                scan.texts[(side, slot)] = result.value
                scan.lines += 1
            elif result.quality is Quality.UNREADABLE:
                scan.unreadable[side] += 1
                scan.unreadable_slots.add((side, slot))
                scan.lines += 1
    return scan


def read_track(frame, layout: TrackLayout, profile, *, captured_at, font, style, fmt: F3Format = DEFAULT_FORMAT,
               checks: F3Checks = DEFAULT_CHECKS, seq=None, reader=None) -> TrackReading:
    """Lit la bande ``frame`` (largeur de la fenêtre, hauteur ``layout.band[1]``). ``reader`` : lecteur de glyphes
    déjà construit pour l'échelle (réutilisé d'une lecture à l'autre), sinon construit ici."""
    width, height = layout.size
    if not frame_ok(frame) or (frame.width, frame.height) != (width, layout.band[1]):
        return _unknown_reading(captured_at, seq, Quality.UNREADABLE, "bande de trame invalide ou de taille inattendue")
    if (not profile.gui_scale.ok or profile.gui_scale.value != layout.scale
            or tuple(profile.resolution) != tuple(layout.size)):
        return _unknown_reading(captured_at, seq, Quality.INCONSISTENT,
                                "échelle ou taille de fenêtre différente de l'étalonnage", "layout_changed")
    reader = reader or f3_reader(font, layout.scale, style=style)
    scan = _scan_cells(frame, reader, layout, captured_at) if layout.cells else _scan_band(frame, reader, layout,
                                                                                            captured_at)
    f3 = assemble_f3(scan, None, profile, captured_at, seq, fmt, checks)
    problems = tuple(p for p in f3.problems if p.field not in ("dimension", "version", "f3"))
    target_block, target_type, target_id = f3.target_block, f3.target_type, NOT_READ
    if not target_block.ok and target_block.quality is Quality.INCONSISTENT:
        # Ligne lue mais contredite par le rayon du regard : la qualité d'origine est gardée.
        target_id = Field.unknown(Quality.INCONSISTENT, captured_at, target_block.evidence)
    elif layout.target_slot is None or not target_block.ok or target_block.value is None:
        evidence = "bloc visé hors de la bande de lecture réduite"
        target_block = target_type = target_id = Field.unknown(Quality.UNREADABLE, captured_at, evidence)
    lead = None
    target_state = NOT_READ if layout.state_rows is None else Field.unknown(
        Quality.UNREADABLE, captured_at, "identifiant du bloc visé non lu")
    if target_block.ok and target_block.value is not None and layout.target_slot is not None:
        side = "right" if fmt.target_side == "any" else fmt.target_side
        slot = next((s for (c, s), t in scan.texts.items() if c == side and fmt.target.fullmatch(t)), None)
        following = scan.texts.get((side, slot + 1)) if slot is not None else None
        match = fmt.target_id.fullmatch(following) if following else None
        if match:
            target_id = Field.valid(match["id"], Source.SCREEN, LINE_CONFIDENCE, captured_at,
                                    "identifiant du bloc visé (lecture réduite)")
            lead = scan.texts.get((side, slot + 2))
            if layout.state_rows is not None:
                target_state = _band_state(scan, fmt, side, slot + 1, layout.state_rows, captured_at)
        else:
            target_id = Field.unknown(Quality.UNREADABLE, captured_at, "identifiant du bloc visé illisible")
    if not (f3.position.ok and f3.yaw.ok and f3.pitch.ok):
        # Ligne sortie de la bande (F3 a changé de disposition), recouverte ou illisible : nouvel étalonnage requis.
        problems += (Problem("layout_changed", "track", "position ou orientation absente de la bande"),)
    return TrackReading(f3.position, f3.yaw, f3.pitch, target_block, target_type, target_id, captured_at, seq,
                        problems, target_state, lead=lead, nothing_targeted=f3.position.ok and f3.yaw.ok and f3.pitch.ok
                        and not f3.target_block.ok and _nothing_targeted(frame, reader, layout, scan, captured_at))


def _nothing_targeted(frame, reader, layout, scan, captured_at):
    """La ligne du bloc visé, lue à l'étalonnage, a disparu : ancre relue identique à son rang, rangée de la ligne et
    rangée suivante vides et lisibles, et aucun trait noir de bulle sur ces rangées (un toast a un pourtour noir pur :
    une colonne noire sur toute la hauteur d'une rangée, ou une rangée noire). Un fond noir laisse « inconnu »."""
    row = layout.target_row
    if row is None or not layout.cells or any(
            (row.side, slot) in scan.texts or (row.side, slot) in scan.unreadable_slots
            for slot in (row.slot, row.slot + 1)):
        return False
    geometry, scale = layout.band_geometry(), layout.scale
    pixels = np.frombuffer(frame.rgb, dtype=np.uint8).reshape(frame.height, frame.width, 3)
    left = max(0, frame.width - TOAST_WIDTH * scale)
    for slot in (row.slot, row.slot + 1):
        top = (geometry.first_line_y + (slot - layout.first_slot) * geometry.pitch) * scale
        black = ~pixels[top:top + geometry.pitch * scale, left:].any(axis=2)
        if not black.size or black.all(axis=0).any() or (black.sum(axis=1) >= TOAST_MIN_RUN * scale).any():
            return False
    anchor = _scan_cells(frame, reader, replace(layout, cells=((row.side, row.anchor_slot),)), captured_at)
    return anchor.texts.get((row.side, row.anchor_slot)) == row.anchor_text


def _band_state(scan, fmt, side, id_slot, rows, captured_at):
    """Propriétés relues dans la bande : exactement ``rows`` lignes, puis une ligne de tag ou une rangée vide (aucune
    cellule de cette colonne illisible : seules les cellules demandées sont lues, une rangée vide n'est donc pas une
    ligne perdue)."""
    found, why = target_state_lines(scan.texts, fmt, side, id_slot, rows=rows,
                                    end_blank_ok=scan.unreadable[side] == 0)
    if found is None:
        return Field.unknown(Quality.UNREADABLE, captured_at, why)
    return Field.valid(found, Source.SCREEN, LINE_CONFIDENCE, captured_at, "propriétés du bloc visé (lecture réduite)")
