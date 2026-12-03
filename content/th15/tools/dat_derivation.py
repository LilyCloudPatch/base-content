"""Reviewed TH15 1.00b inputs for offline image and spell-name derivation."""

from verified_dat import extract_verified_dat

DAT_HASH = 'F3802E71DB30F99B86D61B6E98B8325716C5CBAE892547C563DDED7837862AE7'

# These complete scan lists include archives with no matched translation.
IMAGE_ANMS = (
    'ascii.anm', 'ascii_1280.anm', 'ascii_960.anm', 'bullet.anm',
    'e01.anm', 'e02.anm', 'e03.anm', 'e04.anm',
    'e05.anm', 'e06.anm', 'e07.anm', 'e08.anm',
    'effect.anm', 'enemy.anm', 'front.anm', 'help.anm',
    'pl00.anm', 'pl01.anm', 'pl02.anm', 'pl03.anm', 'sig.anm',
    'st01enm.anm', 'st01logo.anm', 'st01wl.anm',
    'st02enm.anm', 'st02logo.anm', 'st02wl.anm',
    'st03enm.anm', 'st03logo.anm', 'st03wl.anm',
    'st04enm.anm', 'st04logo.anm', 'st04wl.anm',
    'st05enm.anm', 'st05logo.anm', 'st05wl.anm',
    'st06enm.anm', 'st06logo.anm', 'st06wl.anm',
    'st07enm.anm', 'st07enm2.anm', 'st07enm3.anm', 'st07logo.anm', 'st07wl.anm',
    'staff.anm', 'text.anm', 'title.anm', 'title_v.anm',
)
HELP_PNGS = tuple(f'help_{number:02}.png' for number in range(1, 10))
SPELL_ECLS = (
    'default.ecl',
    'st01.ecl', 'st01bs.ecl', 'st01mbs.ecl', 'st01mbs2.ecl',
    'st02.ecl', 'st02bs.ecl', 'st02mbs.ecl',
    'st03.ecl', 'st03bs.ecl', 'st03mbs.ecl',
    'st04.ecl', 'st04bs.ecl', 'st04mbs.ecl',
    'st05.ecl', 'st05bs.ecl', 'st05mbs.ecl',
    'st06.ecl', 'st06bs.ecl',
    'st07.ecl', 'st07bs.ecl', 'st07bs2.ecl', 'st07mbs.ecl',
)


def read_dat_inputs(root, dat, names, original=None):
    """Return verified DAT bytes, optionally comparing available original samples."""
    if dat.name != 'th15.dat':
        raise ValueError('original DAT identity mismatch')
    with extract_verified_dat(root, 'th15', dat, DAT_HASH, names) as (_, extracted):
        resources = {name: (extracted / name).read_bytes() for name in names}
    if original is not None:
        paths = (original / name for name in names)
        samples = [path for path in paths if path.exists() or path.is_symlink()]
        if not samples:
            raise ValueError('no requested TH15 original samples to compare')
        for sample in samples:
            if sample.read_bytes() != resources[sample.name]:
                raise ValueError(f'original sample differs from pinned DAT: {sample.name}')
    return resources
