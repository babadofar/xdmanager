"""KORG minilogue xd Sound Librarian files (.mnlgxdlib / .mnlgxdprog / .mnlgxdpreset).

All are ZIP archives indexed by FileInformation.xml; each program is a raw
1024-byte ``Prog_NNN.prog_bin`` plus an XML ``Prog_NNN.prog_info``.
Format per community reverse engineering (loguetools, isnotinvain/minilogue-xd-util).
"""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile

from .program import Program
from . import sysex

PROG_INFO = (
    '<?xml version="1.0" encoding="UTF-8"?>\n\n'
    "<xd_ProgramInformation>\n  <Programmer></Programmer>\n  <Comment></Comment>\n"
    "</xd_ProgramInformation>\n"
)


def read_librarian(raw: bytes) -> list[Program]:
    """Programs from a librarian zip, in file order."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as e:
        raise ValueError("not a KORG librarian file (not a zip)") from e
    names = z.namelist()
    bins: list[str] = []
    if "FileInformation.xml" in names:
        root = ET.fromstring(z.read("FileInformation.xml"))
        bins = [e.text for e in root.iter("ProgramBinary") if e.text]
    if not bins:  # fall back to filename order
        bins = sorted(n for n in names if n.endswith(".prog_bin"))
    progs = []
    for b in bins:
        data = z.read(b)
        progs.append(Program(data))
    if not progs:
        raise ValueError("no programs found in librarian file")
    return progs


def write_librarian(programs: list[Program], favorites: list[int] | None = None) -> bytes:
    """Build a .mnlgxdlib (or a .mnlgxdprog when given one program)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        root = ET.Element("KorgMSLibrarian_Data")
        ET.SubElement(root, "Product").text = "minilogue xd"
        contents = ET.SubElement(root, "Contents", {
            "NumProgramData": str(len(programs)),
            "NumPresetInformation": "0",
            "NumTuneScaleData": "0",
            "NumTuneOctData": "0",
            "NumFavoriteData": "1" if favorites is not None else "0",
        })
        if favorites is not None:
            fd = ET.SubElement(contents, "FavoriteData")
            ET.SubElement(fd, "File").text = "FavoriteData.fav_data"
            z.writestr("FavoriteData.fav_data", _favorites_xml(favorites))
        for i, p in enumerate(programs):
            pd = ET.SubElement(contents, "ProgramData")
            ET.SubElement(pd, "Information").text = f"Prog_{i:03d}.prog_info"
            ET.SubElement(pd, "ProgramBinary").text = f"Prog_{i:03d}.prog_bin"
            z.writestr(f"Prog_{i:03d}.prog_info", PROG_INFO)
            z.writestr(f"Prog_{i:03d}.prog_bin", bytes(p.data))
        ET.indent(root)
        z.writestr("FileInformation.xml",
                   '<?xml version="1.0" encoding="UTF-8"?>\n\n' + ET.tostring(root, encoding="unicode") + "\n")
    return buf.getvalue()


def _favorites_xml(favs: list[int]) -> str:
    favs = (list(favs) + [0] * 16)[:16]
    banks = "".join(
        "  <Bank>\n" + "".join(f"    <Data>{n}</Data>\n" for n in favs[b * 8 : b * 8 + 8]) + "  </Bank>\n"
        for b in range(2)
    )
    return f'<?xml version="1.0" encoding="UTF-8"?>\n\n<xd_Favorite>\n{banks}</xd_Favorite>\n'


def programs_from_file(raw: bytes) -> list[Program]:
    """Any supported file: librarian zip or .syx (possibly many dumps)."""
    if raw[:2] == b"PK":
        return read_librarian(raw)
    progs = []
    for chunk in raw.split(b"\xf0")[1:]:
        r = sysex.parse(chunk.split(b"\xf7")[0])
        if r and r.function in (sysex.PROGRAM_DUMP, sysex.CURRENT_PROGRAM_DUMP):
            progs.append(Program(r.data))
    if not progs:
        raise ValueError("no minilogue xd programs found in file")
    return progs
