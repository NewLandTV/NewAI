"""Create an original unrigged U.A. concept mesh (meters, Y-up), without external packages."""
import argparse
from array import array
from collections import defaultdict
import json
from math import cos, pi, sin, sqrt
from pathlib import Path
import struct


PALETTE = {'silver': '#eeedf0', 'hair_shadow': '#c8c7cd', 'skin': '#efcbb2', 'jacket': '#7b878d',
           'trim': '#59636c', 'pants': '#41474d', 'boot': '#65615b', 'sole': '#383a3b', 'shirt': '#f4f0e8',
           'red': '#b73533', 'red_dark': '#872826', 'eye': '#393d45', 'lid': '#574848'}


def build(output):
    groups = defaultdict(list)

    def triangle(color, p, q, r):
        a = [q[i] - p[i] for i in range(3)]
        b = [r[i] - p[i] for i in range(3)]
        n = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
        mag = sqrt(sum(v*v for v in n))
        if mag > 1e-9:
            norm = tuple(v/mag for v in n)
            groups[color].extend((*vertex, *norm) for vertex in (p, q, r))

    def loft(color, rings, steps=20):
        points = [[(x + rx*cos(2*pi*i/steps), y, z + rz*sin(2*pi*i/steps)) for i in range(steps)]
                  for y, x, z, rx, rz in rings]
        for lower, upper in zip(points, points[1:]):
            for i in range(steps):
                j = (i+1) % steps
                triangle(color, lower[i], upper[i], lower[j])
                triangle(color, lower[j], upper[i], upper[j])
        for line, ring, bottom in ((points[0], rings[0], True), (points[-1], rings[-1], False)):
            center = (ring[1], ring[0], ring[2])
            for i in range(steps):
                j = (i+1) % steps
                triangle(color, center, line[i if bottom else j], line[j if bottom else i])

    def ellipsoid(color, x, y, z, rx, ry, rz, steps=20):
        loft(color, [(y+ry*sin(t*pi/12), x, z, rx*cos(t*pi/12), rz*cos(t*pi/12))
                     for t in range(-6, 7)], steps)

    # Torso, layered jacket, collar and head. The nose faces +Z.
    loft('jacket', [(.72, 0, -.006, .14, .087), (.80, 0, 0, .15, .091), (.93, 0, 0, .143, .083),
                    (1.10, 0, -.013, .158, .08), (1.18, 0, -.01, .178, .065), (1.24, 0, -.006, .098, .052)])
    ellipsoid('trim', 0, 1.157, -.069, .133, .074, .053)
    loft('shirt', [(.806, 0, .081, .043, .015), (1.08, 0, .079, .059, .016), (1.227, 0, .046, .057, .024)], 14)
    loft('skin', [(1.19, 0, 0, .049, .039), (1.33, 0, 0, .043, .044)], 20)
    loft('skin', [(1.237, 0, .026, .047, .042), (1.268, 0, .021, .069, .057), (1.325, 0, .017, .087, .075),
                  (1.389, 0, .009, .091, .077), (1.446, 0, 0, .078, .069), (1.479, 0, -.002, .045, .052),
                  (1.49, 0, -.005, .002, .002)], 32)
    ellipsoid('silver', 0, 1.408, -.030, .108, .128, .083, 30)
    ellipsoid('silver', -.070, 1.459, .053, .050, .061, .027)
    ellipsoid('silver', .008, 1.486, .055, .072, .039, .022)
    ellipsoid('hair_shadow', .078, 1.414, .028, .027, .094, .041)
    ellipsoid('silver', .087, 1.417, .038, .026, .098, .03)
    ellipsoid('silver', -.088, 1.394, .036, .025, .099, .032)
    ellipsoid('skin', 0, 1.337, .088, .010, .017, .017, 12)
    ellipsoid('lid', 0, 1.293, .077, .022, .003, .004, 12)
    for side in (-1, 1):
        ellipsoid('eye', side*.037, 1.367, .083, .018, .012, .006, 12)
        ellipsoid('shirt', side*.037-.003, 1.371, .089, .003, .003, .001, 8)
        loft('jacket', [(.79, side*.238, .013, .037, .038), (.86, side*.228, 0, .054, .046),
                        (1, side*.203, 0, .056, .053), (1.12, side*.174, 0, .060, .057),
                        (1.21, side*.142, -.003, .055, .055)], 18)
        loft('trim', [(.768, side*.241, .013, .034, .033), (.81, side*.233, .012, .039, .040)], 16)
        ellipsoid('skin', side*.249, .733, .016, .029, .060, .023, 14)
        loft('pants', [(.119, side*.095, -.002, .048, .043), (.225, side*.093, -.004, .055, .047),
                       (.410, side*.09, .006, .061, .052), (.57, side*.073, .004, .070, .065),
                       (.77, side*.067, -.006, .076, .072)], 20)
        ellipsoid('trim', side*.117, .581, .041, .037, .076, .024, 12)
        loft('boot', [(.025, side*.096, .030, .053, .083), (.065, side*.096, .032, .054, .084),
                      (.100, side*.095, .011, .050, .053), (.165, side*.095, -.005, .046, .041)], 18)
        loft('sole', [(.006, side*.096, .031, .051, .081), (.033, side*.096, .031, .055, .086)], 18)
        ellipsoid('red_dark', side*.033, 1.178, .093, .036, .025, .012, 12)
        loft('red', [(1.044 + (.024 if side > 0 else 0), side*.026, .094, .012, .003),
                     (1.13, side*.016, .103, .017, .006), (1.183, 0, .099, .018, .008)], 12)
    ellipsoid('red', 0, 1.18, .105, .018, .017, .010, 12)
    # Square embroidery on one tail, not a moving emitter.
    p, q, r, s = ((.018, 1.087, .104), (.028, 1.087, .104), (.028, 1.097, .104), (.018, 1.097, .104))
    triangle('shirt', p, q, r)
    triangle('shirt', p, r, s)

    def linear(hex_value):
        values = [int(hex_value[pos:pos+2], 16)/255 for pos in (1, 3, 5)]
        return [v/12.92 if v < .04045 else ((v+.055)/1.055)**2.4 for v in values] + [1]

    binary = bytearray()
    accessors, views, materials, primitives = [], [], [], []
    for color, vertices in groups.items():
        vertex_data = array('f', (v for vertex in vertices for v in vertex))
        if struct.pack('=I', 1)[0] == 0:
            vertex_data.byteswap()
        views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(vertex_data)*4,
                      'byteStride': 24, 'target': 34962})
        binary += vertex_data.tobytes()
        attributes = {}
        for name, offset in (('POSITION', 0), ('NORMAL', 12)):
            attr = {'bufferView': len(views)-1, 'byteOffset': offset, 'type': 'VEC3',
                    'componentType': 5126, 'count': len(vertices)}
            if offset == 0:
                attr.update(min=[min(v[i] for v in vertices) for i in range(3)],
                            max=[max(v[i] for v in vertices) for i in range(3)])
            attributes[name] = len(accessors)
            accessors.append(attr)
        primitives.append({'attributes': attributes, 'material': len(materials)})
        materials.append({'name': color, 'pbrMetallicRoughness': {'baseColorFactor': linear(PALETTE[color]),
                                                                 'metallicFactor': 0, 'roughnessFactor': .85}})
    document = {'asset': {'version': '2.0', 'generator': 'NewAI U.A. concept blockout'}, 'scene': 0,
                'scenes': [{'nodes': [0]}], 'nodes': [{'name': 'UA - unrigged concept', 'mesh': 0}],
                'meshes': [{'primitives': primitives}], 'accessors': accessors, 'bufferViews': views,
                'materials': materials, 'buffers': [{'byteLength': len(binary)}]}
    header = json.dumps(document, separators=(',', ':')).encode()
    header += b' ' * (-len(header) % 4)
    output.write_bytes(struct.pack('<4sII', b'glTF', 2, 28+len(header)+len(binary)) +
                       struct.pack('<I4s', len(header), b'JSON') + header +
                       struct.pack('<I4s', len(binary), b'BIN\0') + binary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
