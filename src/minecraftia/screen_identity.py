"""Composition des sources d'identité des objets et clé d'identité (lot ID2, sections 5.1, 6.2 et 6.3 de
docs/identification-objets.md).

Module pur (numpy via ``screen_templates``, aucun import de ``runtime/``). Il compose, pour une case occupée :

1. **S4**, l'empreinte apprise (``FingerprintIconReader``, calibration locale) ;
2. **S1**, les gabarits calculés depuis les ressources du client (``TemplateIconReader``) ;
3. sinon **inconnu**.

Le désaccord et le recoupement sont ceux de ``TemplateIconReader(learned=...)`` : S1 et S4 qui divergent rendent la
case illisible (``identity_conflict``), qui concordent donnent la confiance 1,0, S4 seule garde sa propre lecture, S1
seule donne 0,9 ; plusieurs candidats S1 sont ``identity_ambiguous``. Sans gabarits, le lecteur se comporte
exactement comme le ``FingerprintIconReader`` seul.

``identity_key`` est la clé d'identité d'un client pour le cache des gabarits (décision I7) : version, chargeur, packs
et échelle effective, **sans résolution ni langue** (``ClientProfile.fingerprint``, clé des calibrations, inchangée).
"""

import hashlib
import json

from .screen_contracts import FrameLike, Rect
from .screen_gauges import GaugeSet
from .screen_icons import (
    EMPTY_CONFIDENCE,
    ICON_CONFIDENCE,
    NO_DRAWING,
    UNKNOWN_DRAWING,
    IconGeometry,
    fingerprint_icon,
)
from .screen_observation import Field, Quality, Source
from .screen_templates import (
    DEFAULT_TOLERANCE,
    SilhouetteSet,
    TemplateIconReader,
    TemplateSet,
    matches_silhouette,
)
from .state import Uncertain

IDENTITY_KEY_VERSION = 1
CONFIRM_MODES = ("never", "ambiguous", "mutating")


def needs_tooltip_confirmation(item: Field, mode: str) -> bool:
    """Vrai si l'identité ``item`` (champ de la case source d'une action qui déplace) doit être confirmée par
    l'infobulle avant le clic (lot ID4, I4). Inconnu ou invalide : ``mode`` inconnu confirme (fermé).

    - ``never`` : jamais ;
    - ``mutating`` (défaut) : toute identité qui ne repose **pas** sur une empreinte apprise par survol ni sur un
      recoupement, c'est-à-dire une identification par gabarits (S1) seule (confiance < ``ICON_CONFIDENCE``) ;
    - ``ambiguous`` : seulement quand plusieurs gabarits correspondaient à la case (``Field.candidates``), que S1 ait
      ensuite été départagé par l'empreinte apprise ou non.

    Une pile anonyme (objet inconnu) n'a rien à confirmer : ``False``."""
    if mode == "never":
        return False
    if not isinstance(item, Field) or not item.ok or item.value is None:
        return False
    if mode == "ambiguous":
        return item.candidates is not None and len(item.candidates) > 1
    if mode == "mutating":
        return item.confidence < ICON_CONFIDENCE
    return True


def identity_key(profile) -> str:
    """Clé d'identité (16 hexadécimaux) d'un ``ClientProfile`` : ne dépend que de ce qui change l'apparence des
    icônes (version, chargeur, packs, échelle effective). Une valeur inconnue y entre comme telle, sans se confondre
    avec une valeur."""
    parts = [profile.version, profile.loader, profile.resource_packs, profile.gui_scale]
    payload = {"v": IDENTITY_KEY_VERSION, "parts": [[p.quality.value, _plain(p.value)] for p in parts]}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _plain(value):
    return list(value) if isinstance(value, tuple) else value


class CompositeIconReader:
    """``IconReader`` composite S4 -> S1 -> inconnu pour une géométrie d'icône donnée.

    ``learned`` : ``FingerprintIconReader`` de la calibration locale (facultatif). ``templates`` : ``TemplateSet``
    (facultatif, vide = sans effet). Sans l'un ni l'autre, toute icône est inconnue. ``rect`` : l'icône
    (``geometry.icon_px`` de côté), comme pour les deux lecteurs composés.
    """

    def __init__(self, geometry, *, learned=None, templates=None, tolerance=DEFAULT_TOLERANCE, silhouettes=None,
                 gauges=None):
        if not isinstance(geometry, IconGeometry):
            raise Uncertain("Lecteur composite : géométrie d'icône invalide.")
        if learned is not None and (not hasattr(learned, "identify")
                                    or getattr(learned, "geometry", geometry) != geometry):
            raise Uncertain("Lecteur composite : lecteur d'empreintes invalide ou d'une autre géométrie.")
        if templates is not None and not isinstance(templates, TemplateSet):
            raise Uncertain("Lecteur composite : gabarits invalides.")
        if silhouettes is not None and not isinstance(silhouettes, SilhouetteSet):
            raise Uncertain("Lecteur composite : silhouettes invalides.")
        if gauges is not None and not isinstance(gauges, GaugeSet):
            raise Uncertain("Lecteur composite : jauges invalides.")
        self.geometry, self.learned, self.templates, self.tolerance = geometry, learned, templates, tolerance
        self.silhouettes = silhouettes if silhouettes is not None and len(silhouettes) else None
        # Sprites de la flèche et de la flamme du four (E8.3) : lus par ``screen_menus`` pour la progression du four.
        self.gauges = gauges if gauges is not None and len(gauges) else None
        self._template_reader = (TemplateIconReader(templates, geometry, tolerance=tolerance, learned=learned)
                                 if templates is not None and len(templates) else None)

    @property
    def sources(self):
        """Sources actives, de la plus prioritaire à la moins prioritaire : ``learned`` (S4), ``templates`` (S1)."""
        return tuple(name for name, active in (("learned", self.learned is not None),
                                               ("templates", self._template_reader is not None)) if active)

    @property
    def calibration(self):
        """Calibration d'empreintes de S4, ``None`` sans lecteur d'empreintes."""
        return getattr(self.learned, "calibration", None)

    def with_calibration(self, calibration):
        """Lecteur de mêmes gabarits avec une calibration enrichie (apprentissage, lot ID4)."""
        if self.learned is None or not hasattr(self.learned, "with_calibration"):
            raise Uncertain("Lecteur composite : aucun lecteur d'empreintes à enrichir.")
        return CompositeIconReader(self.geometry, learned=self.learned.with_calibration(calibration),
                                   templates=self.templates, tolerance=self.tolerance, silhouettes=self.silhouettes,
                                   gauges=self.gauges)

    def fingerprint(self, frame, rect):
        return fingerprint_icon(frame, rect, self.geometry)

    def identify_drawing(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]:
        """Objet d'une case sur fond inconnu (barre rapide en vue de jeu) d'après son dessin appris dans un menu ou, si
        aucun dessin appris n'y ressemble (objet trop fin pour être appris : canne à pêche, vu en jeu), d'après les
        gabarits, comme une pile portée. Une collision de dessins reste inconnue. ``identify`` (menus) est inchangé."""
        drawn = Field.unknown(Quality.UNREADABLE, captured_at, NO_DRAWING)
        if self.learned is not None and hasattr(self.learned, "identify_drawing"):
            drawn = self.learned.identify_drawing(frame, rect, captured_at=captured_at)
        if drawn.ok or self._template_reader is None or drawn.evidence not in (NO_DRAWING, UNKNOWN_DRAWING):
            return drawn
        flat = self.held().identify(frame, rect, captured_at=captured_at)
        return flat if flat.ok and flat.value is not None else drawn

    def with_drawings(self, drawings):
        """Calibration enrichie des dessins lus dans un menu, ``None`` si rien ne change ou sans empreintes."""
        if self.learned is None or not hasattr(self.learned, "with_drawings"):
            return None
        return self.learned.with_drawings(drawings)

    def held(self):
        """Lecteur de la pile portée par le curseur (fond inconnu : seuls les texels opaques comptent) ; sans
        gabarits, ce lecteur lui-même."""
        return self._template_reader.held() if self._template_reader is not None else self

    def explain(self, frame: FrameLike, rect: Rect):
        """Résultat détaillé de S1 seule (``TemplateMatch``), ``None`` sans gabarits."""
        return self._template_reader.explain(frame, rect) if self._template_reader is not None else None

    def empty_silhouette(self, frame: FrameLike, rect: Rect, key, *, captured_at: float) -> Field | None:
        """Champ « case vide » si l'icône ``rect`` est exactement la silhouette de la case ``key`` (``(rôle, rang)``
        d'une case d'armure ou de seconde main, voir ``screen_templates.SILHOUETTE_TEXTURES``), sinon ``None`` (aucun
        avis : la lecture ordinaire décide). Sans silhouettes, toujours ``None``."""
        if self.silhouettes is None or not matches_silhouette(self.silhouettes, key, frame, rect, self.geometry,
                                                              tolerance=self.tolerance):
            return None
        return Field.valid(None, Source.SCREEN, EMPTY_CONFIDENCE, captured_at,
                           f"case vide : silhouette de la case {key[0]} {key[1]}")

    def identify(self, frame: FrameLike, rect: Rect, *, captured_at: float) -> Field[str | None]:
        if self._template_reader is not None:
            return self._template_reader.identify(frame, rect, captured_at=captured_at)
        if self.learned is not None:
            return self.learned.identify(frame, rect, captured_at=captured_at)
        return Field.unknown(Quality.UNREADABLE, captured_at, "aucun lecteur d'icônes")
