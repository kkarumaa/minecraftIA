"""Lecture de texte bitmap par gabarits de glyphes (lot L3, section 6.A1 de docs/observation-ecran.md).

Implémente ``GlyphReader`` (``screen_reading``) par comparaison **exacte** de pixels, accélérée par numpy :

- le texte est clair avec une ombre décalée (``TextStyle``) ; l'échelle d'interface est entière et connue ;
- la région est ramenée à la grille de pixels d'interface (blocs ``échelle x échelle`` uniformes) ;
- chaque colonne de cellules devient un entier (un bit par ligne de glyphe) et une ligne se décode par
  recherche de ces suites d'entiers dans une table de gabarits, sur l'alphabet restreint ;
- **jamais de devinette** : glyphe inconnu, pixel de texte sans ombre (zone recouverte), blocs non uniformes
  (mauvaise échelle) ou plusieurs lectures possibles ⇒ la ligne entière est ``UNREADABLE`` ; une région sans
  aucun texte est ``MASKED``.

Les gabarits se construisent (a) depuis une police fournie sous forme de données (``Glyph``, ``GlyphFont``) ou
(b) depuis une feuille de glyphes déjà décodée (``font_from_glyph_sheet``, format ``ascii.png`` 16 x 16
cellules). Ce module ne lit aucun fichier : le décodage PNG et la lecture des fichiers du client sont dans
``runtime/client_files.py``. Aucun actif Minecraft n'est versionné ; les gabarits se construisent localement.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType

import numpy as np

from .screen_contracts import FrameLike, Rect, frame_ok
from .screen_observation import Field, Quality, Source
from .screen_pixels import color_mask, pack_color, packed_rows
from .state import Uncertain

MAX_GLYPH_HEIGHT = 16  # une colonne de glyphe tient dans un entier de 16 bits
TEXT_CONFIDENCE = 0.95  # correspondance exacte non recoupée ; 1.0 est réservé au recoupement (Field)
PRINTABLE_ASCII = "".join(chr(code) for code in range(0x20, 0x7F))
DECODED_MEMO = 4096  # lignes décodées mémorisées par lecteur (vidée d'un bloc au-delà)
BLANK_ADVANCES = MappingProxyType({" ": 4})  # hypothèse à qualifier : avance de l'espace dans la police du client


@dataclass(frozen=True)
class Glyph:
    """Un glyphe : colonnes de pixels (bit ``r`` = ligne ``r`` depuis le haut) et avance horizontale, en pixels
    d'interface. Une colonne vide au bout fait partie du gabarit (``advance`` >= largeur)."""

    columns: tuple[int, ...]
    advance: int

    def __post_init__(self):
        if (not isinstance(self.columns, tuple) or any(type(c) is not int or c < 0 for c in self.columns)
                or type(self.advance) is not int or self.advance < max(1, len(self.columns))):
            raise Uncertain("Glyphe invalide : colonnes ou avance.")

    @classmethod
    def from_rows(cls, rows: Sequence[Sequence[int]], advance=None):
        """Glyphe depuis des lignes de 0/1 (haut en bas) ; ``advance`` vaut largeur + 1 par défaut."""
        rows = [tuple(row) for row in rows]
        if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
            raise Uncertain("Glyphe invalide : lignes vides ou de longueurs différentes.")
        width = len(rows[0])
        columns = tuple(sum((1 << r) for r, row in enumerate(rows) if row[c]) for c in range(width))
        return cls(columns, width + 1 if advance is None else advance)

    @property
    def width(self):
        return len(self.columns)


@dataclass(frozen=True)
class _GlyphIndex:
    groups: Mapping  # avance -> {suite de colonnes (longueur = avance) -> caractères}
    max_advance: int
    max_lead: int  # plus grand nombre de colonnes vides au début d'un glyphe non vide


@dataclass(frozen=True)
class GlyphFont:
    """Police bitmap : caractère -> ``Glyph``, hauteur de cellule en pixels d'interface (au plus 16)."""

    glyphs: Mapping[str, Glyph]
    height: int
    _indexes: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self):
        if type(self.height) is not int or not 1 <= self.height <= MAX_GLYPH_HEIGHT:
            raise Uncertain("Police invalide : hauteur hors de 1..16.")
        glyphs = dict(self.glyphs)
        if not glyphs or any(not isinstance(ch, str) or len(ch) != 1 or not isinstance(g, Glyph)
                             or any(col >> self.height for col in g.columns) for ch, g in glyphs.items()):
            raise Uncertain("Police invalide : glyphes absents ou hors de la hauteur de cellule.")
        object.__setattr__(self, "glyphs", MappingProxyType(glyphs))

    def index(self, alphabet=None):
        """Table de recherche pour un alphabet (caractères de la police seulement) ; mise en cache."""
        key = None if alphabet is None else frozenset(alphabet)
        cached = self._indexes.get(key)
        if cached is None:
            groups, max_lead = {}, 0
            for char, glyph in self.glyphs.items():
                if key is not None and char not in key:
                    continue
                pattern = glyph.columns + (0,) * (glyph.advance - glyph.width)
                groups.setdefault(glyph.advance, {}).setdefault(pattern, []).append(char)
                lead = next((i for i, col in enumerate(glyph.columns) if col), None)
                max_lead = max(max_lead, lead or 0)
            frozen = {adv: {pat: tuple(chars) for pat, chars in table.items()} for adv, table in groups.items()}
            cached = _GlyphIndex(frozen, max(frozen, default=1), max_lead)
            self._indexes[key] = cached
        return cached


@dataclass(frozen=True)
class TextStyle:
    """Couleurs du texte et de son ombre (``shadow=None`` : texte sans ombre). Valeurs par défaut : hypothèse
    (gris clair, ombre au quart de la teinte), à qualifier sur le client ; remplaçables. Le style réel de F3 est
    ``screen_f3.F3_STYLE``.

    ``accents`` : couleurs supplémentaires de glyphes d'un texte sans ombre (valeurs colorées, comme ``false`` en
    rouge dans les propriétés du bloc visé) : leurs pixels forment des glyphes comme ceux de ``color``. Réservé aux
    styles sans ombre : on ne connaît pas l'ombre d'une couleur d'accent."""

    color: tuple[int, int, int] = (224, 224, 224)
    shadow: tuple[int, int, int] | None = (56, 56, 56)
    shadow_offset: int = 1  # en pixels d'interface
    tolerance: int = 0  # écart maximal par canal ; 0 = couleur exacte
    accents: tuple[tuple[int, int, int], ...] = ()

    def __post_init__(self):
        def color_ok(value):
            return (isinstance(value, tuple) and len(value) == 3
                    and all(type(v) is int and 0 <= v <= 255 for v in value))
        if (not color_ok(self.color) or (self.shadow is not None and not color_ok(self.shadow))
                or type(self.shadow_offset) is not int or not 1 <= self.shadow_offset <= 4
                or type(self.tolerance) is not int or not 0 <= self.tolerance <= 32
                or not isinstance(self.accents, tuple) or not all(color_ok(a) for a in self.accents)
                or (self.accents and self.shadow is not None)):
            raise Uncertain("Style de texte invalide.")


DEFAULT_STYLE = TextStyle()


class _Reject(Exception):
    def __init__(self, quality, evidence):
        super().__init__(evidence)
        self.quality, self.evidence = quality, evidence


F3_GROUND = 158  # fond d'une ligne de F3 : 0x90505050 posé sur du blanc donne 156 par canal, 157 lu en jeu


class TemplateGlyphReader:
    """``GlyphReader`` par gabarits exacts, échelle entière connue.

    ``read_text`` : l'origine du texte est le coin haut-gauche de ``rect`` (aligné sur la grille de pixels
    d'interface). ``read_aligned`` : la ligne commence où l'encre commence (texte aligné à droite) ; les origines
    possibles sont testées et une lecture n'est acceptée que si elle est unique.

    ``rect`` doit mesurer au moins ``line_height`` pixels, ombre comprise, et déborder à droite d'un pixel
    d'interface de marge pour l'ombre du dernier glyphe.
    """

    def __init__(self, font, scale, *, style=DEFAULT_STYLE, alphabet=None, max_blank_run=1):
        if (not isinstance(font, GlyphFont) or type(scale) is not int or scale < 1
                or not isinstance(style, TextStyle) or type(max_blank_run) is not int or max_blank_run < 1):
            raise Uncertain("Lecteur de texte : police, échelle, style ou paramètre invalide.")
        self.font, self.scale, self.style = font, scale, style
        self.alphabet, self.max_blank_run = alphabet, max_blank_run
        # Chemin rapide des couleurs exactes : clés empaquetées des couleurs de glyphe (sans doublon) et de l'ombre.
        self._ink_keys = tuple(dict.fromkeys(pack_color(c) for c in (style.color, *style.accents)))
        self._shadow_key = None if style.shadow is None else pack_color(style.shadow)
        self._decoded = {}  # (colonnes, alphabet, aligné) -> texte ou refus : ``_decode`` est une fonction pure

    @property
    def line_cells(self):
        """Hauteur minimale d'une région de ligne, en pixels d'interface (glyphe + ombre)."""
        return self.font.height + (self.style.shadow_offset if self.style.shadow is not None else 0)

    @property
    def line_height(self):
        return self.line_cells * self.scale

    @property
    def word_gap(self):
        """Colonnes vides qui séparent à coup sûr deux amas de texte : une espace entre deux mots laisse au plus
        ``avance de l'espace + colonnes vides à la fin d'un glyphe + colonnes vides au début d'un glyphe`` colonnes
        vides (5 dans la police vanilla : 4 + 1 + 0) ; la valeur renvoyée est supérieure d'une colonne."""
        blank = self.font.glyphs.get(" ")
        trailing = lead = 0
        for glyph in self.font.glyphs.values():
            ink = [i for i, column in enumerate(glyph.columns) if column]
            if ink:
                trailing, lead = max(trailing, glyph.advance - ink[-1] - 1), max(lead, ink[0])
        return (blank.advance if blank is not None else max(BLANK_ADVANCES.values())) + trailing + lead + 1

    def read_text(self, frame: FrameLike, rect: Rect, *, captured_at: float,
                  alphabet: str | None = None) -> Field[str]:
        return self._read(frame, rect, captured_at, alphabet, aligned=False)

    def read_aligned(self, frame: FrameLike, rect: Rect, *, captured_at: float,
                     alphabet: str | None = None) -> Field[str]:
        return self._read(frame, rect, captured_at, alphabet, aligned=True)

    def read_mask(self, ink: np.ndarray, *, captured_at: float) -> Field[str]:
        """Lit le masque booléen d'une ligne à son origine exacte, avec tous les glyphes de la police."""
        if (ink.ndim != 2 or ink.dtype != np.bool_ or ink.shape[0] != self.font.height
                or not ink.any()):
            return Field.unknown(Quality.UNREADABLE, captured_at, "masque de glyphes vide ou invalide")
        return self._read_columns(self._pack_columns(ink), captured_at, None, aligned=False)

    def read_over_artwork(self, frame: FrameLike, rect: Rect, *, captured_at: float, end_cell: int,
                          max_chars: int, alphabet: str | None = None) -> Field[str]:
        """Lit un texte **à ombre** dessiné par-dessus une illustration (quantité d'une pile sur son icône).

        Le client dessine l'illustration, puis l'ombre, puis le texte : sur l'empreinte d'un glyphe les cellules sont
        exactement la couleur du texte (encre) ou de l'ombre ; ailleurs elles appartiennent à l'illustration, dont les
        texels clairs peuvent avoir la couleur du texte. La lecture reste fermée :

        - l'**encre prouvée** est un pixel uniforme de la couleur du texte dont la cellule d'ombre portée est uniforme
          de la couleur de l'ombre ; sans encre prouvée, rien n'est lu (``MASKED``), quels que soient les pixels
          clairs ;
        - une lecture est un texte de 1 à ``max_chars`` glyphes qui se termine exactement à la colonne ``end_cell``
          (avance du dernier glyphe comprise) et dont **toute l'empreinte** concorde (encre sur la couleur du texte,
          ombre sur la couleur de l'ombre) ; toute l'encre prouvée doit se trouver dans cette empreinte ;
        - zéro lecture avec de l'encre prouvée (glyphe partiel ou masqué, inconnu) ou plusieurs lectures ⇒ illisible ;
        - les pixels clairs hors empreinte, y compris ceux des cellules non uniformes, sont l'illustration.

        Un style sans ombre est refusé : rien ne distingue alors un glyphe d'un texel clair. Les glyphes sans encre
        (espace) sont ignorés : l'alphabet est celui de chiffres."""
        if (self.style.shadow is None or type(end_cell) is not int or type(max_chars) is not int or max_chars < 1):
            return Field.unknown(Quality.UNREADABLE, captured_at, "lecture sur illustration : style sans ombre")
        try:
            text_cells, shadow_cells = self._artwork_cells(frame, rect, end_cell)
        except _Reject as reject:
            return Field.unknown(reject.quality, captured_at, reject.evidence)
        o, rows = self.style.shadow_offset, self.font.height
        support = np.zeros_like(text_cells)
        support[:-o, :-o] = shadow_cells[o:, o:]
        proven = text_cells & support
        proven[rows:] = False  # sous la hauteur d'un glyphe : jamais de l'encre
        readings = self._anchored_readings(text_cells, shadow_cells, proven, end_cell, max_chars,
                                           self.alphabet if alphabet is None else alphabet)
        if len(readings) > 1:
            return Field.unknown(Quality.UNREADABLE, captured_at, "lecture ambiguë : plusieurs textes possibles")
        if readings:
            return Field.valid(readings[0], Source.SCREEN, TEXT_CONFIDENCE, captured_at,
                               f"gabarits exacts avec ombre, échelle {self.scale}")
        if proven.any():
            return Field.unknown(Quality.UNREADABLE, captured_at,
                                 "encre prouvée hors de tout texte ancré (glyphe partiel, masqué ou inconnu)")
        return Field.unknown(Quality.MASKED, captured_at, "aucun glyphe prouvé dans la région")

    # -- lecture ----------------------------------------------------------------------------------

    def _read(self, frame, rect, captured_at, alphabet, aligned):
        try:
            codes = self._columns(frame, rect)
        except _Reject as reject:
            return Field.unknown(reject.quality, captured_at, reject.evidence)
        if codes is None:
            return Field.unknown(Quality.MASKED, captured_at, "aucun texte dans la région")
        return self._read_columns(codes, captured_at, self.alphabet if alphabet is None else alphabet, aligned)

    def _read_columns(self, codes, captured_at, alphabet, aligned):
        key = (tuple(codes), None if alphabet is None else frozenset(alphabet), aligned)
        text = self._decoded.get(key)
        if text is None:
            try:
                text = self._decode(codes, self.font.index(alphabet), aligned)
            except _Reject as reject:
                text = (reject.quality, reject.evidence)  # sans l'exception : sa trace retiendrait la pile
            if len(self._decoded) >= DECODED_MEMO:
                self._decoded.clear()
            self._decoded[key] = text
        if isinstance(text, tuple):
            return Field.unknown(text[0], captured_at, text[1])
        return Field.valid(text, Source.SCREEN, TEXT_CONFIDENCE, captured_at,
                           f"gabarits exacts, échelle {self.scale}")

    def _columns(self, frame, rect):
        """Un entier par colonne de pixels d'interface ; ``None`` si aucun texte ; ``_Reject`` si douteux."""
        scale, style, height = self.scale, self.style, self.font.height
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            raise _Reject(Quality.UNREADABLE, "trame invalide ou région hors de la trame")
        cells_h, cells_w = rect.height // scale, rect.width // scale
        if cells_h < self.line_cells or cells_w < 1:
            raise _Reject(Quality.UNREADABLE, "région trop petite pour une ligne de texte")
        text, inked, shadow = self._grid(frame, rect, cells_h, cells_w, scale > 1, style.shadow is not None)
        if scale > 1 and inked > int(text.sum()) * scale * scale:
            # des pixels de la couleur du texte hors des blocs de l'échelle : mauvaise échelle ou texte recouvert,
            # jamais « aucun texte »
            raise _Reject(Quality.UNREADABLE, "pixels de la couleur du texte hors de la grille d'échelle")
        if style.shadow is None:
            ink = text
        else:
            o = style.shadow_offset
            support = np.zeros_like(text)
            support[:-o, :-o] = (text | shadow)[o:, o:]
            ink = text & support
        accepted = np.zeros_like(text)
        accepted[:height] = ink[:height]
        stray = text & ~accepted  # pixels de la couleur du texte qui ne forment pas un glyphe avec son ombre
        glyph_cols = np.flatnonzero(accepted.any(axis=0))
        if glyph_cols.size == 0:
            if stray.any():
                raise _Reject(Quality.UNREADABLE, "pixels de texte sans ombre (zone recouverte ?)")
            return None
        if stray[:, :int(glyph_cols[-1]) + 2].any():
            raise _Reject(Quality.UNREADABLE, "pixels de texte sans ombre (zone recouverte ?)")
        return self._pack_columns(accepted[:height])

    def _grid(self, frame, rect, cells_h, cells_w, count, shadow):
        """Cellules de la grille d'échelle d'une région valide : ``(texte, pixels de texte, ombre)``.

        Une cellule est uniforme si ses ``échelle x échelle`` pixels sont identiques ; « texte » et « ombre » sont les
        cellules uniformes de la couleur du texte (ou d'un accent) et de l'ombre. ``pixels de texte`` compte les pixels
        de la couleur du texte de la région (``None`` sans ``count``) ; ``ombre`` vaut ``None`` sans ``shadow``.

        Couleurs exactes (tolérance 0) d'une trame aux octets immuables : comparaison des clés empaquetées de
        ``screen_pixels``, l'uniformité n'étant vérifiée que sur les cellules dont le premier pixel a une couleur utile
        (même résultat) ; sinon canal par canal."""
        scale = self.scale
        y0, y1, x0, x1 = rect.y, rect.y + cells_h * scale, rect.x, rect.x + cells_w * scale
        packed = packed_rows(frame) if self.style.tolerance == 0 else None
        if packed is not None:
            sub = packed.region(x0, y0, x1, y1)
            cells = sub[::scale, ::scale]
            text = self._key_mask(cells, self._ink_keys)
            dark = cells == self._shadow_key if shadow else None
            if scale > 1:
                rows, cols = np.nonzero(text | dark if shadow else text)
                blocks = sub.reshape(cells_h, scale, cells_w, scale).transpose(0, 2, 1, 3)[rows, cols]
                mixed = (blocks != cells[rows, cols][:, None, None]).reshape(len(rows), scale * scale).any(axis=1)
                text[rows[mixed], cols[mixed]] = False
                if shadow:
                    dark[rows[mixed], cols[mixed]] = False
            inked = int(np.count_nonzero(self._key_mask(sub, self._ink_keys))) if count else None
            return text, inked, dark
        pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
        pixels = pixels.reshape(frame.height, frame.width, 3)
        sub = pixels[y0:y1, x0:x1]
        if scale == 1:
            cells = sub
            uniform = np.ones((cells_h, cells_w), dtype=bool)
        else:
            blocks = sub.reshape(cells_h, scale, cells_w, scale, 3)
            cells = blocks[:, 0, :, 0, :]
            uniform = (blocks == cells[:, None, :, None, :]).all(axis=(1, 3, 4))
        text = uniform & self._text_mask(cells)
        inked = int(self._text_mask(sub).sum()) if count else None
        dark = uniform & self._match(cells, self.style.shadow) if shadow else None
        return text, inked, dark

    def signature(self, frame: FrameLike, rect: Rect):
        """Empreinte de ``rect`` qui détermine entièrement ``read_text``/``read_aligned`` (horodatage excepté), ou
        ``None`` hors du chemin des couleurs exactes (tolérance non nulle, octets modifiables, région invalide).

        C'est la carte, pixel par pixel, des couleurs de glyphe et d'ombre du style (0 : autre couleur) : une cellule
        n'est du texte (ou de l'ombre) que si tous ses pixels portent exactement cette couleur, et seuls ces pixels sont
        comptés ; les autres couleurs (fond translucide de F3 sur un monde animé) n'influent pas sur la lecture. Deux
        régions de même taille et de même empreinte se lisent donc à l'identique."""
        if (self.style.tolerance != 0 or not frame_ok(frame) or not isinstance(rect, Rect)
                or not rect.within(frame.width, frame.height)):
            return None
        packed = packed_rows(frame)
        if packed is None:
            return None
        scale = self.scale
        cells_h, cells_w = rect.height // scale, rect.width // scale
        sub = packed.region(rect.x, rect.y, rect.x + cells_w * scale, rect.y + cells_h * scale)
        keys = self._ink_keys if self._shadow_key is None else (*self._ink_keys, self._shadow_key)
        labels = np.zeros(sub.shape, dtype=np.uint8)
        for label, key in enumerate(dict.fromkeys(keys), start=1):
            labels[sub == key] = label
        return rect.width, rect.height, labels.tobytes()

    @staticmethod
    def _key_mask(keys, wanted):
        mask = keys == wanted[0]
        for key in wanted[1:]:
            mask |= keys == key
        return mask

    def _artwork_cells(self, frame, rect, end_cell):
        """Grilles (couleur du texte, couleur de l'ombre) des cellules uniformes d'une ligne sur illustration."""
        scale = self.scale
        if not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height):
            raise _Reject(Quality.UNREADABLE, "trame invalide ou région hors de la trame")
        cells_h, cells_w = rect.height // scale, rect.width // scale
        if cells_h < self.line_cells or cells_w < max(1, end_cell):
            raise _Reject(Quality.UNREADABLE, "région trop petite pour une ligne de texte")
        text, _, shadow = self._grid(frame, rect, cells_h, cells_w, False, True)
        return text, shadow

    def _anchored_readings(self, text_cells, shadow_cells, proven, end_cell, max_chars, alphabet):
        """Textes dont l'empreinte entière concorde avec les cellules et qui contiennent toute l'encre prouvée."""
        o, font = self.style.shadow_offset, self.font
        glyphs = {}
        for char, glyph in font.glyphs.items():
            if alphabet is not None and char not in alphabet:
                continue
            ink = {(r, c) for c, column in enumerate(glyph.columns) for r in range(font.height) if column >> r & 1}
            if ink:
                glyphs[char] = (glyph.advance, sorted(ink), sorted({(r + o, c + o) for r, c in ink} - ink))
        shape = text_cells.shape
        found = []

        def fits(char, left):
            advance, ink, shadow = glyphs[char]
            if left < 0 or any(not 0 <= c + left < shape[1] or not text_cells[r, c + left] for r, c in ink):
                return False
            return all(r < shape[0] and 0 <= c + left < shape[1] and shadow_cells[r, c + left] for r, c in shadow)

        def explore(position, text, footprint):
            if text:
                if not (proven & ~footprint).any():
                    found.append(text)
            if len(text) == max_chars:
                return
            for char, (advance, ink, _) in glyphs.items():
                left = position - advance
                if fits(char, left):
                    grown = footprint.copy()
                    for r, c in ink:
                        grown[r, c + left] = True
                    explore(left, char + text, grown)

        explore(end_cell, "", np.zeros(shape, dtype=bool))
        return found

    @staticmethod
    def _pack_columns(ink):
        weights = (1 << np.arange(ink.shape[0], dtype=np.uint32))[:, None]
        return (ink.astype(np.uint32) * weights).sum(axis=0).tolist()

    def ink_columns(self, frame: FrameLike, rect: Rect):
        """Par colonne de pixels d'interface de ``rect``, un pixel au moins de la couleur du texte (ou d'un accent) ?
        Tableau de booléens, ou ``None`` si la trame ou la région est invalide. Aucune validation de glyphe : sert à
        repérer les amas de texte d'une rangée (colonnes gauche et droite de F3) avant de les lire."""
        scale = self.scale
        if (not frame_ok(frame) or not isinstance(rect, Rect) or not rect.within(frame.width, frame.height)
                or rect.width < scale or rect.height < 1):
            return None
        cols = rect.width // scale
        packed = packed_rows(frame) if self.style.tolerance == 0 else None
        if packed is not None:
            sub = packed.region(rect.x, rect.y, rect.x + cols * scale, rect.bottom)
            mask = self._key_mask(sub, self._ink_keys)
        else:
            pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
            pixels = pixels.reshape(frame.height, frame.width, 3)
            mask = self._text_mask(pixels[rect.y:rect.y + rect.height, rect.x:rect.x + cols * scale])
        return mask.any(axis=0).reshape(cols, scale).any(axis=1)

    def ground(self, frame: FrameLike, rect: Rect):
        """Par colonne de pixels d'interface de ``rect`` : ``(fond, monde)``. ``fond`` : tout ce qui n'est pas du texte
        est assez sombre pour être le fond d'une ligne de F3 (``F3_GROUND``) ; sinon une ligne n'y passe pas.
        ``monde`` : aucun pixel n'est assez sombre pour ce fond, la colonne ne montre que le monde."""
        scale, cols = self.scale, rect.width // self.scale
        pixels = np.frombuffer(frame.rgb, dtype=np.uint8, count=frame.width * frame.height * 3)
        cells = pixels.reshape(frame.height, frame.width, 3)[rect.y:rect.y + rect.height, rect.x:rect.x + cols * scale]
        lit = cells.max(axis=2) > F3_GROUND
        bright = lit & ~self._text_mask(cells)
        return ~bright.any(axis=0).reshape(cols, scale).any(axis=1), lit.all(axis=0).reshape(cols, scale).all(axis=1)

    def _text_mask(self, cells):
        mask = self._match(cells, self.style.color)
        for accent in self.style.accents:
            mask = mask | self._match(cells, accent)
        return mask

    def _match(self, cells, color):
        return color_mask(cells, color, self.style.tolerance)

    def _decode(self, codes, index, aligned):
        end = max(i for i, code in enumerate(codes) if code) + 1
        first = next(i for i, code in enumerate(codes) if code)
        starts = range(max(0, first - index.max_lead), first + 1) if aligned else (0,)
        padded = codes + [0] * (index.max_advance + 1)
        found = set()
        for start in starts:
            reach = {start: [""]}
            for position in range(start, end):
                prefixes = reach.get(position)
                if not prefixes:
                    continue
                for advance, table in index.groups.items():
                    chars = table.get(tuple(padded[position:position + advance]))
                    if not chars:
                        continue
                    target = reach.setdefault(position + advance, [])
                    for prefix in prefixes:
                        for char in chars:
                            candidate = prefix + char
                            if candidate not in target and len(target) < 2:
                                target.append(candidate)
            for position, texts in reach.items():
                if position >= end:
                    found.update(texts)
        blank = " " * (self.max_blank_run + 1)
        found = {text for text in found if blank not in text}
        if not found:
            raise _Reject(Quality.UNREADABLE, "glyphe inconnu, ambigu ou zone recouverte")
        if len(found) > 1:
            raise _Reject(Quality.UNREADABLE, "lecture ambiguë : plusieurs textes possibles")
        return found.pop()


# ---------------------------------------------------------------------------------------------------
# Construction des gabarits depuis une feuille de glyphes (format ascii.png, 16 x 16 cellules)
# ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class PixelSheet:
    """Image déjà décodée : ``channels`` octets par pixel (1 gris, 3 RVB, 4 RVBA), lignes contiguës."""

    width: int
    height: int
    channels: int
    data: bytes

    def __post_init__(self):
        if (type(self.width) is not int or type(self.height) is not int or self.width < 1 or self.height < 1
                or self.channels not in (1, 3, 4) or not isinstance(self.data, (bytes, bytearray))
                or len(self.data) != self.width * self.height * self.channels):
            raise Uncertain("Feuille de pixels invalide.")

    def ink(self):
        """Pixels d'encre : alpha non nul (RVBA), valeur non nulle (gris), un canal non nul (RVB)."""
        array = np.frombuffer(self.data, dtype=np.uint8).reshape(self.height, self.width, self.channels)
        if self.channels == 4:
            return array[:, :, 3] != 0
        return (array != 0).any(axis=2)


SHEET_COLUMNS = 16
# Hypothèse à qualifier : la cellule (ligne, colonne) porte le point de code ligne*16 + colonne. Pour les
# caractères ASCII imprimables c'est la disposition de l'ascii.png vanilla ; le client la déclare dans sa
# définition de police, qu'un appelant peut fournir via ``rows``.
IDENTITY_ROWS = tuple("".join(chr(row * SHEET_COLUMNS + col) for col in range(SHEET_COLUMNS))
                      for row in range(SHEET_COLUMNS))


def font_from_glyph_sheet(sheet, *, rows=IDENTITY_ROWS, cell_size=8, alphabet=PRINTABLE_ASCII,
                          advances=BLANK_ADVANCES):
    """Découpe une feuille de glyphes en ``GlyphFont`` (fonction pure, aucune lecture de fichier).

    La feuille a 16 colonnes de cellules carrées de ``cell_size`` pixels (8 pour ``ascii.png`` ; une feuille d'une
    autre taille, par exemple un pack haute définition, n'est pas prise en charge : ``Uncertain``). ``rows`` donne
    le caractère de chaque cellule (16 caractères par ligne). Comme dans le client, la largeur d'un glyphe va
    jusqu'à sa dernière colonne d'encre et son avance vaut largeur + 1 ; ``advances`` impose l'avance de
    certains caractères (l'espace, dont la cellule est vide). Une cellule vide sans avance imposée est omise.
    """
    if not isinstance(sheet, PixelSheet):
        raise Uncertain("Feuille de glyphes : PixelSheet attendue.")
    rows = tuple(rows)
    if (type(cell_size) is not int or not 1 <= cell_size <= MAX_GLYPH_HEIGHT or not rows
            or any(not isinstance(r, str) or len(r) != SHEET_COLUMNS for r in rows)):
        raise Uncertain("Feuille de glyphes : disposition des cellules invalide.")
    if sheet.width != SHEET_COLUMNS * cell_size or sheet.height != len(rows) * cell_size:
        raise Uncertain("Feuille de glyphes de taille non prise en charge (police à cellule différente).")
    ink = sheet.ink()
    weights = (1 << np.arange(cell_size, dtype=np.uint32))[:, None]
    glyphs = {}
    for r, line in enumerate(rows):
        for c, char in enumerate(line):
            if char not in alphabet or char in glyphs:
                continue
            cell = ink[r * cell_size:(r + 1) * cell_size, c * cell_size:(c + 1) * cell_size]
            used = np.flatnonzero(cell.any(axis=0))
            width = int(used[-1]) + 1 if used.size else 0
            if width == 0 and char not in advances:
                continue
            columns = tuple(int(v) for v in (cell[:, :width].astype(np.uint32) * weights).sum(axis=0))
            glyphs[char] = Glyph(columns, advances.get(char, width + 1))
    if not glyphs:
        raise Uncertain("Feuille de glyphes : aucun glyphe de l'alphabet.")
    return GlyphFont(glyphs, cell_size)

