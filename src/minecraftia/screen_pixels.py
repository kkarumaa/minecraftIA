"""Opérations de pixels communes aux lecteurs d'écran, écrites pour la vitesse (sur des tableaux numpy).

Les masques de couleur portent sur toute la trame : ``(pixels == couleur).all(axis=2)`` réduit un axe de longueur 3 et
coûte plusieurs fois plus cher que la comparaison canal par canal ci-dessous (mesuré : ~44 ms contre ~8 ms sur une
trame de 2752 x 1104). Les résultats sont identiques bit à bit à ceux des formulations d'origine.
"""


def color_mask(pixels, color, tolerance=0):
    """Masque booléen des pixels de ``pixels`` (``(..., 3)``, uint8) dont chaque canal est à ``tolerance`` près de
    ``color`` (0 : couleur exacte)."""
    channels = []
    for index, value in enumerate(color):
        channel = pixels[..., index]
        if tolerance == 0:
            channels.append(channel == value)
        else:
            channels.append((channel >= max(value - tolerance, 0)) & (channel <= min(value + tolerance, 255)))
    mask = channels[0]
    for other in channels[1:]:
        mask &= other  # ``channels[0]`` est un tableau neuf : pas d'effet sur ``pixels``
    return mask


def spread_exceeds(pixels, spread, *, sample=16):
    """Vrai si, sur au moins un canal, l'écart entre le plus sombre et le plus clair des pixels dépasse ``spread``.

    Un échantillon sert de sortie rapide (son écart minorant celui de la trame) ; sinon la trame entière est
    parcourue canal par canal."""
    for view in (pixels[::sample, ::sample], pixels):
        for index in range(pixels.shape[-1]):
            channel = view[..., index]
            if int(channel.max()) - int(channel.min()) > spread:
                return True
    return False
