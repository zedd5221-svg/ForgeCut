"""Real 3D: shapes, letters, pictures and models that turn in space, with light, depth and shadows.

`mesh.py` makes the shapes, `models.py` reads the files of the user, `render.py` draws them with the renderer of OpenCV,
and `skins.py` paints what they are made of. The effects that use this are in `fx/space.py`.
"""

from .. import fx  # noqa: E402, F401  its effects draw with this package, and this package with the tools of `fx`: so both are always loaded in the same order
