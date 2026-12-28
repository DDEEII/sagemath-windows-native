"""Enable Unicode file names for the unsigned GAP and GP command-line kernels.

Change only manifest resource 1 in a new copy. Pin the inputs to the tested
MinGW builds. Keep the complete symbol table and every non-resource section.
Requires pefile. Invoke from the workspace root with the other native builds.
"""

import argparse
import hashlib
import struct
from pathlib import Path

import pefile

BASE_SHA256 = "9debdf4ad6f3f4cd73b22cce60e4c87253f8b71b49cb07fdcc2b9a125970abb1"
OUTPUT_SHA256 = "c970baeb34385a8e201d6a74056a4924e5638de6fce6fa8c66a3c2f00f09ac14"
GP_BASE_SHA256 = "d6597e0aaddedb194b83cab343e8f05db34b0ce43decedc93ce521b22d7f19eb"
GP_OUTPUT_SHA256 = "dcb1a8f3bc6ff01e0beedc6090b56fbb1b45a747fe52c9efda1f1a778d164526"
ADDITION = (
    b'<application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>'
    b'<activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">'
    b"UTF-8</activeCodePage></windowsSettings></application>"
)


def read_manifest(pe):
    [kind] = pe.DIRECTORY_ENTRY_RESOURCE.entries
    [name] = kind.directory.entries
    [lang] = name.directory.entries
    if (kind.id, name.id, lang.id) != (24, 1, 0):
        raise ValueError("Unexpected manifest structure")
    resource = lang.data.struct
    return resource, pe.get_data(resource.OffsetToData, resource.Size)


def build(source: Path, dest: Path, *, gp=False):
    expected, result = (GP_BASE_SHA256, GP_OUTPUT_SHA256) if gp else (BASE_SHA256, OUTPUT_SHA256)
    if dest.exists() and dest.samefile(source):
        raise ValueError("Destination must be a new copy")
    original = source.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    if digest == result:
        dest.write_bytes(original)
        print(digest, dest)
        return
    if digest != expected:
        raise ValueError(f"Unsupported {source.name} digest {digest}")
    pe = pefile.PE(data=original)
    if pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size:
        raise ValueError("Refusing to edit a signed executable")
    section = next(s for s in pe.sections if s.Name.strip(b"\0") == b".rsrc")
    entry, manifest = read_manifest(pe)
    offset = pe.get_offset_from_rva(entry.OffsetToData)
    if not manifest.rstrip().endswith(b"</assembly>"):
        raise ValueError("Invalid manifest")
    new = manifest.rstrip().removesuffix(b"</assembly>") + ADDITION + b"</assembly>"
    padded = (offset + len(new) - section.PointerToRawData + 7) & ~7
    if padded > section.SizeOfRawData or any(
        original[offset + len(manifest) : offset + len(new)]
    ):
        raise ValueError("Insufficient manifest resource padding")
    data = bytearray(original)
    data[offset : offset + len(new)] = new
    for obj, field, value in (
        (entry, "Size", len(new)),
        (section, "Misc_VirtualSize", padded),
        (pe.OPTIONAL_HEADER.DATA_DIRECTORY[2], "Size", padded),
    ):
        struct.pack_into("<I", data, obj.get_field_absolute_offset(field), value)
    check = pefile.PE(data=bytes(data))
    if pe.OPTIONAL_HEADER.CheckSum:
        struct.pack_into(
            "<I",
            data,
            pe.OPTIONAL_HEADER.get_field_absolute_offset("CheckSum"),
            check.generate_checksum(),
        )
    if read_manifest(check)[1] != new or check.get_overlay() != pe.get_overlay():
        raise RuntimeError("Resource or symbol table mismatch")
    for s, t in zip(pe.sections, check.sections, strict=True):
        if s is not section and s.get_data() != t.get_data():
            raise RuntimeError(f"Unexpected modification of {s.Name!r}")
    if hashlib.sha256(data).hexdigest() != result:
        raise RuntimeError("The output does not match the tested kernel")
    dest.write_bytes(data)
    print(hashlib.sha256(data).hexdigest(), dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    build(args.source, args.dest)
