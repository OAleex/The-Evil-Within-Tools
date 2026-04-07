#!/usr/bin/env python3
import struct
import zlib
import os
import io
import sys
import argparse


MAGIC_PC = b'\x23\x94\xab\xcd'   # v2 (.tangoresource, PC/PS4)
MAGIC_PS3 = b'\x22\x94\xab\xcd'  # v1 (.tpr, PS3/X360)


def decompress_tew(data: bytes, expected_size: int) -> bytes:
    
    d = zlib.decompressobj(-15)
    result = d.decompress(data)
    if len(result) != expected_size:
        raise ValueError(
            f"Decompressed size mismatch: got {len(result)}, expected {expected_size}"
        )
    return result


def compress_tew(data: bytes, level: int = 1) -> bytes:
    c = zlib.compressobj(level, zlib.DEFLATED, -15)
    result = c.compress(data) + c.flush(zlib.Z_SYNC_FLUSH)
    return result

class TangoResource:

    def __init__(self):
        self.format = ''              # 'pc' or 'console'
        self.magic = b''
        self.header_entries = []        # [(name1, name2, hash_val), ...]
        self.unknown_after_offset = b''  # bytes between metadata offset pointer and file data start
        self.metadata_files_count = 0
        self.metadata_val1 = 0
        self.metadata_val2 = 0
        self.metadata_num1 = 0
        self.metadata_num2 = 0
        self.array1 = []                # uint16 array (NUM1 entries)
        self.array2 = []                # uint16 array (NUM2 entries)
        self.names = []                 # name strings table
        self.file_entries = []          # [(name_idx, offset, zsize, size), ...]
        self.trailing_data = b''        # data after file entries
        self.file_data_blobs = []       # raw compressed/stored data for each file

        self.offset_pointer_pos = 0
        self.metadata_offset = 0
        self.file_data_start = 0
        self.file_entries_pos = 0
        self.raw_data = b''

    @staticmethod
    def parse(filepath: str, expected_format=None) -> 'TangoResource':

        with open(filepath, 'rb') as f:
            data = f.read()

        arc = TangoResource()
        arc.raw_data = data
        pos = 0

        arc.magic = data[pos:pos + 4]
        pos += 4

        if arc.magic == MAGIC_PC:
            arc.format = 'pc'

            header_count = struct.unpack('>I', data[pos:pos + 4])[0]
            pos += 4

            for _ in range(header_count):
                namesz1 = struct.unpack('<I', data[pos:pos + 4])[0]
                pos += 4
                name1 = data[pos:pos + namesz1].decode('ascii')
                pos += namesz1

                namesz2 = struct.unpack('<I', data[pos:pos + 4])[0]
                pos += 4
                name2 = data[pos:pos + namesz2].decode('ascii')
                pos += namesz2

                hash_val = struct.unpack('>I', data[pos:pos + 4])[0]
                pos += 4

                arc.header_entries.append((name1, name2, hash_val))

            arc.offset_pointer_pos = pos
            arc.metadata_offset = struct.unpack('>I', data[pos:pos + 4])[0]
            pos += 4

            arc.unknown_after_offset = data[pos:pos + 4]
            pos += 4
            arc.file_data_start = pos

        elif arc.magic == MAGIC_PS3:
            arc.format = 'ps3'
            arc.header_entries = []

            arc.offset_pointer_pos = pos
            arc.metadata_offset = struct.unpack('>I', data[pos:pos + 4])[0]
            pos += 4

            arc.unknown_after_offset = data[pos:pos + 8]
            pos += 8
            arc.file_data_start = pos

        else:
            raise ValueError(f"Invalid magic: {arc.magic.hex()}")

        if expected_format is not None and arc.format != expected_format:
            raise ValueError(
                f"Archive format mismatch: expected {expected_format}, got {arc.format} "
                f"(magic {arc.magic.hex()})"
            )

        pos = arc.metadata_offset

        arc.metadata_files_count = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        arc.metadata_val1 = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        arc.metadata_val2 = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        arc.metadata_num1 = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        arc.metadata_num2 = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4

        arc.array1 = list(struct.unpack(f'>{arc.metadata_num1}H',
                                        data[pos:pos + arc.metadata_num1 * 2]))
        pos += arc.metadata_num1 * 2

        arc.array2 = list(struct.unpack(f'>{arc.metadata_num2}H',
                                        data[pos:pos + arc.metadata_num2 * 2]))
        pos += arc.metadata_num2 * 2

        names_size = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        names_count = struct.unpack('>I', data[pos:pos+4])[0]
        pos += 4
        names_start = pos

        arc.names = []
        for _ in range(names_count):
            end = data.index(b'\x00', pos)
            arc.names.append(data[pos:end].decode('ascii'))
            pos = end + 1

        file_entries_start = names_start + names_size
        arc.file_entries_pos = file_entries_start
        pos = file_entries_start

        arc.file_entries = []
        for _ in range(arc.metadata_files_count):
            name_idx = struct.unpack('>I', data[pos:pos+4])[0]
            pos += 4
            foffset = struct.unpack('>I', data[pos:pos+4])[0]
            pos += 4
            fzsize = struct.unpack('>I', data[pos:pos+4])[0]
            pos += 4
            fsize = struct.unpack('>I', data[pos:pos+4])[0]
            pos += 4
            arc.file_entries.append((name_idx, foffset, fzsize, fsize))

        arc.trailing_data = data[pos:]

        arc.file_data_blobs = []
        for name_idx, foffset, fzsize, fsize in arc.file_entries:
            arc.file_data_blobs.append(data[foffset:foffset + fzsize])

        return arc

    def get_file_name(self, entry_index: int) -> str:
        
        name_idx = self.file_entries[entry_index][0]
        return self.names[name_idx]

    def is_compressed(self, entry_index: int) -> bool:

        _, _, zsize, size = self.file_entries[entry_index]
        return zsize != size

    def extract_file(self, entry_index: int) -> bytes:

        _, _, zsize, size = self.file_entries[entry_index]
        blob = self.file_data_blobs[entry_index]

        if zsize == size:
            return blob
        else:
            return decompress_tew(blob, size)

def cmd_extract(arc_path: str, output_dir: str, arc=None):

    if arc is None:
        print(f"Parsing {arc_path}...")
        arc = TangoResource.parse(arc_path)

    format_label = 'v2 (PC/PS4)' if arc.format == 'pc' else 'v1 (PS3/X360)'
    print(f"Archive contains {len(arc.file_entries)} files, "
          f"{len(arc.header_entries)} header entries, "
          f"{len(arc.names)} unique names "
          f"({format_label})")

    os.makedirs(output_dir, exist_ok=True)

    extracted = 0
    errors = 0
    for i in range(len(arc.file_entries)):
        name = arc.get_file_name(i)

        file_path = os.path.join(output_dir, name.replace('/', os.sep))
        os.makedirs(os.path.dirname(file_path), exist_ok=True)

        try:
            file_data = arc.extract_file(i)
            with open(file_path, 'wb') as f:
                f.write(file_data)
            extracted += 1
        except Exception as e:
            print(f"  ERROR extracting {name}: {e}")
            errors += 1

        if (i + 1) % 1000 == 0:
            print(f"  Extracted {i + 1}/{len(arc.file_entries)} files...")

    print(f"Done! Extracted {extracted} files ({errors} errors) to {output_dir}")

def cmd_repack(original_arc_path: str, input_dir: str, output_path: str, arc=None):

    if arc is None:
        print(f"Parsing original archive {original_arc_path}...")
        arc = TangoResource.parse(original_arc_path)

    print(f"Repacking {len(arc.file_entries)} files...")

    header_buf = io.BytesIO()
    header_buf.write(arc.magic)

    if arc.format == 'pc':
        header_buf.write(struct.pack('>I', len(arc.header_entries)))

        for name1, name2, hash_val in arc.header_entries:
            name1_bytes = name1.encode('ascii')
            name2_bytes = name2.encode('ascii')
            header_buf.write(struct.pack('<I', len(name1_bytes)))
            header_buf.write(name1_bytes)
            header_buf.write(struct.pack('<I', len(name2_bytes)))
            header_buf.write(name2_bytes)
            header_buf.write(struct.pack('>I', hash_val))

        offset_pointer_pos = header_buf.tell()
        header_buf.write(b'\x00\x00\x00\x00')
        header_buf.write(arc.unknown_after_offset)

    elif arc.format == 'ps3':

        offset_pointer_pos = header_buf.tell()
        header_buf.write(b'\x00\x00\x00\x00')
        header_buf.write(arc.unknown_after_offset)

    else:
        raise ValueError(f"Unsupported archive format: {arc.format}")

    file_data_start = header_buf.tell()
    header_data = header_buf.getvalue()

    file_blobs = []
    fallback_count = 0
    for i, (name_idx, _, orig_zsize, orig_size) in enumerate(arc.file_entries):
        name = arc.names[name_idx]
        was_compressed = orig_zsize != orig_size

        file_path = os.path.join(input_dir, name.replace('/', os.sep))

        if not os.path.exists(file_path):
            fallback_count += 1
            raw_data = arc.extract_file(i)
        else:
            with open(file_path, 'rb') as f:
                raw_data = f.read()

        if was_compressed and len(raw_data) > 0:
            compressed = compress_tew(raw_data)
            if len(compressed) < len(raw_data):
                file_blobs.append((compressed, len(raw_data), True))
            else:
                file_blobs.append((raw_data, len(raw_data), False))
        else:
            file_blobs.append((raw_data, len(raw_data), False))

        if (i + 1) % 1000 == 0:
            print(f"  Compressed {i + 1}/{len(arc.file_entries)} files...")

    if fallback_count > 0:
        print(f"  {fallback_count} files not found in input dir, used original data (fallback)")

    current_offset = file_data_start
    new_file_entries = []
    file_data_buf = io.BytesIO()

    for i, (blob, orig_size, is_compressed) in enumerate(file_blobs):
        name_idx = arc.file_entries[i][0]

        zsize = len(blob)
        size = orig_size if is_compressed else len(blob)

        new_file_entries.append((name_idx, current_offset, zsize, size))
        file_data_buf.write(blob)
        current_offset += zsize

    metadata_offset = current_offset

    meta_buf = io.BytesIO()

    meta_buf.write(struct.pack('>I', arc.metadata_files_count))
    meta_buf.write(struct.pack('>I', arc.metadata_val1))
    meta_buf.write(struct.pack('>I', arc.metadata_val2))
    meta_buf.write(struct.pack('>I', arc.metadata_num1))
    meta_buf.write(struct.pack('>I', arc.metadata_num2))

    for v in arc.array1:
        meta_buf.write(struct.pack('>H', v))
    for v in arc.array2:
        meta_buf.write(struct.pack('>H', v))

    names_buf = io.BytesIO()
    for name in arc.names:
        names_buf.write(name.encode('ascii') + b'\x00')
    names_data = names_buf.getvalue()

    meta_buf.write(struct.pack('>I', len(names_data)))
    meta_buf.write(struct.pack('>I', len(arc.names)))
    meta_buf.write(names_data)

    for name_idx, foffset, fzsize, fsize in new_file_entries:
        meta_buf.write(struct.pack('>I', name_idx))
        meta_buf.write(struct.pack('>I', foffset))
        meta_buf.write(struct.pack('>I', fzsize))
        meta_buf.write(struct.pack('>I', fsize))

    meta_buf.write(arc.trailing_data)

    print(f"Writing {output_path}...")

    with open(output_path, 'wb') as f:
        f.write(header_data)
        f.write(file_data_buf.getvalue())
        f.write(meta_buf.getvalue())

        f.seek(offset_pointer_pos)
        f.write(struct.pack('>I', metadata_offset))

    final_size = os.path.getsize(output_path)
    print(f"Done! Output: {output_path} ({final_size:,} bytes)")

def main():
    parser = argparse.ArgumentParser(
        description='The Evil Within resource extractor & repacker (v1 .tpr / v2 .tangoresource)',
        usage=(
            '%(prog)s -v2 (-e | -r) [paths ...]   (v2 = PC/PS4 .tangoresource)\n'
            '       %(prog)s -v1 (-e | -r) [paths ...]   (v1 = PS3/X360 .tpr)'
        ),
    )

    version = parser.add_mutually_exclusive_group(required=True)
    version.add_argument('-v2', action='store_true', help='v2 archives: PC/PS4 (.tangoresource)')
    version.add_argument('-v1', action='store_true', help='v1 archives: PS3/X360 (.tpr)')

    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('-e', '--extract', action='store_true', help='Extract archive')
    action.add_argument('-r', '--repack', action='store_true', help='Repack archive')

    parser.add_argument(
        'paths',
        nargs='*',
        help=(
            'For -e: <archive> [output_dir]  |  '
            'For -r: <original_archive> <input_dir> [output_archive]'
        ),
    )

    if '-h' not in sys.argv[1:] and '--help' not in sys.argv[1:]:
        argv = sys.argv[1:]
        if argv:
            if argv[0] not in ('-v1', '-v2'):
                parser.error('First flag must be -v1 or -v2. Order required: (-v1|-v2) then (-e|-r).')
            if len(argv) >= 2 and argv[1] not in ('-e', '--extract', '-r', '--repack'):
                parser.error('Second flag must be -e/--extract or -r/--repack (after -v1/-v2).')

    args = parser.parse_args()
    expected_format = 'pc' if args.v2 else 'ps3'

    if args.extract:
        if len(args.paths) not in (1, 2):
            parser.error('For -e, expected: <archive> [output_dir]')
        archive = args.paths[0]
        output_dir = args.paths[1] if len(args.paths) == 2 else os.path.splitext(archive)[0]
        try:
            arc = TangoResource.parse(archive, expected_format=expected_format)
        except Exception as e:
            parser.error(str(e))
        cmd_extract(archive, output_dir, arc=arc)
        return

    if args.repack:
        if len(args.paths) not in (2, 3):
            parser.error('For -r, expected: <original_archive> <input_dir> [output_archive]')
        original = args.paths[0]
        input_dir = args.paths[1]
        if len(args.paths) == 3:
            output = args.paths[2]
        else:
            base, ext = os.path.splitext(original)
            output = base + '_new' + ext
        try:
            arc = TangoResource.parse(original, expected_format=expected_format)
        except Exception as e:
            parser.error(str(e))
        cmd_repack(original, input_dir, output, arc=arc)
        return


if __name__ == '__main__':
    main()
