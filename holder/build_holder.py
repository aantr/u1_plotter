"""Export the U1 pen holder, fitting gauge, and barrel stop with OpenCascade."""

import argparse
from math import cos, pi, radians, sin, sqrt
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon, BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

HEIGHT = 16.0
PEN_Y = 16.0
BORE_ALLOWANCE = 0.6
BARREL_STOP_HEIGHT = 7.0
COVER_SCREW_OFFSET_X = 15.5
COVER_SCREW_Y = -18.0
COVER_ACCESS_RADIUS = 7.6
COVER_ACCESS_WALL = 3.0


def prism(points, vector):
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(*vector)).Shape()


def cylinder(origin, direction, radius, length):
    axis = gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction))
    return BRepPrimAPI_MakeCylinder(axis, radius, length).Shape()


def cut(part, tool):
    return BRepAlgoAPI_Cut(part, tool).Shape()


def horizontal_hole(start_x, y, z, radius, length):
    # A peaked roof keeps each top layer within a 45 degree overhang.
    points = [
        (start_x, y + radius * cos(radians(a)), z + radius * sin(radians(a)))
        for a in range(135, 406, 5)
    ]
    points.append((start_x, y, z + radius * sqrt(2)))
    return prism(points, (length, 0, 0))


def clamp(gap, pen_diameter=None, edge_height=None):
    half = gap / 2
    left = -half - 5
    right = half + 7
    # A 2 mm space behind the head takes two protective contact pads.
    outline = [
        (left, -11), (left + 1, -12), (-half - 1, -12), (-half, -11),
        (-half, 0), (half, 0), (half, -11), (half + 1, -12),
        (right - 1, -12), (right, -11), (right, 4), (right - 1, 5),
    ]
    if pen_diameter is not None:
        outline.extend([(16, 5), (7, 12), (7, PEN_Y), (-7, PEN_Y), (-7, 12), (-16, 5)])
    outline.extend([(left + 1, 5), (left, 4)])
    part = prism([(x, y, 0) for x, y in outline], (0, 0, HEIGHT))
    part = cut(part, horizontal_hole(half - 1, -6, HEIGHT / 2, 2.2, 9))

    # Insert a standard M4 hex nut from the inside of the jaw.
    nut_radius = 7.4 / sqrt(3)
    pocket = [
        (half - 1, -6 + nut_radius * sin(radians(a)), HEIGHT / 2 + nut_radius * cos(radians(a)))
        for a in range(0, 360, 60)
    ]
    part = cut(part, prism(pocket, (4.4, 0, 0)))
    if pen_diameter is not None:
        bore = (pen_diameter + BORE_ALLOWANCE) / 2
        guide = cylinder((0, PEN_Y, 0), (0, 0, 1), bore + 3.5, HEIGHT)
        part = BRepAlgoAPI_Fuse(part, guide).Shape()
        part = cut(part, cylinder((0, PEN_Y, -1), (0, 0, 1), bore, HEIGHT + 2))
    if edge_height is not None:
        part = invert_clamp(with_lower_stops(part, half, edge_height))
    return part


def with_lower_stops(part, half_gap, edge_height):
    # Lower L-shaped lands follow the outside corners in XY. They end above the
    # lower rim because the stock duct occupies the space underneath the head.
    stop_bottom = 4 - edge_height
    inner = half_gap - 6
    outer = half_gap + 5
    profile = [
        (inner, 0), (half_gap, 0), (half_gap, -6), (outer - 1, -6),
        (outer, -5), (outer, 3), (outer - 1, 4), (inner + 1, 4), (inner, 3),
    ]
    for side in (-1, 1):
        leg = prism([(side * x, y, stop_bottom) for x, y in profile], (0, 0, 2 - stop_bottom))
        part = BRepAlgoAPI_Fuse(part, leg).Shape()
    return part


def invert_clamp(part):
    # For the low clamp, the broad upper face goes on the build plate.
    rotation = gp_Trsf()
    rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, HEIGHT / 2), gp_Dir(1, 0, 0)), pi)
    return BRepBuilderAPI_Transform(part, rotation, True).Shape()


def window_frame(gap, pen_diameter, edge_height, head_height):
    """Build the taller holder in a rear-facing frame above the fan-side rim."""
    half = gap / 2
    mirror = gp_Trsf()
    mirror.SetMirror(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)))
    part = BRepBuilderAPI_Transform(clamp(gap, pen_diameter), mirror, True).Shape()
    # The screw moves to the opposite jaw so the fan-side jaw can be short.
    relief = BRepPrimAPI_MakeBox(gp_Pnt(half - 0.1, -13, -1), 10, 7.6, HEIGHT + 2).Shape()
    part = cut(part, relief)
    part = with_lower_stops(part, half, edge_height)

    # This toe follows the solid rear-side lip outside the fan aperture. The
    # opposite screw pushes the head towards it, instead of into the vent.
    toe_bottom = 8 - edge_height
    toe_profile = [
        (half - 1.55, -9.7), (half - 0.7, -10.5), (half + 1.8, -10.5),
        (half + 1.8, -2.8), (half - 1.55, -2.8),
    ]
    toe = prism([(x, y, toe_bottom) for x, y in toe_profile], (0, 0, 11))
    part = BRepAlgoAPI_Fuse(part, toe).Shape()

    # The rail sits outside the rear motor. Leave the center clear for PTFE
    # and USB, with an uninterrupted ring around the No. 3 screw access.
    cover_z = head_height - edge_height + 2.2
    for side in (-1, 1):
        rail_outline = [(half - 5.5, 0.3), (half + 4.5, 0.3), (half + 4.5, 6.8),
                        (half + 2.5, 8), (half - 5.5, 8)]
        tongue_outline = [(half - 13, -15), (half - 11, -16), (half + 2.5, -16),
                          (half + 4.5, -14), (half + 4.5, 6.8), (half + 2.5, 8),
                          (half - 5.5, 8), (half - 5.5, 0), (half - 13, -3)]
        rail = prism([(side * x, y, HEIGHT - 2) for x, y in rail_outline],
                     (0, 0, cover_z + 1 - (HEIGHT - 2)))
        tongue = prism([(side * x, y, cover_z) for x, y in tongue_outline], (0, 0, 4.2))
        screw_x = COVER_SCREW_OFFSET_X * side
        if side == -1:
            ring = cylinder(
                (screw_x, COVER_SCREW_Y, cover_z), (0, 0, 1),
                COVER_ACCESS_RADIUS + COVER_ACCESS_WALL, 4.2,
            )
            tongue = BRepAlgoAPI_Fuse(tongue, ring).Shape()
        tongue = cut(
            tongue,
            cylinder((screw_x, COVER_SCREW_Y, cover_z - 1), (0, 0, 1), COVER_ACCESS_RADIUS, 7),
        )
        part = BRepAlgoAPI_Fuse(part, rail).Shape()
        part = BRepAlgoAPI_Fuse(part, tongue).Shape()

    # Keep the pen bore vertical. Supports can be painted beneath the crossbar
    # and roof tongues, away from the bore and the contact toe.
    lift = gp_Trsf()
    lift.SetTranslation(gp_Vec(0, 0, edge_height - 4))
    return BRepBuilderAPI_Transform(part, lift, True).Shape()


def barrel_stop(pen_diameter, *, insert_bore=None, insert_depth=3.3, sloped_seat_rear_limit=None):
    height = BARREL_STOP_HEIGHT
    bore = (pen_diameter + 0.35) / 2
    outer_radius = bore + 3
    # The insert ear is wider so the seat leaves a load-bearing shoulder.
    ear_end = 4.5 if insert_bore is None else 6.5
    blank_height = height
    if sloped_seat_rear_limit is not None:
        # The flat upper face sits on the print bed. In service the seat
        # faces down, with its 45-degree slope matching the pen guide.
        seat_start_y = -min(outer_radius, sloped_seat_rear_limit)
        seat_min_thickness = 2.0
        seat_center_z = seat_min_thickness - seat_start_y
        seat_end_y = 2.5
        blank_height = seat_center_z + seat_end_y
    ring = cylinder((0, 0, 0), (0, 0, 1), outer_radius, blank_height)
    ears = BRepPrimAPI_MakeBox(gp_Pnt(-4.5, bore, 0), ear_end + 4.5, 7, blank_height).Shape()
    part = BRepAlgoAPI_Fuse(ring, ears).Shape()
    if sloped_seat_rear_limit is not None:
        outside_y = -outer_radius - 1
        start_x = min(-outer_radius, -4.5) - 1
        end_x = max(outer_radius, ear_end) + 1
        slope = [(outside_y, -1), (seat_start_y, -1), (seat_start_y, seat_min_thickness),
                 (seat_end_y, blank_height), (outside_y, blank_height)]
        part = cut(part, prism([(start_x, y, z) for y, z in slope], (end_x - start_x, 0, 0)))
    part = cut(part, cylinder((0, 0, -1), (0, 0, 1), bore, blank_height + 2))
    slit = BRepPrimAPI_MakeBox(gp_Pnt(-0.8, 0, -1), 1.6, bore + 8, blank_height + 2).Shape()
    part = cut(part, slit)
    part = cut(part, horizontal_hole(-5, bore + 4, height / 2, 1.65, ear_end + 5.5))
    if insert_bore is not None:
        seat = horizontal_hole(
            ear_end - insert_depth, bore + 4, height / 2, insert_bore / 2, insert_depth + 0.5,
        )
        part = cut(part, seat)
    return part


def lower_pen_ring(pen_diameter, *, insert_bore, insert_depth):
    part = barrel_stop(pen_diameter, insert_bore=insert_bore, insert_depth=insert_depth)
    bore = (pen_diameter + 0.35) / 2
    height = BARREL_STOP_HEIGHT
    for side in (-1, 1):
        # Keep the original clamp bore and slot. Widen only the two pad seats.
        outline = [
            (0.25, -2.85), (3.6, -2.85), (4.1, -2.35),
            (4.1, 2.35), (3.6, 2.85), (0.25, 2.85),
        ]
        seat = prism([(side * (bore + offset), y, 0) for offset, y in outline], (0, 0, height))
        part = BRepAlgoAPI_Fuse(part, seat).Shape()

        # The straight-walled pocket grips a nominal 2 x 4 mm pad. A short
        # chamfer at the opening helps start the pad without folding its edge.
        center = side * (bore + 1.95)
        pocket = BRepOffsetAPI_ThruSections(True, True)
        for z, width, length in ((height - 1.8, 1.9, 3.9), (height - 0.2, 1.9, 3.9),
                                 (height, 2.3, 4.3), (height + 0.1, 2.3, 4.3)):
            section = BRepBuilderAPI_MakePolygon()
            for dx, dy in ((-width / 2, -length / 2), (width / 2, -length / 2),
                           (width / 2, length / 2), (-width / 2, length / 2)):
                section.Add(gp_Pnt(center + dx, dy, z))
            section.Close()
            pocket.AddWire(section.Wire())
        pocket.Build()
        part = cut(part, pocket.Shape())
    return part


def export(shape, name, directory):
    unifier = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    unifier.Build()
    shape = unifier.Shape()
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    if not solids.More() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"{name}: invalid solid")
    solids.Next()
    if solids.More():
        raise ValueError(f"{name}: expected one solid")

    step = STEPControl_Writer()
    step.Transfer(shape, STEPControl_AsIs)
    if step.Write(str(directory / f"{name}.step")).value != 1:
        raise OSError(f"Could not write {name}.step")
    BRepMesh_IncrementalMesh(shape, 0.03, False, 0.1, False)
    stl = StlAPI_Writer()
    stl.ASCIIMode = False
    if not stl.Write(shape, str(directory / f"{name}.stl")):
        raise OSError(f"Could not write {name}.stl")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pen-diameter", type=float, default=8.0, help="barrel at the guide, mm")
    parser.add_argument("--jaw-gap", type=float, default=59.0, help="width between bare jaws, mm")
    parser.add_argument(
        "--edge-height", type=float,
        help="add lower stops; distance from the bottom of the clamp band to the head rim, mm",
    )
    parser.add_argument("--upper-frame", action="store_true", help="add top arms and a fan-side toe")
    parser.add_argument("--head-height", type=float, default=100, help="body height for the upper frame, mm")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    if not 6 <= args.pen_diameter <= 12 or not 54 <= args.jaw_gap <= 64:
        parser.error("expected pen diameter 6–12 mm and jaw gap 54–64 mm")
    if args.edge_height is not None and not 12 <= args.edge_height <= 30:
        parser.error("expected edge height 12–30 mm")
    if args.upper_frame and not 90 <= args.head_height <= 110:
        parser.error("expected head height 90–110 mm")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.upper_frame:
        edge_height = args.edge_height if args.edge_height is not None else 22
        export(window_frame(args.jaw_gap, None, edge_height, args.head_height), "U1_frame_fit", args.out)
        export(window_frame(args.jaw_gap, args.pen_diameter, edge_height, args.head_height),
               "U1_frame_holder", args.out)
    else:
        fit_name, holder_name = ("U1_edge_fit", "U1_edge_holder") if args.edge_height is not None else (
            "U1_clamp_fit", "U1_pen_holder",
        )
        export(clamp(args.jaw_gap, edge_height=args.edge_height), fit_name, args.out)
        export(clamp(args.jaw_gap, args.pen_diameter, args.edge_height), holder_name, args.out)
    export(barrel_stop(args.pen_diameter), "pen_stop", args.out)


if __name__ == "__main__":
    main()
