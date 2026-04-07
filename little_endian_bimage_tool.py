#!/usr/bin/env python3
import struct
import sys
import argparse
from pathlib import Path


def make_dds_header(width, height, fourcc, data_size):

    hdr = bytearray(128)
    hdr[0:4] = b'DDS '
    struct.pack_into('<I', hdr,   4, 124)
    struct.pack_into('<I', hdr,   8, 0x1007)
    struct.pack_into('<I', hdr,  12, height)
    struct.pack_into('<I', hdr,  16, width)
    struct.pack_into('<I', hdr,  20, data_size)
    struct.pack_into('<I', hdr,  28, 1)
    struct.pack_into('<I', hdr,  76, 32)
    struct.pack_into('<I', hdr,  80, 0x4)
    struct.pack_into('<4s', hdr, 84, fourcc)
    struct.pack_into('<I', hdr, 108, 0x1000)
    return bytes(hdr)


def parse_dds_header(dds_data):

    if dds_data[:4] != b'DDS ':
        raise ValueError("Invalid DDS file (bad magic)")
    height = struct.unpack('<I', dds_data[12:16])[0]
    width  = struct.unpack('<I', dds_data[16:20])[0]
    fourcc = dds_data[84:88]
    return width, height, fourcc


def bimage_dimensions(data):

    width  = struct.unpack('>I', data[0x10:0x14])[0]
    height = struct.unpack('>I', data[0x14:0x18])[0]
    return width, height


def find_data_offset(data, width, height):

    expected_size = ((width + 3) // 4) * ((height + 3) // 4) * 16

    for offset in range(min(0x200, len(data)) - 1, -1, -1):
        if len(data) - offset == expected_size:
            return offset, 0

    for offset in range(0, min(0x200, len(data))):
        for padding in range(1, 20):
            if len(data) - offset - padding == expected_size:
                return offset, padding

    return 0x42, 0


class BImageExtractor:
    def __init__(self, filepath):
        self.filepath = filepath
        with open(filepath, 'rb') as f:
            self.data = f.read()
        self.offset = 0

    def read_u32(self):
        val = struct.unpack('>I', self.data[self.offset:self.offset + 4])[0]
        self.offset += 4
        return val

    def parse_header(self):
        self.offset = 0x10
        width  = self.read_u32()
        height = self.read_u32()
        return {'width': width, 'height': height, 'size': len(self.data)}

    def find_data_offset(self):
        meta   = self.parse_header()
        width  = meta['width']
        height = meta['height']
        expected_size = ((width + 3) // 4) * ((height + 3) // 4) * 16

        for offset in range(min(0x200, len(self.data)) - 1, -1, -1):
            if len(self.data) - offset == expected_size:
                return offset, 0

        for offset in range(0, min(0x200, len(self.data))):
            for padding in range(1, 20):
                if len(self.data) - offset - padding == expected_size:
                    return offset, padding

        return 0x42, 0

    def extract_image_data(self):
        offset, padding = self.find_data_offset()
        if padding > 0:
            image_data = self.data[offset:-padding]
        else:
            image_data = self.data[offset:]
        return image_data, offset, padding

    def extract(self, base_output_path):

        meta   = self.parse_header()
        width  = meta['width']
        height = meta['height']

        image_data, offset, padding = self.extract_image_data()
        num_blocks = len(image_data) // 16

        color_blocks = bytearray()
        alpha_blocks = bytearray()

        BLACK_DXT1 = bytes([0x00, 0x00, 0x00, 0x00,
                            0x00, 0x00, 0x00, 0x00])

        for i in range(num_blocks):
            blk = image_data[i * 16:(i + 1) * 16]
            alpha_blocks.extend(blk[0:8])
            alpha_blocks.extend(BLACK_DXT1)
            color_blocks.extend(blk[8:16])

        base = Path(base_output_path)
        color_path = str(base.parent / (base.stem + '_color.dds'))
        alpha_path = str(base.parent / (base.stem + '_alpha.dds'))

        with open(color_path, 'wb') as f:
            f.write(make_dds_header(width, height, b'DXT1', len(color_blocks)))
            f.write(color_blocks)

        with open(alpha_path, 'wb') as f:
            f.write(make_dds_header(width, height, b'DXT5', len(alpha_blocks)))
            f.write(alpha_blocks)

        return True, f"{width}x{height}", color_path, alpha_path

    def create_dds_header(self, width, height, image_data_size):
        return make_dds_header(width, height, b'DXT5', image_data_size)

    def extract_to_dds(self, output_path):
        try:
            meta   = self.parse_header()
            width  = meta['width']
            height = meta['height']
            image_data, offset, padding = self.extract_image_data()
            dds_header = self.create_dds_header(width, height, len(image_data))
            with open(output_path, 'wb') as f:
                f.write(dds_header)
                f.write(image_data)
            return True, f"{width}x{height}"
        except Exception as e:
            return False, str(e)


class DDSImporter:
    def __init__(self, bimage_path, dds_path_or_color, alpha_dds_path=None):
        with open(bimage_path, 'rb') as f:
            self.bimage_data = bytearray(f.read())

        if alpha_dds_path is None:
            with open(dds_path_or_color, 'rb') as f:
                self.dds_data = f.read()
            self.split_mode = False
        else:
            with open(dds_path_or_color, 'rb') as f:
                self.color_data = f.read()
            with open(alpha_dds_path, 'rb') as f:
                self.alpha_data = f.read()
            self.split_mode = True

    def parse_dds_header(self):
        if self.dds_data[:4] != b'DDS ':
            raise ValueError("Invalid DDS file")
        width  = struct.unpack('<I', self.dds_data[16:20])[0]
        height = struct.unpack('<I', self.dds_data[12:16])[0]
        return width, height

    def extract_dds_image_data(self):
        return self.dds_data[128:]

    def find_data_offset(self):
        width, height = bimage_dimensions(self.bimage_data)
        return find_data_offset(self.bimage_data, width, height)

    def import_dds(self, output_path):
        try:
            bimage_w, bimage_h = bimage_dimensions(self.bimage_data)
            expected_blocks = ((bimage_w + 3) // 4) * ((bimage_h + 3) // 4)
            expected_dxt5   = expected_blocks * 16
            expected_dxt1   = expected_blocks * 8

            offset, padding = self.find_data_offset()

            if self.split_mode:
                col_w, col_h, col_fourcc = parse_dds_header(self.color_data)
                if col_w != bimage_w or col_h != bimage_h:
                    return False, f"Wrong dimensions in color DDS: {col_w}x{col_h} vs {bimage_w}x{bimage_h}"
                if col_fourcc != b'DXT1':
                    return False, f"color DDS must be DXT1, found: {col_fourcc}"
                color_blocks = self.color_data[128:]
                if len(color_blocks) != expected_dxt1:
                    return False, f"Invalid color DDS size: {len(color_blocks)} vs expected {expected_dxt1}"

                alp_w, alp_h, alp_fourcc = parse_dds_header(self.alpha_data)
                if alp_w != bimage_w or alp_h != bimage_h:
                    return False, f"Wrong dimensions in alpha DDS: {alp_w}x{alp_h} vs {bimage_w}x{bimage_h}"
                if alp_fourcc not in (b'DXT5', b'ATI1', b'BC4U', b'BC4S'):
                    return False, f"alpha DDS must be DXT5 (or BC4), found: {alp_fourcc}"

                alpha_raw = self.alpha_data[128:]
                if alp_fourcc == b'DXT5':
                    if len(alpha_raw) != expected_dxt5:
                        return False, f"Invalid alpha DDS size: {len(alpha_raw)} vs expected {expected_dxt5}"
                    alpha_blocks = bytearray()
                    for i in range(expected_blocks):
                        alpha_blocks.extend(alpha_raw[i * 16:i * 16 + 8])
                else:
                    if len(alpha_raw) != expected_dxt1:
                        return False, f"Invalid alpha DDS size: {len(alpha_raw)} vs expected {expected_dxt1}"
                    alpha_blocks = bytearray(alpha_raw)

                new_dxt5 = bytearray(expected_dxt5)
                for i in range(expected_blocks):
                    new_dxt5[i * 16:i * 16 + 8]      = alpha_blocks[i * 8:i * 8 + 8]
                    new_dxt5[i * 16 + 8:i * 16 + 16] = color_blocks[i * 8:i * 8 + 8]

            else:
                dds_width, dds_height = self.parse_dds_header()
                if dds_width != bimage_w or dds_height != bimage_h:
                    return False, f"Dimension mismatch: DDS {dds_width}x{dds_height} vs bimage {bimage_w}x{bimage_h}"
                new_dxt5 = bytearray(self.extract_dds_image_data())
                if len(new_dxt5) != expected_dxt5:
                    return False, f"Invalid size: {len(new_dxt5)} vs expected {expected_dxt5}"

            new_bimage = bytearray(self.bimage_data[:offset])
            new_bimage.extend(new_dxt5)
            if padding > 0:
                new_bimage.extend(b'\x00' * padding)

            with open(output_path, 'wb') as f:
                f.write(new_bimage)

            return True, f"{bimage_w}x{bimage_h}"

        except Exception as e:
            return False, str(e)


def detect_role(path):

    stem = Path(path).stem.lower()
    if stem.endswith('_color'):
        return 'color'
    if stem.endswith('_alpha'):
        return 'alpha'
    return None


def find_counterpart(dds_path, role):

    p = Path(dds_path)
    if role == 'color':
        stem = p.stem[:-6] if p.stem.lower().endswith('_color') else p.stem
        candidate = p.parent / (stem + '_alpha.dds')
    else:
        stem = p.stem[:-6] if p.stem.lower().endswith('_alpha') else p.stem
        candidate = p.parent / (stem + '_color.dds')
    return candidate if candidate.exists() else None


def find_bimage_for(dds_path):

    p = Path(dds_path)
    for suffix in ('_color', '_alpha'):
        if p.stem.lower().endswith(suffix):
            bimage = p.parent / (p.stem[:-len(suffix)] + '.bimage')
            if bimage.exists():
                return bimage
    bimage = p.with_suffix('.bimage')
    if bimage.exists():
        return bimage
    return None


def main():
    parser = argparse.ArgumentParser(
        description='Little-endian bimage extractor & importer (DXT5 split channels)',
        usage=(
            '%(prog)s -e <file.bimage>   (export _color.dds + _alpha.dds)\n'
            '       %(prog)s -i <file.dds>      (import back into .bimage)'
        ),
    )

    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('-e', '--extract', action='store_true', help='Extract bimage to _color.dds + _alpha.dds')
    action.add_argument('-i', '--import',  action='store_true', dest='import_', help='Import DDS back into .bimage')

    parser.add_argument(
        'file',
        help=(
            'For -e: <file.bimage>  |  '
            'For -i: <file_color.dds> or <file_alpha.dds> (counterpart is located automatically)'
        ),
    )

    args = parser.parse_args()
    filename = args.file

    if not Path(filename).exists():
        parser.error(f"File not found: {filename}")

    if args.extract:
        base_output = str(Path(filename).with_suffix(''))
        extractor = BImageExtractor(filename)
        ok, dims, color_path, alpha_path = extractor.extract(base_output)

        if ok:
            print(f"OK: {filename} ({dims})")
            print(f"  -> {color_path}  (DXT1 - color)")
            print(f"  -> {alpha_path}  (DXT5 - alpha)")
        else:
            parser.error("Extraction failed")

    elif args.import_:
        role = detect_role(filename)

        if role in ('color', 'alpha'):
            counterpart = find_counterpart(filename, role)

            if counterpart is not None:
                color_dds = filename         if role == 'color' else str(counterpart)
                alpha_dds = str(counterpart) if role == 'color' else filename

                bimage_path = find_bimage_for(filename)
                if bimage_path is None:
                    parser.error(f"Matching .bimage not found for '{filename}'")

                importer = DDSImporter(str(bimage_path), color_dds, alpha_dds)
                ok, msg  = importer.import_dds(str(bimage_path))

                if ok:
                    print(f"OK: {color_dds} + {alpha_dds} -> {bimage_path} ({msg})")
                else:
                    parser.error(msg)
                return

            parser.error(f"Counterpart DDS not found for '{filename}'")

        bimage_path = find_bimage_for(filename)
        if bimage_path is None:
            parser.error(f"Matching .bimage not found for '{filename}'")

        importer = DDSImporter(str(bimage_path), filename)
        ok, msg  = importer.import_dds(str(bimage_path))

        if ok:
            print(f"OK: {filename} -> {bimage_path} ({msg})")
        else:
            parser.error(msg)


if __name__ == "__main__":
    main()