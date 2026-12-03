"""Base delivery for reviewed sprite PNGs."""
from hashlib import sha256


ENCODING = 'png-sprites-v1'
TH07_ALPHES_SELECTION_PATHS = frozenset(f'data/title/sl_pl{i:02}.png' for i in range(3))
FLOOR = {'th07': '0.1.26', 'th08': '0.1.14', 'th09': '0.1.10'}
PATHS = {
    'th07': frozenset(('data/ascii/ascii.png', 'data/ascii/pause.png', 'data/result/result02.png',
                     'data/stgenm/stg6enm2.png', *(f'data/title/sl_pl{i:02}.png' for i in range(3)),
                     *(f'data/text/std{i}txt.png' for i in range(1, 9)),
                     *(f'data/title/{name}.png' for name in ('select01', 'sl_pltx', 'sl_text', 'replay00')))),
    'th08': frozenset(('data/ascii/ascii.png', 'data/ascii/pause.png',
                     *(f'data/text/stg{i}txt.png' for i in ('1', '2', '3', '4a', '4b', '5', '6', '7', '8')),
                     'data/end/staff00a01.png', 'data/end/staff00a02.png')),
    'th09': frozenset(('data/ascii/ascii.png', 'data/ascii/pause.png', 'data/front/front.png',
                     'data/title/selectitem.png', 'data/title/sl_text.png',
                     *(f'data/pl/pl{i:02}{suffix}/pl{i:02}{suffix}_ct00.png'
                       for i in (2, 3, 4, 6, 7, 8, 10, 11, 12, 13) for suffix in ('', 'b')))),
}


def add_delivery_arguments(parser, *aliases):
    images = parser.add_mutually_exclusive_group()
    images.add_argument('--sparse-images', *aliases, action='store_true', help='Deliver reviewed sparse PNGs (default)')
    images.add_argument('--complete-images', dest='sparse_images', action='store_false',
                        help='Deliver complete PNGs for comparison')
    parser.set_defaults(sparse_images=True)


def checked_png(path, digest):
    data = path.read_bytes()
    if path.is_symlink() or data[:8] != b'\x89PNG\r\n\x1a\n' or sha256(data).hexdigest() != digest.lower():
        raise ValueError(f'sparse PNG snapshot identity differs: {path}')
    return data


def select_base_image(game, path, complete_png, load_sparse, *, sparse_images, complete_encoding='png'):
    """Pair the selected PNG with its DB encoding, loading sparse bytes only for reviewed paths."""
    if sparse_images and path in PATHS[game]:
        return load_sparse(), ENCODING
    return complete_png, complete_encoding


class Recipes:
    """Emit game-owned geometry into the statically guarded texture profile."""

    def __init__(self, game, *, mode, argb4444_format):
        self.game = game
        self.paths = PATHS[game]
        self.mode = mode
        self.argb4444_format = argb4444_format
        self.rows = {}

    def field(self, path, width, height, fmt, regions):
        if path not in self.paths:
            return ''
        regions = tuple(map(tuple, regions))
        if fmt not in (1, 5) or not regions:
            raise ValueError(f'unreviewed sparse PNG format or empty region plan: {path}')
        for x, y, w, h in regions:
            if any(type(v) is not int for v in (x, y, w, h)) or min(x, y) < 0 or min(w, h) <= 0 or x+w > width or y+h > height:
                raise ValueError(f'sparse PNG region outside native canvas: {path}')
        tag = 'kSparse' + str(len(self.rows))
        layout = (fmt, regions)
        old = self.rows.setdefault(path, (tag, layout))
        if old[1] != layout:
            raise ValueError(f'inconsistent shared sparse PNG layout: {path}')
        return ',&' + old[0]

    def declarations(self):
        if self.rows.keys() != self.paths:
            raise ValueError(f'incomplete sparse PNG profile: {self.game}')
        rows = []
        for tag, (fmt, regions) in self.rows.values():
            precision = 'Bgra8888' if fmt == 1 else self.argb4444_format
            entries = ','.join(f'{{{x},{y},{w},{h},images::SpriteMode::{self.mode}}}' for x, y, w, h in regions)
            rows.append(f'inline constexpr images::SpriteRegion {tag}Regions[]={{ {entries} }};\n')
            rows.append(f'inline constexpr images::SparseImageRecipe {tag}{{images::TextureFormat::{precision},'
                        f'{tag}Regions,&images::MaterializeSpritePng}};\n')
        return ''.join(rows)
