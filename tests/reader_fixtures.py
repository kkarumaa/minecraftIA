"""Options du lecteur d'écran partagées par les tests de l'observateur (``build_screen_observer``)."""

import screen_fixtures as fx


def reader_options(profile=None, *, styles_only=False):
    """``reader_options`` des fixtures : phase « jour », couleurs de F3 et de menus fictives.

    Avec ``styles_only``, sans la phase (seuls ``f3_style`` et ``menu_style`` sont fournis)."""
    config = fx.reader_config(profile if profile is not None else fx.fictive_profile())
    options = {"phase": fx.day_phase, "f3_style": config.f3_style, "menu_style": config.menu_style}
    if styles_only:
        del options["phase"]
    return options
