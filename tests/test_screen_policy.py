import dataclasses
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import screen_fixtures as fx
from minecraftia.engine import RULES
from minecraftia.screen_contracts import CursorState
from minecraftia.screen_observation import (
    NOT_READ,
    Field,
    Interface,
    MenuReading,
    Problem,
    Quality,
    ScreenObservation,
    SlotReading,
    Source,
    WorldReading,
)
from minecraftia.screen_policy import (
    CapabilityReason,
    ClickConfirmation,
    ClickMotif,
    ClickTarget,
    ScreenPolicy,
    capability_mask,
    click_permission,
    hotkey_transfer_permission,
    observation_context,
    standard_container_geometry,
)
from minecraftia.screen_profile import ClientProfile, ProfileReason
from minecraftia.state import Uncertain

T = 100.0
THUMB = "thumb-slot-0"


def ok(value, at=T, source=Source.SCREEN):
    return Field.valid(value, source, 0.9, at, "test")


def bad(quality, at=T):
    return Field.unknown(quality, at, "test")


def world(**changes):
    base = WorldReading(
        position=ok((12.5, 64.0, -7.25)), yaw=ok(180.0), pitch=ok(10.0), dimension=ok("minecraft:overworld"),
        target_block=ok((3, 64, -5)), target_type=ok("chest"), stationary=ok(True, source=Source.DERIVED),
        empty_hands=ok(True, source=Source.DERIVED), phase=ok("jour", source=Source.DERIVED),
        day_tick=ok(3000, source=Source.DERIVED), target_chest_partner=ok(None))
    return dataclasses.replace(base, **changes)


def profile(**changes):
    base = ClientProfile(
        resolution=(1280, 720), version=ok("fictive"), gui_scale=ok(2),
        key_codes=ok((("forward", 0x11),), source=Source.CONFIG), reduced_debug_info=ok(False, source=Source.CONFIG))
    return dataclasses.replace(base, **changes)


FIXTURE = fx.chest_frame(3, 2)
CENTERS = FIXTURE.truth["centers"]
RECTS = [FIXTURE.rects[f"slot_{i}"] for i in range(len(CENTERS))]


def menu(title="Chest", centers=CENTERS, kind=Interface.CHEST, fingerprint="chest-27-s2", unreadable=False):
    slots = tuple(SlotReading(i, c, bad(Quality.UNREADABLE) if unreadable and i == 1 else ok(None), ok(None))
                  for i, c in enumerate(centers))
    return MenuReading(kind=ok(kind), title=ok(title), slots=slots, cursor_empty=ok(True, source=Source.DERIVED),
                       fingerprint=fingerprint, open_chest=ok((1, 64, 1), source=Source.DERIVED),
                       open_chest_partner=ok(None, source=Source.DERIVED))


def observation(interface=Interface.CHEST, menu_reading="default", win=None, problems=(), seq=1, **world_changes):
    if menu_reading == "default":
        menu_reading = menu() if interface is Interface.CHEST else None
    return ScreenObservation("scr-test", seq, T, win or fx.window(), "fp", world(**world_changes), menu_reading,
                             problems, ok(interface))


def confirmation(seq=2, at=T + 0.1, win=None, interface=Interface.CHEST, fingerprint="chest-27-s2",
                 centers=CENTERS, thumbnail=THUMB):
    return ClickConfirmation(seq, at, win or fx.window(), interface, fingerprint, tuple(centers), thumbnail)


def target(slot=0, thumbnail=THUMB, point=None):
    return ClickTarget(slot, RECTS[slot], point or CENTERS[slot], thumbnail)


def cursor_at(slot=0):
    return CursorState(True, CENTERS[slot])


class ClickCase(unittest.TestCase):
    policy = ScreenPolicy(require_parked_recheck=False)

    def decide(self, obs=None, cursor=None, now=T + 0.2, *, policy=None, prof=None, current=None,
               confirmations=None, tgt="default", hold=None):
        return click_permission(
            obs or observation(), cursor or cursor_at(), now, policy or self.policy, profile=prof or profile(),
            current_window=current or fx.window(),
            confirmations=[confirmation()] if confirmations is None else confirmations,
            target=target() if tgt == "default" else tgt, hold=hold)

    def assertRefused(self, result, motif):
        self.assertEqual(result, (False, motif))


class TestClickGuard(ClickCase):
    def test_nominal_click_is_allowed(self):
        self.assertEqual(self.decide(), (True, ClickMotif.ALLOWED))

    def test_defaults_are_decisions_q7(self):
        self.assertEqual((self.policy.max_capture_age, self.policy.min_frames, self.policy.max_hold,
                          self.policy.world_click_allowed), (0.250, 2, 0.080, False))

    def test_invalid_policy_rejected(self):
        for changes in ({"max_capture_age": 0}, {"min_frames": 1}, {"max_hold": -1}):
            with self.assertRaises(Uncertain):
                ScreenPolicy(**changes)

    def test_age_limit_is_250_ms(self):
        self.assertEqual(self.decide(now=T + 0.1 + 0.25), (True, ClickMotif.ALLOWED))
        self.assertRefused(self.decide(now=T + 0.1 + 0.251), ClickMotif.STALE_CAPTURE)

    def test_age_limit_is_tunable(self):
        self.assertRefused(self.decide(now=T + 0.2, policy=ScreenPolicy(max_capture_age=0.05,
                                                                          require_parked_recheck=False)),
                           ClickMotif.STALE_CAPTURE)

    def test_clock_going_backwards_is_refused(self):
        self.assertRefused(self.decide(now=T + 0.05), ClickMotif.STALE_CAPTURE)

    def test_interface_closed_between_observation_and_click(self):
        for interface in (Interface.WORLD, Interface.PAUSE, Interface.UNKNOWN):
            with self.subTest(interface=interface):
                self.assertRefused(self.decide(confirmations=[confirmation(interface=interface)]),
                                   ClickMotif.INTERFACE_CLOSED)

    def test_cursor_hidden_or_missing(self):
        self.assertRefused(self.decide(cursor=CursorState(False, None)), ClickMotif.CURSOR_HIDDEN)
        self.assertRefused(self.decide(cursor=CursorState(False, CENTERS[0])), ClickMotif.CURSOR_HIDDEN)
        self.assertRefused(self.decide(cursor=CursorState(True, None)), ClickMotif.CURSOR_HIDDEN)

    def test_cursor_outside_target_cell(self):
        self.assertRefused(self.decide(cursor=cursor_at(1)), ClickMotif.CURSOR_OUTSIDE_CELL)
        self.assertRefused(self.decide(cursor=CursorState(True, (2, 2))), ClickMotif.CURSOR_OUTSIDE_CELL)

    def test_single_frame_is_insufficient(self):
        self.assertRefused(self.decide(confirmations=[]), ClickMotif.FRAMES_INSUFFICIENT)

    def test_confirmation_must_be_distinct_and_later(self):
        self.assertRefused(self.decide(confirmations=[confirmation(seq=1)]), ClickMotif.FRAMES_INSUFFICIENT)
        self.assertRefused(self.decide(confirmations=[confirmation(at=T - 0.01)]), ClickMotif.FRAMES_INSUFFICIENT)
        self.assertRefused(self.decide(confirmations=[confirmation(seq=3), confirmation(seq=3, at=T + 0.15)]),
                           ClickMotif.FRAMES_INSUFFICIENT)

    def test_more_frames_required_by_policy(self):
        policy = ScreenPolicy(min_frames=3, require_parked_recheck=False)
        self.assertRefused(self.decide(policy=policy), ClickMotif.FRAMES_INSUFFICIENT)
        frames = [confirmation(2, T + 0.05), confirmation(3, T + 0.1)]
        self.assertEqual(self.decide(policy=policy, confirmations=frames), (True, ClickMotif.ALLOWED))

    def test_discordant_frames(self):
        shifted = tuple((x + 1, y) for x, y in CENTERS)
        cases = {"fingerprint": confirmation(fingerprint="chest-27-s3"), "centers": confirmation(centers=shifted),
                 "thumbnail": confirmation(thumbnail="other"), "no thumbnail": confirmation(thumbnail=None)}
        for name, frame in cases.items():
            with self.subTest(name):
                self.assertRefused(self.decide(confirmations=[frame]), ClickMotif.FRAMES_DISCORDANT)
        self.assertRefused(self.decide(tgt=target(thumbnail=None)), ClickMotif.FRAMES_DISCORDANT)

    def test_window_moved_resized_or_replaced(self):
        moved = fx.window(origin=(300, 200))
        self.assertRefused(self.decide(current=moved), ClickMotif.WINDOW_CHANGED)
        self.assertRefused(self.decide(confirmations=[confirmation(win=moved)]), ClickMotif.WINDOW_CHANGED)
        self.assertRefused(self.decide(current=fx.window(hwnd=2002)), ClickMotif.WINDOW_CHANGED)
        self.assertRefused(self.decide(current=fx.window(pid=1)), ClickMotif.WINDOW_CHANGED)
        resized = fx.window(1920, 1080)
        self.assertRefused(self.decide(current=resized), ClickMotif.WINDOW_CHANGED)

    def test_window_lost_focus_or_minimized(self):
        self.assertRefused(self.decide(current=fx.window(foreground=False)), ClickMotif.WINDOW_NOT_FOREGROUND)
        self.assertRefused(self.decide(current=fx.window(minimized=True)), ClickMotif.WINDOW_NOT_FOREGROUND)
        self.assertRefused(self.decide(confirmations=[confirmation(win=fx.window(foreground=False))]),
                           ClickMotif.WINDOW_CHANGED)

    def test_dangerous_screens_never_receive_a_click(self):
        for interface in (Interface.PAUSE, Interface.CHAT, Interface.OTHER_SCREEN, Interface.INVENTORY,
                          Interface.UNKNOWN):
            with self.subTest(interface=interface):
                result = self.decide(obs=observation(interface), confirmations=[confirmation(interface=interface)])
                self.assertFalse(result[0])
                self.assertIn(result[1], (ClickMotif.INTERFACE_NOT_EXPECTED,))

    def test_unreadable_interface_is_refused(self):
        obs = dataclasses.replace(observation(), interface=bad(Quality.UNREADABLE))
        self.assertRefused(self.decide(obs=obs), ClickMotif.INTERFACE_NOT_EXPECTED)
        self.assertRefused(self.decide(obs=dataclasses.replace(observation(), interface=NOT_READ)),
                           ClickMotif.INTERFACE_NOT_EXPECTED)

    def test_menu_kind_contradicting_interface(self):
        self.assertRefused(self.decide(obs=observation(menu_reading=menu(kind=Interface.PAUSE))),
                           ClickMotif.INTERFACE_NOT_EXPECTED)
        self.assertRefused(self.decide(obs=observation(menu_reading=None)), ClickMotif.INTERFACE_NOT_EXPECTED)

    def test_blocking_problem_in_observation(self):
        for code in ("stale", "inconsistent"):
            self.assertRefused(self.decide(obs=observation(problems=(Problem(code, "menu"),))),
                               ClickMotif.OBSERVATION_BLOCKED)

    def test_click_outside_cell_centers(self):
        off = (CENTERS[0][0] + 3, CENTERS[0][1])
        self.assertRefused(self.decide(tgt=target(point=off), cursor=CursorState(True, off)),
                           ClickMotif.NOT_A_CELL_CENTER)
        # Centre d'une autre case que celle déclarée.
        self.assertRefused(self.decide(tgt=target(point=CENTERS[1])), ClickMotif.NOT_A_CELL_CENTER)
        self.assertRefused(self.decide(tgt=ClickTarget(999, RECTS[0], CENTERS[0], THUMB)), ClickMotif.AMBIGUOUS)

    def test_hold_is_limited(self):
        self.assertEqual(self.decide(hold=0.08), (True, ClickMotif.ALLOWED))
        self.assertRefused(self.decide(hold=0.081), ClickMotif.HOLD_TOO_LONG)
        self.assertRefused(self.decide(hold=0), ClickMotif.HOLD_TOO_LONG)

    def test_world_left_click_forbidden_by_default(self):
        world_obs = observation(Interface.WORLD)
        frames = [confirmation(interface=Interface.WORLD)]
        self.assertRefused(self.decide(obs=world_obs, confirmations=frames, tgt=None), ClickMotif.WORLD_CLICK_FORBIDDEN)
        # Un clic de case alors que la vue de jeu est active partirait dans le monde.
        self.assertRefused(self.decide(obs=world_obs, confirmations=frames), ClickMotif.WORLD_CLICK_FORBIDDEN)
        # Même ouvert par la politique, il faut encore les preuves de fraîcheur et de fenêtre.
        permissive = ScreenPolicy(world_click_allowed=True, require_parked_recheck=False)
        self.assertEqual(self.decide(obs=world_obs, confirmations=frames, tgt=None, policy=permissive),
                         (True, ClickMotif.ALLOWED))
        self.assertRefused(self.decide(obs=world_obs, confirmations=frames, tgt=None, policy=permissive, now=T + 5),
                           ClickMotif.STALE_CAPTURE)

    def test_number_key_transfer_always_refused(self):
        self.assertEqual(hotkey_transfer_permission(), (False, ClickMotif.NUMBER_KEY_TRANSFER_REFUSED))

    def test_profile_without_shortcuts_or_scale_blocks_click(self):
        self.assertRefused(self.decide(prof=profile(key_codes=NOT_READ)), ClickMotif.PROFILE_BLOCKED)
        self.assertRefused(self.decide(prof=profile(gui_scale=bad(Quality.UNREADABLE))), ClickMotif.PROFILE_BLOCKED)

    def test_reduced_debug_info_blocks_click(self):
        self.assertRefused(self.decide(prof=profile(reduced_debug_info=ok(True, source=Source.CONFIG))),
                           ClickMotif.REDUCED_DEBUG_INFO)
        self.assertRefused(self.decide(obs=observation(problems=(Problem("reduced_debug_info", "position"),))),
                           ClickMotif.REDUCED_DEBUG_INFO)

    def test_malformed_inputs_are_refused_without_exception(self):
        self.assertRefused(self.decide(obs="x"), ClickMotif.AMBIGUOUS)
        self.assertRefused(self.decide(now=None), ClickMotif.AMBIGUOUS)
        self.assertRefused(self.decide(confirmations=["bad"]), ClickMotif.FRAMES_INSUFFICIENT)
        self.assertRefused(self.decide(tgt="oops"), ClickMotif.AMBIGUOUS)


PARKED_THUMB = "thumb-slot-0-parked"
AWAY = (5, 5)  # curseur garé hors de la case visée


def hover_frame(seq, at, thumbnail=THUMB, cursor_xy=None):
    return dataclasses.replace(confirmation(seq, at, thumbnail=thumbnail), cursor_xy=cursor_xy or CENTERS[0])


def parked_frame(seq, at, thumbnail=PARKED_THUMB, cursor_xy=AWAY):
    return dataclasses.replace(confirmation(seq, at, thumbnail=thumbnail), parked=True, cursor_xy=cursor_xy)


def bracketed():
    """Séquence attendue : survol, relecture garée, survol (les trois postérieures à la lecture)."""
    return [hover_frame(2, T + 0.05), parked_frame(3, T + 0.10), hover_frame(4, T + 0.15)]


def parked_target(**changes):
    return dataclasses.replace(target(), parked_thumbnail=PARKED_THUMB, **changes)


class TestParkedRecheck(ClickCase):
    """Faille « lecture garée / survol » : un contenu changé entre la lecture et le survol ne doit pas passer."""

    policy = ScreenPolicy.strict()

    def go(self, frames=None, tgt=None, **options):
        return self.decide(confirmations=bracketed() if frames is None else frames,
                           tgt=parked_target() if tgt is None else tgt, now=T + 0.2, **options)

    def test_strict_policy_requires_the_recheck(self):
        self.assertTrue(ScreenPolicy.strict().require_parked_recheck)
        self.assertTrue(ScreenPolicy().require_parked_recheck)
        self.assertTrue(ScreenPolicy.strict(min_frames=3).require_parked_recheck)
        with self.assertRaises(Uncertain):
            ScreenPolicy(require_parked_recheck="oui")

    def test_nominal_bracketed_click_is_allowed(self):
        self.assertEqual(self.go(), (True, ClickMotif.ALLOWED))

    def test_hovered_frames_alone_are_no_longer_enough(self):
        hovered = [hover_frame(2, T + 0.05), hover_frame(3, T + 0.10)]
        self.assertRefused(self.decide(confirmations=hovered, tgt=target(), now=T + 0.2),
                           ClickMotif.PARKED_RECHECK_MISSING)
        self.assertEqual(self.decide(confirmations=hovered, tgt=target(), now=T + 0.2,
                         policy=ScreenPolicy(require_parked_recheck=False)),
                         (True, ClickMotif.ALLOWED))  # comportement antérieur, conservé hors politique stricte

    def test_content_changed_between_reading_and_hover_is_refused(self):
        """La case a changé avant le survol : survols et relecture garée s'accordent entre eux, pas avec la lecture."""
        changed_everywhere = [hover_frame(2, T + 0.05, "coal-hover"), parked_frame(3, T + 0.10, "coal-parked"),
                              hover_frame(4, T + 0.15, "coal-hover")]
        tgt = dataclasses.replace(parked_target(), thumbnail="coal-hover")
        self.assertRefused(self.go(changed_everywhere, tgt), ClickMotif.CONTENT_CHANGED)
        # Sans la relecture garée (garde antérieure), ce même scénario était autorisé : c'était la faille.
        old = self.decide(confirmations=[hover_frame(2, T + 0.05, "coal-hover"), hover_frame(3, T + 0.1, "coal-hover")],
                          tgt=dataclasses.replace(target(), thumbnail="coal-hover"), now=T + 0.2,
                          policy=ScreenPolicy(require_parked_recheck=False))
        self.assertEqual(old, (True, ClickMotif.ALLOWED))

    def test_content_changed_after_the_recheck_is_refused(self):
        frames = [hover_frame(2, T + 0.05), parked_frame(3, T + 0.10), hover_frame(4, T + 0.15, "coal-hover")]
        self.assertRefused(self.go(frames), ClickMotif.FRAMES_DISCORDANT)

    def test_content_changed_before_the_recheck_is_refused(self):
        frames = [hover_frame(2, T + 0.05, "coal-hover"), parked_frame(3, T + 0.10), hover_frame(4, T + 0.15)]
        self.assertRefused(self.go(frames), ClickMotif.FRAMES_DISCORDANT)

    def test_the_sequence_must_end_hovering_and_start_hovering(self):
        ends_parked = [hover_frame(2, T + 0.05), hover_frame(3, T + 0.10), parked_frame(4, T + 0.15)]
        starts_parked = [parked_frame(2, T + 0.05), hover_frame(3, T + 0.10), hover_frame(4, T + 0.15)]
        for name, frames in {"ends parked": ends_parked, "starts parked": starts_parked,
                             "only parked": [parked_frame(2, T + 0.05), parked_frame(3, T + 0.10)]}.items():
            with self.subTest(name):
                self.assertRefused(self.go(frames), ClickMotif.PARKED_RECHECK_MISSING)

    def test_the_parked_frame_must_really_have_the_cursor_away(self):
        for xy in (None, CENTERS[0], (CENTERS[0][0] + 5, CENTERS[0][1])):
            with self.subTest(xy=xy):
                frames = [hover_frame(2, T + 0.05), parked_frame(3, T + 0.10, cursor_xy=xy), hover_frame(4, T + 0.15)]
                self.assertRefused(self.go(frames), ClickMotif.PARKED_RECHECK_MISSING)

    def test_hovered_frame_with_cursor_elsewhere_is_refused(self):
        frames = bracketed()
        frames[0] = dataclasses.replace(frames[0], cursor_xy=AWAY)
        self.assertRefused(self.go(frames), ClickMotif.CURSOR_OUTSIDE_CELL)

    def test_target_without_parked_thumbnail_or_with_a_vacuous_one_is_refused(self):
        self.assertRefused(self.go(tgt=target()), ClickMotif.PARKED_RECHECK_MISSING)
        self.assertRefused(self.go(tgt=dataclasses.replace(target(), parked_thumbnail=THUMB)),
                           ClickMotif.FRAMES_DISCORDANT)  # le survol ne change pas la vignette : preuve vide

    def test_a_supplied_recheck_is_checked_even_without_the_strict_policy(self):
        changed = [hover_frame(2, T + 0.05), parked_frame(3, T + 0.10, "other"), hover_frame(4, T + 0.15)]
        self.assertRefused(self.go(changed, policy=ScreenPolicy(require_parked_recheck=False)),
                          ClickMotif.CONTENT_CHANGED)
        self.assertEqual(self.go(policy=ScreenPolicy(require_parked_recheck=False)), (True, ClickMotif.ALLOWED))

    def test_other_guards_still_apply_to_the_bracketed_flow(self):
        self.assertRefused(self.go(cursor=cursor_at(1)), ClickMotif.CURSOR_OUTSIDE_CELL)
        self.assertRefused(self.go(cursor=CursorState(False, None)), ClickMotif.CURSOR_HIDDEN)
        self.assertRefused(self.decide(confirmations=bracketed(), tgt=parked_target(), now=T + 0.5),
                           ClickMotif.STALE_CAPTURE)
        shifted = bracketed()
        shifted[1] = dataclasses.replace(shifted[1], menu_fingerprint="chest-27-s3")
        self.assertRefused(self.go(shifted), ClickMotif.FRAMES_DISCORDANT)
        closed = bracketed()
        closed[1] = dataclasses.replace(closed[1], interface=Interface.PAUSE)
        self.assertRefused(self.go(closed), ClickMotif.INTERFACE_CLOSED)

    def test_malformed_flag_is_refused(self):
        frames = bracketed()
        frames[1] = dataclasses.replace(frames[1], parked="oui")
        self.assertRefused(self.go(frames), ClickMotif.AMBIGUOUS)


def reference_frame(seq=1, at=T, thumbnail=PARKED_THUMB, cursor_xy=AWAY):
    """Trame de référence d'une garde en un passage : la lecture curseur garé elle-même (10.77)."""
    return dataclasses.replace(parked_frame(seq, at, thumbnail, cursor_xy), reference=True)


def one_pass():
    """Séquence attendue en un passage : référence garée (la lecture), puis deux survols, postérieurs à la lecture."""
    return [reference_frame(), hover_frame(2, T + 0.10), hover_frame(3, T + 0.15)]


class TestOnePassGuard(ClickCase):
    """Garde du clic en un seul passage du pointeur : référence garée (la lecture) < survol < survol (10.77)."""

    policy = ScreenPolicy.strict()

    def go(self, frames=None, tgt=None, **options):
        options.setdefault("now", T + 0.2)
        return self.decide(confirmations=one_pass() if frames is None else frames,
                           tgt=parked_target() if tgt is None else tgt, **options)

    def test_the_nominal_one_pass_click_is_allowed(self):
        self.assertEqual(self.go(), (True, ClickMotif.ALLOWED))

    def test_the_reference_is_not_a_distinct_frame_but_two_hovered_frames_are_still_required(self):
        self.assertRefused(self.go(one_pass()[:2]), ClickMotif.PARKED_RECHECK_MISSING)  # un seul survol
        self.assertRefused(self.go(one_pass()[:1]), ClickMotif.FRAMES_INSUFFICIENT)  # la référence seule ne compte pas
        wider = ScreenPolicy.strict(min_frames=3)
        self.assertEqual(self.go(policy=wider), (True, ClickMotif.ALLOWED))  # lecture + deux trames survolées
        self.assertRefused(self.go(one_pass()[:2], policy=wider), ClickMotif.FRAMES_INSUFFICIENT)

    def test_the_reference_must_be_the_reading_frame_itself(self):
        for name, ref in {"autre trame": reference_frame(seq=2), "autre instant": reference_frame(at=T + 0.01),
                          "non garée": dataclasses.replace(reference_frame(), parked=False)}.items():
            with self.subTest(name):
                self.assertRefused(self.go([ref, *one_pass()[1:]]), ClickMotif.FRAMES_INSUFFICIENT)

    def test_the_reference_must_come_first_and_only_once(self):
        self.assertRefused(self.go([one_pass()[1], reference_frame(), one_pass()[2]]), ClickMotif.FRAMES_INSUFFICIENT)
        self.assertRefused(self.go([reference_frame(), reference_frame(), *one_pass()[1:]]),
                           ClickMotif.FRAMES_INSUFFICIENT)

    def test_a_reference_with_the_cursor_on_the_cell_or_unknown_is_refused(self):
        for xy in (None, CENTERS[0], (CENTERS[0][0] + 5, CENTERS[0][1])):
            with self.subTest(xy=xy):
                self.assertRefused(self.go([reference_frame(cursor_xy=xy), *one_pass()[1:]]),
                                   ClickMotif.PARKED_RECHECK_MISSING)

    def test_a_slot_changed_since_the_reference_is_refused(self):
        self.assertRefused(self.go([reference_frame(thumbnail="coal-parked"), *one_pass()[1:]]),
                           ClickMotif.CONTENT_CHANGED)
        late = [*one_pass()[:2], hover_frame(3, T + 0.15, "coal-hover")]
        self.assertRefused(self.go(late), ClickMotif.FRAMES_DISCORDANT)

    def test_a_vacuous_proof_or_a_missing_parked_thumbnail_is_refused(self):
        self.assertRefused(self.go(tgt=target()), ClickMotif.PARKED_RECHECK_MISSING)
        self.assertRefused(self.go(tgt=dataclasses.replace(target(), parked_thumbnail=THUMB)),
                           ClickMotif.FRAMES_DISCORDANT)

    def test_the_age_limit_applies_to_the_last_hovered_frame_only_not_to_the_reference(self):
        # La référence date de T (0,25 s avant la dernière trame) : seule la trame de décision est âgée-bornée.
        self.assertEqual(self.go(now=T + 0.15 + 0.25), (True, ClickMotif.ALLOWED))
        self.assertRefused(self.go(now=T + 0.15 + 0.251), ClickMotif.STALE_CAPTURE)

    def test_other_guards_still_apply_to_the_one_pass_flow(self):
        self.assertRefused(self.go(cursor=cursor_at(1)), ClickMotif.CURSOR_OUTSIDE_CELL)
        self.assertRefused(self.go(cursor=CursorState(False, None)), ClickMotif.CURSOR_HIDDEN)
        closed = one_pass()
        closed[1] = dataclasses.replace(closed[1], interface=Interface.PAUSE)
        self.assertRefused(self.go(closed), ClickMotif.INTERFACE_CLOSED)
        shifted = one_pass()
        shifted[2] = dataclasses.replace(shifted[2], menu_fingerprint="chest-27-s3")
        self.assertRefused(self.go(shifted), ClickMotif.FRAMES_DISCORDANT)
        elsewhere = one_pass()
        elsewhere[1] = dataclasses.replace(elsewhere[1], cursor_xy=AWAY)
        self.assertRefused(self.go(elsewhere), ClickMotif.CURSOR_OUTSIDE_CELL)


class TestPluginMenus(ClickCase):
    def test_unknown_title_refused_by_default(self):
        self.assertRefused(self.decide(obs=observation(menu_reading=menu(title="Shop"))),
                           ClickMotif.PLUGIN_MENU_UNKNOWN)

    def test_unreadable_title_refused(self):
        broken = dataclasses.replace(menu(), title=bad(Quality.UNREADABLE))
        self.assertRefused(self.decide(obs=observation(menu_reading=broken)), ClickMotif.PLUGIN_MENU_UNKNOWN)

    def test_listed_title_accepted_with_standard_geometry(self):
        policy = ScreenPolicy(plugin_title_allowlist=frozenset({"Shop"}), require_parked_recheck=False)
        self.assertEqual(self.decide(obs=observation(menu_reading=menu(title="Shop")), policy=policy),
                         (True, ClickMotif.ALLOWED))

    def test_listed_title_refused_with_non_standard_geometry(self):
        policy = ScreenPolicy(plugin_title_allowlist=frozenset({"Shop"}), require_parked_recheck=False)
        skewed = tuple((x + (5 if i == 4 else 0), y) for i, (x, y) in enumerate(CENTERS))
        obs = observation(menu_reading=menu(title="Shop", centers=skewed))
        frame = confirmation(centers=skewed)
        self.assertRefused(self.decide(obs=obs, policy=policy, confirmations=[frame],
                                       tgt=ClickTarget(0, RECTS[0], CENTERS[0], THUMB)),
                           ClickMotif.GEOMETRY_NOT_STANDARD)

    def test_standard_title_with_odd_geometry_refused(self):
        compact = tuple((x // 2, y) for x, y in CENTERS)
        self.assertFalse(standard_container_geometry(menu(centers=compact).slots, 2))

    def test_geometry_matches_fixtures(self):
        self.assertTrue(standard_container_geometry(menu().slots, 2))
        big = fx.chest_frame(6, 3, 1920, 1080)
        slots = tuple(SlotReading(i, c, ok(None), ok(None)) for i, c in enumerate(big.truth["centers"]))
        self.assertTrue(standard_container_geometry(slots, 3))
        self.assertFalse(standard_container_geometry(slots, 2))
        self.assertFalse(standard_container_geometry(slots[:-1], 3))
        self.assertFalse(standard_container_geometry(slots, 0))

    def test_container_gap_is_13_and_tunable(self):
        slots = menu().slots
        self.assertTrue(standard_container_geometry(slots, 2, gap=13))
        self.assertFalse(standard_container_geometry(slots, 2, gap=14))
        shifted = tuple(SlotReading(i, (c[0], c[1] + (2 if i >= 27 else 0)), ok(None), ok(None))
                        for i, c in enumerate(CENTERS))
        self.assertFalse(standard_container_geometry(shifted, 2))  # 14 px d'écart : refusé par défaut
        self.assertTrue(standard_container_geometry(shifted, 2, gap=14))

    def test_unreadable_scale_refuses_menu(self):
        self.assertRefused(self.decide(prof=profile(gui_scale=bad(Quality.UNREADABLE))), ClickMotif.PROFILE_BLOCKED)


class TestCapabilityMask(unittest.TestCase):
    def names(self, removals):
        return {r.name for r in removals}

    def test_recouped_day_removes_only_sleep(self):
        self.assertEqual(self.names(capability_mask(observation(Interface.WORLD), profile())), {"sleep"})
        self.assertEqual(self.names(capability_mask(observation(), profile())), {"sleep"})
        context = observation_context(())
        self.assertEqual(context["mode"], "actions")
        self.assertEqual(set(context["available"]), set(RULES))

    def test_unknown_keys_removes_all_game_actions(self):
        removals = capability_mask(observation(Interface.WORLD), profile(key_codes=NOT_READ))
        self.assertEqual(self.names(removals), set(RULES))
        self.assertTrue(all(r.reason == ProfileReason.UNKNOWN_KEYS for r in removals))
        self.assertTrue(all(r.missing and r.restores for r in removals))
        self.assertEqual(observation_context(removals)["mode"], "observe_only")

    def test_unreadable_scale_and_unknown_format(self):
        scale = capability_mask(observation(), profile(gui_scale=bad(Quality.UNREADABLE)))
        self.assertEqual({r.reason for r in scale}, {ProfileReason.UNREADABLE_SCALE})
        fmt = capability_mask(observation(), profile(version=NOT_READ))
        self.assertEqual({r.reason for r in fmt}, {ProfileReason.UNKNOWN_FORMAT})

    def test_reduced_debug_info_is_observation_only(self):
        for prof, obs in ((profile(reduced_debug_info=ok(True, source=Source.CONFIG)), observation(Interface.WORLD)),
                          (profile(), observation(Interface.WORLD, problems=(Problem("reduced_debug_info", "xyz"),)))):
            removals = capability_mask(obs, prof)
            self.assertEqual(self.names(removals), set(RULES))
            self.assertEqual({r.reason for r in removals}, {CapabilityReason.REDUCED_DEBUG_INFO})
            self.assertEqual(observation_context(removals)["mode"], "observe_only")

    def test_f3_closed_masks_world_actions_and_reports_what_restores(self):
        obs = observation(Interface.WORLD, position=bad(Quality.MASKED), dimension=bad(Quality.MASKED))
        removals = capability_mask(obs, profile())
        self.assertEqual(self.names(removals), set(RULES))
        first = removals[0]
        self.assertEqual(first.reason, CapabilityReason.F3_CLOSED)
        self.assertEqual(first.missing, ("position", "dimension"))
        self.assertIn("F3", first.restores)

    def test_target_fields_only_remove_target_actions(self):
        obs = observation(Interface.WORLD, target_type=bad(Quality.MASKED), empty_hands=bad(Quality.UNREADABLE))
        removals = capability_mask(obs, profile())
        self.assertEqual(self.names(removals), {"open", "sleep"})
        self.assertEqual(removals[0].reason, CapabilityReason.UNREADABLE)  # le pire motif l'emporte
        self.assertEqual(observation_context(removals)["mode"], "actions")

    def test_unknown_hands_under_a_menu_keep_close_and_transfer_but_remove_open_and_sleep(self):
        for quality in (Quality.MASKED, Quality.UNREADABLE):
            removals = capability_mask(observation(empty_hands=bad(quality)), profile())
            self.assertEqual(self.names(removals), {"open", "sleep"})

    def test_unreadable_slot_removes_transfer_only(self):
        removals = capability_mask(observation(menu_reading=menu(unreadable=True)), profile())
        self.assertEqual(self.names(removals), {"sleep", "transfer_exact"})
        self.assertEqual(removals[-1].missing, ("menu.slots",))

    def test_unidentified_pile_keeps_transfer_only_with_thumbnails_and_an_unread_slot_still_removes_it(self):
        # Lot ID3 : case occupée, quantité lue, objet inconnu, vignette lue = pile non identifiée (case lue).
        reading = menu()
        slots = list(reading.slots)
        slots[1] = dataclasses.replace(slots[1], item=bad(Quality.UNREADABLE), count=ok(5))
        reading = dataclasses.replace(reading, slots=tuple(slots))
        obs = observation(menu_reading=reading)
        self.assertEqual(self.names(capability_mask(obs, profile())), {"sleep", "transfer_exact"})  # sans gabarits
        self.assertEqual(self.names(capability_mask(obs, profile(), thumbnails={1: "abc"})), {"sleep"})
        self.assertEqual(self.names(capability_mask(obs, profile(), thumbnails={})), {"sleep", "transfer_exact"})
        unread = list(slots)
        unread[2] = dataclasses.replace(unread[2], item=bad(Quality.UNREADABLE), count=bad(Quality.UNREADABLE))
        both = observation(menu_reading=dataclasses.replace(reading, slots=tuple(unread)))
        removals = capability_mask(both, profile(), thumbnails={1: "abc", 2: "def"})
        self.assertEqual(self.names(removals), {"sleep", "transfer_exact"})
        self.assertEqual(removals[-1].missing, ("menu.slots",))

    def test_unknown_chest_identity_removes_transfer_only(self):
        broken = dataclasses.replace(menu(), open_chest=bad(Quality.UNREADABLE, T))
        removals = capability_mask(observation(menu_reading=broken), profile())
        self.assertEqual((self.names(removals), removals[-1].missing),
                         ({"sleep", "transfer_exact"}, ("menu.open_chest",)))

    def test_unconfirmed_phase_only_removes_phase_dependent_capabilities(self):
        for phase, tick in ((bad(Quality.MASKED), NOT_READ),
                            (ok("nuit", source=Source.DERIVED), ok(3000, source=Source.DERIVED)),
                            (ok("jour", source=Source.DERIVED), ok(14000, source=Source.DERIVED))):
            obs = observation(phase=phase, day_tick=tick)
            removals = capability_mask(obs, profile())
            self.assertEqual(self.names(removals), {"walk", "open", "sleep", "transfer_exact"})
            self.assertEqual(next(r for r in removals if r.name == "sleep").missing, ("phase", "day_tick"))
        confirmed = observation(phase=ok("nuit", source=Source.DERIVED),
                                day_tick=ok(14000, source=Source.DERIVED))
        self.assertEqual(self.names(capability_mask(confirmed, profile())), {"open", "transfer_exact"})

    def test_without_required_day_phase_alone_no_longer_removes_walk_open_or_transfer(self):
        masked = observation(phase=bad(Quality.MASKED), day_tick=NOT_READ)
        for flag in (True, None):  # explicite et valeur par défaut : inchangé
            kwargs = {} if flag is None else {"require_day": flag}
            self.assertEqual(self.names(capability_mask(masked, profile(), **kwargs)),
                             {"walk", "open", "sleep", "transfer_exact"})
        removals = capability_mask(masked, profile(), require_day=False)
        self.assertEqual(self.names(removals), {"sleep"})
        self.assertEqual(next(iter(removals)).missing, ("phase", "day_tick"))
        night = observation(phase=ok("nuit", source=Source.DERIVED), day_tick=ok(14000, source=Source.DERIVED))
        self.assertEqual(self.names(capability_mask(night, profile(), require_day=False)), set())
        # Les autres motifs subsistent : cible illisible ou profil bloquant.
        self.assertIn("open", self.names(capability_mask(
            observation(phase=bad(Quality.MASKED), day_tick=NOT_READ, target_block=bad(Quality.MASKED)),
            profile(), require_day=False)))
        blocked = capability_mask(observation(Interface.WORLD), profile(key_codes=NOT_READ), require_day=False)
        self.assertEqual(self.names(blocked), self.names(capability_mask(
            observation(Interface.WORLD), profile(key_codes=NOT_READ))))
        self.assertIn("open", self.names(blocked))
        self.assertEqual(observation_context((), require_day=False)["require_day"], False)
        self.assertNotIn("require_day", observation_context(()))

    def test_pause_chat_and_minimized_remove_everything(self):
        for interface in (Interface.PAUSE, Interface.CHAT, Interface.OTHER_SCREEN):
            removals = capability_mask(observation(interface), profile())
            self.assertEqual({r.reason for r in removals}, {CapabilityReason.UNSUPPORTED_INTERFACE})
        removals = capability_mask(observation(Interface.WORLD, win=fx.window(minimized=True)), profile())
        self.assertEqual({r.reason for r in removals}, {CapabilityReason.WINDOW_MINIMIZED})
        unknown = dataclasses.replace(observation(Interface.WORLD), interface=NOT_READ)
        self.assertEqual({r.reason for r in capability_mask(unknown, profile())},
                         {CapabilityReason.INTERFACE_UNREADABLE})

    def test_blocking_problem_removes_everything(self):
        obs = observation(Interface.WORLD, problems=(Problem("stale", "position"),))
        self.assertEqual({r.reason for r in capability_mask(obs, profile())}, {CapabilityReason.STALE})

    def test_context_is_json_serialisable_and_additive(self):
        import json
        removals = capability_mask(observation(Interface.WORLD), profile(key_codes=NOT_READ))
        context = observation_context(removals)
        self.assertEqual(json.loads(json.dumps(context)), context)
        self.assertEqual(set(context["removed"][0]), {"name", "missing", "reason", "restores"})

    def test_mask_is_recomputed_when_f3_reopens(self):
        closed = observation(Interface.WORLD, position=bad(Quality.MASKED))
        self.assertTrue(capability_mask(closed, profile()))
        self.assertEqual(self.names(capability_mask(observation(Interface.WORLD), profile())), {"sleep"})


if __name__ == "__main__":
    unittest.main()
