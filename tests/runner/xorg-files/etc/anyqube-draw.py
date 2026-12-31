# SPDX-License-Identifier: GPL-2.0-or-later
"""Draws in Fedora, for check_disks.py. "pictures" makes three and draws again for each line of
input. "fill" makes pictures until there is no memory. Both keep them until the input ends."""
import ctypes
import sys

Id, Int, Pointer = ctypes.c_ulong, ctypes.c_int, ctypes.c_void_p
X = ctypes.CDLL("libX11.so.6")
errors = []


def call(name, *arguments, result=Int):
    """arguments: (type, value). Without the types, 64-bit pointers would be cut off."""
    function = getattr(X, name)
    function.restype, function.argtypes = result, [kind for kind, _ in arguments]
    return function(*(value for _, value in arguments))


display = Pointer, call("XOpenDisplay", (ctypes.c_char_p, b":0"), result=Pointer)
if not display[1]:
    sys.exit("no X server")
root = Id, call("XDefaultRootWindow", display, result=Id)


def picture(width, height):
    size = (Int, width), (Int, height), (Int, 24)
    made = Id, call("XCreatePixmap", display, root, *size, result=Id)
    call("XSync", display, (Int, 0))  # without an error handler, an error ends this program
    return made


def draw(target, seed, width, height):
    """Squares of 20 pixels, each with its own colour, so that a wrong place is noticed."""
    for y in range(0, height, 20):
        for x in range(0, width, 20):
            call("XSetForeground", display, pen, (Id, seed + y // 20 * 256 + x // 20))
            call("XFillRectangle", display, target, pen, *((Int, n) for n in (x, y, 20, 20)))


if sys.argv[1] == "pictures":
    a, b, c = picture(1000, 500), picture(1000, 300), picture(640, 480)
    pen = Pointer, call("XCreateGC", display, a, (Id, 0), (Pointer, None), result=Pointer)
    draw(a, 0xA10000, 1000, 500)
    draw(b, 0xB20000, 1000, 300)
    draw(c, 0xC30000, 640, 480)
    call("XCopyArea", display, a, b, pen, *((Int, n) for n in (110, 7, 200, 100, 33, 51)))
else:
    handler = ctypes.CFUNCTYPE(Int, Pointer, Pointer)(lambda *_: errors.append(1) or 0)
    call("XSetErrorHandler", (type(handler), handler), result=Pointer)
    for size in 1000, 30:  # the small ones take the rest, each a page
        errors.clear()
        while not errors:
            picture(size, size)
call("XSync", display, (Int, 0))
print("done", flush=True)
for line in sys.stdin:
    draw(a, 0xD40000, 1000, 500)
    call("XSync", display, (Int, 0))
    print("done", flush=True)
