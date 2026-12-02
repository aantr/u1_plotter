"""Export the U1 holder fitted to the supplied right-toolhead scan."""

import argparse
from math import radians
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

from build_holder import BORE_ALLOWANCE, barrel_stop, cut, cylinder, export, horizontal_hole, lower_pen_ring, prism

# Coordinates are in the assembled orientation. Y points towards the motor.
# Positive Z points up on the printer and down during fabrication.
PIN_X = -14.7
PIN_Y = -8.9
PIN_DIAMETER = 5.0
PIN_LENGTH = 5.0
PIN_SHOULDER_Z = 81.3
ROOF = 82.9
TOP_Z = ROOF + 4.2
PEN_Y = 27.8
REAR_ARCH_CENTER_Z = 39.0
REAR_ARCH_INNER_Y = 14.15
REAR_ARCH_THICKNESS = 6.0
TOP_PAD_FRONT_Y = -5.0
TOP_BRIDGE_INSET = 2.0
TOP_BRIDGE_WIDTH = 5.0
TOP_BRIDGE_DROP = 1.5
LOCK_Y = -0.8
LOCK_Z = -1.8
PRESSURE_Y = -6.0
PRESSURE_Z = 14.0
INSERT_BORE = 3.8
INSERT_DEPTH = 3.3
JAW_INNER_X = 29.5
VENT_TIP_X = -20.6
VENT_OUTER_STOP_X = -23.65


def box(x, y, z, width, length, height):
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), width, length, height).Shape()


def inverted_for_printing(part, top_z):
    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, top_z / 2), gp_Dir(1, 0, 0)), radians(180))
    return BRepBuilderAPI_Transform(part, turn, True).Shape()


def print_horizontal_hole(start_x, y, z, radius, length):
    flip = gp_Trsf()
    flip.SetMirror(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)))
    hole = horizontal_hole(start_x, y, z, radius, length)
    return BRepBuilderAPI_Transform(hole, flip, True).Shape()


def frame(pen_diameter, with_pin=True, insert_bore=INSERT_BORE):
    # Bring the wall close to the round cover while clearing the protrusions
    # along the mounting path with blind cutouts on the inner face.
    arch_end_z = REAR_ARCH_CENTER_Z + JAW_INNER_X
    arch = [(-34.2, arch_end_z), (-JAW_INNER_X, arch_end_z),
            (0, REAR_ARCH_CENTER_Z), (JAW_INNER_X, arch_end_z),
            (34.2, arch_end_z), (34.2, 0), (-34.2, 0)]
    part = prism([(x, REAR_ARCH_INNER_Y, z) for x, z in arch], (0, REAR_ARCH_THICKNESS, 0))
    relief_opening_y = REAR_ARCH_INNER_Y - 0.5
    for x_min, x_max, clear_y, full_depth_z in (
        (-22.6, -13.5, 16.1, 37.2),
        (12.4, 22.2, 15.1, 37.6),
    ):
        # The 45-degree floor fills in gradually in the inverted print.
        profile = [
            (relief_opening_y, full_depth_z - (clear_y - relief_opening_y)),
            (clear_y, full_depth_z),
            (clear_y, arch_end_z + 1),
            (relief_opening_y, arch_end_z + 1),
        ]
        relief = prism([(x_min, y, z) for y, z in profile], (x_max - x_min, 0, 0))
        part = cut(part, relief)
    # The rear 45-degree incline reaches the outer face of the arch
    # at the joint, where the arch starts growing into the opening.
    rail_ramp_z = arch_end_z + (REAR_ARCH_INNER_Y + REAR_ARCH_THICKNESS - 17)
    for side in (-1, 1):
        front, base = (-7.2, -9.4) if side == -1 else (-11.5, 0)
        # Keep the inclines clear of the step in the scanned head cover.
        profile = [(10.5, ROOF + 1), (17, ROOF + 1), (17, rail_ramp_z), (23.2, rail_ramp_z - 6.2),
                   (23.2, 0), (3.2, 0), (3.2, base), (front, base),
                   (front, 34 + front - 10.5), (10.5, 34)]
        if side == 1:
            profile.pop(6)
        rail = prism([(side * JAW_INNER_X, y, z) for y, z in profile], (side * 7, 0, 0))
        part = BRepAlgoAPI_Fuse(part, rail).Shape()
    # The top pads and their connecting bridge form the print bed footprint.
    # The pin and the contact rib grow upwards from that face when printed.
    top_profile = [(-36.5, 17), (-36.5, -5), (-19, -12.8), (-12.2, -12.8),
                   (-10.8, -10.2), (-12.2, -5), (-22, 2), (-22, 17)]
    top = prism([(x, y, ROOF) for x, y in top_profile], (0, 0, 4.2))
    part = BRepAlgoAPI_Fuse(part, top).Shape()
    part = BRepAlgoAPI_Fuse(part, box(22, TOP_PAD_FRONT_Y, ROOF, 14.5, 22, 4.2)).Shape()
    bridge_y = TOP_PAD_FRONT_Y + TOP_BRIDGE_INSET
    bridge_z = ROOF - TOP_BRIDGE_DROP
    bridge = box(-22.5, bridge_y, bridge_z, 45, TOP_BRIDGE_WIDTH, TOP_Z - bridge_z)
    part = BRepAlgoAPI_Fuse(part, bridge).Shape()
    axis = (0, 0, 1)
    boss_base = cylinder((PIN_X, PIN_Y, ROOF), axis, 3.7, 4.2)
    shoulder = cylinder((PIN_X, PIN_Y, PIN_SHOULDER_Z), axis, 3.5, ROOF - PIN_SHOULDER_Z + 1)
    part = BRepAlgoAPI_Fuse(part, boss_base).Shape()
    part = BRepAlgoAPI_Fuse(part, shoulder).Shape()
    if with_pin:
        pin = cylinder((PIN_X, PIN_Y, PIN_SHOULDER_Z - PIN_LENGTH), axis, PIN_DIAMETER / 2, PIN_LENGTH)
        part = BRepAlgoAPI_Fuse(part, pin).Shape()

    if pen_diameter is not None:
        bore = (pen_diameter + BORE_ALLOWANCE) / 2
        outside_radius = bore + 3.5
        back = PEN_Y + outside_radius
        root_y = REAR_ARCH_INNER_Y + REAR_ARCH_THICKNESS - 0.4
        root_z = 25.5 + (23.2 - root_y)
        arm = [(root_y, 0), (back, 0), (back, root_z - (back - root_y)), (root_y, root_z)]
        ramp = prism([(-outside_radius, y, z) for y, z in arm], (2 * outside_radius, 0, 0))
        guide = cylinder((0, PEN_Y, 0), (0, 0, 1), outside_radius, 26)
        web = box(-outside_radius, root_y, 0, 2 * outside_radius, PEN_Y - root_y, root_z)
        outline = BRepAlgoAPI_Fuse(guide, web).Shape()
        ramp = BRepAlgoAPI_Common(ramp, outline).Shape()
        part = BRepAlgoAPI_Fuse(part, ramp).Shape()
        part = cut(part, cylinder((0, PEN_Y, -1), (0, 0, 1), bore, 28))

    # Heat-set the two inserts from the inner faces of the jaws. Both
    # seats step down to M3 screw clearance and have 45-degree roofs.
    part = cut(part, box(-38, -7.35, -10, 9, 3.1, 13.5))
    part = cut(part, print_horizontal_hole(-37, LOCK_Y, LOCK_Z, 1.7, 9))
    latch_seat = print_horizontal_hole(
        -JAW_INNER_X - INSERT_DEPTH, LOCK_Y, LOCK_Z, insert_bore / 2, INSERT_DEPTH + 0.5,
    )
    part = cut(part, latch_seat)
    part = cut(part, print_horizontal_hole(28.5, PRESSURE_Y, PRESSURE_Z, 1.7, 9))
    pressure_seat = print_horizontal_hole(
        JAW_INNER_X - 0.5, PRESSURE_Y, PRESSURE_Z, insert_bore / 2, INSERT_DEPTH + 0.5,
    )
    return cut(part, pressure_seat)


def vent_latch():
    # The broad external step limits penetration. Only the narrow tip reaches
    # the fan opening. Slide it in from the side after the frame is on the head.
    profile = [
        (-40, -10.5), (-38, -11.3), (VENT_TIP_X - 0.6, -11.3),
        (VENT_TIP_X, -10.7), (VENT_TIP_X, -9.5), (VENT_TIP_X - 0.6, -8.9),
        (VENT_OUTER_STOP_X, -8.9), (VENT_OUTER_STOP_X, -4.6), (-29.7, -4.6),
        (-29.7, -7.65), (-36.5, -7.65), (-36.5, 2.5), (-40, 2.5),
    ]
    part = prism([(x, y, -6.5) for x, y in profile], (0, 0, 9.4))
    hole = print_horizontal_hole(-41, LOCK_Y - 2.0, LOCK_Z, 1.8, 6)
    return cut(part, hole)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pen-diameter", type=float, default=8)
    parser.add_argument("--insert-bore", type=float, default=INSERT_BORE,
                        help="nominal heat-set insert hole diameter, mm")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "scanned-fit")
    parser.add_argument("--lower-ring-only", action="store_true", help="export the lower clamp with rubber pad pockets")
    args = parser.parse_args()
    if not 6 <= args.pen_diameter <= 12:
        parser.error("expected a pen diameter from 6 to 12 mm")
    if not 3.5 <= args.insert_bore <= 4.1:
        parser.error("expected an insert hole diameter from 3.5 to 4.1 mm")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.lower_ring_only:
        lower_ring = lower_pen_ring(args.pen_diameter, insert_bore=args.insert_bore, insert_depth=INSERT_DEPTH)
        export(lower_ring, "pen_lower_ring", args.out)
        return
    export(inverted_for_printing(frame(None, insert_bore=args.insert_bore), TOP_Z),
           "U1_scan_fit", args.out)
    export(inverted_for_printing(frame(args.pen_diameter, insert_bore=args.insert_bore), TOP_Z),
           "U1_scan_holder", args.out)
    export(inverted_for_printing(vent_latch(), 2.9), "U1_vent_latch", args.out)
    ring_rear_limit = PEN_Y - (REAR_ARCH_INNER_Y + REAR_ARCH_THICKNESS) - 0.3
    stop = barrel_stop(
        args.pen_diameter, insert_bore=args.insert_bore, insert_depth=INSERT_DEPTH,
        sloped_seat_rear_limit=ring_rear_limit,
    )
    export(stop, "pen_stop", args.out)


if __name__ == "__main__":
    main()
