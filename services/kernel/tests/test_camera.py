from __future__ import annotations

import math

from kernel import evaluate
from kernel.camera import PITCHES, YAWS, choose_camera, clearance, edges_of, project, toward_viewer

P01 = {
    "pts": {"A": (0, 0, 0), "B": (2, 0, 0), "C": (2, 2, 0), "D": (0, 2, 0), "P": (0, 0, 2), "O": (1, 1, 0),
            "E": (4 / 3, 4 / 3, 2 / 3)},
    "faces": [["A", "D", "C", "B"], ["P", "A", "B"], ["P", "B", "C"], ["P", "C", "D"], ["P", "D", "A"]],
    "segs": {"AC": ("A", "C"), "BD": ("B", "D"), "BE": ("B", "E"), "DE": ("D", "E")},
}


def test_projection_formula():
    """docs/handoff/WP0.md §4: x' = x cosψ − y sinψ, y' = x sinψ + y cosψ, sy = y' sinθ + z cosθ."""
    assert project((1, 2, 3), 0, 0) == (1.0, 3.0)
    sx, sy = project((1, 0, 0), 90, 0)
    assert abs(sx) < 1e-12 and abs(sy) < 1e-12  # +x points away from the viewer at yaw 90
    sx, sy = project((0, 1, 0), 0, 30)
    assert abs(sx) < 1e-12 and abs(sy - 0.5) < 1e-12
    sx, sy = project((1, 2, 3), -12, 18)
    c, s = math.cos(math.radians(-12)), math.sin(math.radians(-12))
    assert abs(sx - (c - 2 * s)) < 1e-12
    assert abs(sy - ((s + 2 * c) * math.sin(math.radians(18)) + 3 * math.cos(math.radians(18)))) < 1e-12
    assert toward_viewer((0, -1, 0), 0, 18) > 0 > toward_viewer((0, 1, 0), 0, 18)  # viewer is on the −y side
    assert toward_viewer((0, 0, 1), 0, 18) > 0  # and above


def test_edges_come_from_the_face_table():
    e = {frozenset(x) for x in edges_of(P01["faces"])}
    assert e == {frozenset(x) for x in ("AB", "BC", "CD", "DA", "PA", "PB", "PC", "PD")}


def test_overlaps_score_zero():
    assert clearance(**P01, yaw=0, pitch=18) < 1e-9  # looking along +y: AD collapses onto A, PA hides nothing…
    assert clearance(**P01, yaw=-28, pitch=18) < 0.02  # MVP-ARCH §4.4's example view: O lands on PB
    assert clearance(**P01, yaw=-12, pitch=18) > 0.09  # the golden view is clear


def test_chosen_view_is_clear_and_reproducible():
    cam = choose_camera(**P01)
    assert cam == choose_camera(**P01)
    assert cam["yaw"] in YAWS and cam["pitch"] in PITCHES
    best = max(clearance(**P01, yaw=y, pitch=p) for y in YAWS for p in PITCHES)
    got = clearance(**P01, yaw=cam["yaw"], pitch=cam["pitch"])
    assert got >= 0.09 or got >= 0.9 * best
    assert cam == {"yaw": -12.0, "pitch": 18.0}  # same as fixtures/golden/p01.kernel.json


def test_prefers_constructed_points_on_front_faces(golden):
    """p02: M sits on face BCC1B1, so the camera turns that face towards the viewer."""
    r = evaluate(golden("p02.scene.json"))
    f, cam = r.fig, r.fig.camera
    n = [a - b for a, b in zip(f.pts["C"], f.pts["A"])]  # outward normal of BCC1B1 is along (1,1,0)
    assert toward_viewer((1, 1, 0), cam.yaw, cam.pitch) > 0
    assert clearance(f.pts, f.faces, f.segs, cam.yaw, cam.pitch) > 0.09
    assert n == [0.0, 2.0, 0.0]


def test_plain_solid_gets_the_textbook_view(scene):
    r = evaluate(scene("solid cube base=square(A,B,C,D; side=2) top=A1,B1,C1,D1"))
    assert (r.fig.camera.yaw, r.fig.camera.pitch) == (-24.0, 18.0)


def test_every_template_gets_a_clear_view(scene):
    for text in (
        "solid pyramid apex=P base=regtri(A,B,C; side=2) over=center height=3",
        "solid pyramid apex=P base=rect(A,B,C,D; AB=4, AD=1) over=A height=1",
        "solid prism base=regtri(A,B,C; side=2) top=A1,B1,C1 height=5",
        "solid cuboid base=rect(A,B,C,D; AB=1, AD=4) top=A1,B1,C1,D1 height=1\nlet M = mid(A,C1)\nseg AC1 BD1",
    ):
        f = evaluate(scene(text)).fig
        assert clearance(f.pts, f.faces, f.segs, f.camera.yaw, f.camera.pitch) > 0.03, text
