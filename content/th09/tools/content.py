"""TH09 owned declarative content: shared base builder, no game/mirror inputs."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'content/tools'))
from base_content_manifest import BaseContentManifest
from content_source import load_json
from json_objects import parse_utf8_json, text_v1_entries
from locked_file import read_locked_asset, read_locked_file
from sparse_image_delivery import FLOOR, Recipes, add_delivery_arguments, checked_png, select_base_image
from sprite_rectangles import rectangles
from image_formats import rgb_png_size,rgba_png_size

SOURCE = ROOT / 'content/th09/source'


NATIVE_LOCK = ROOT / 'game-adapters/legacy/th09/research/input-lock.json'
CONTRACT_SHA256 = 'e46efb75650abc7885aab71dae2a62a031cfe5673433793de3690a81c67639b2'


def content_contract(path=NATIVE_LOCK):
    source = load_json(path)
    contract = {key: source[key] for key in ('target_id', 'executable', 'resources')}
    encoded = json.dumps(contract, sort_keys=True, separators=(',', ':')).encode('utf-8')
    if hashlib.sha256(encoded).hexdigest() != CONTRACT_SHA256:
        raise ValueError('TH09 content contract does not match the reviewed 1.50a target and resource guards')
    return contract


def read_owned_asset(item):
    return read_locked_asset(SOURCE / item['path'], item)


def script_sources(kind, count, native=None):
    if native is None:
        native = content_contract()
    lock = load_json(SOURCE / (kind + '-lock.json'))
    pattern = r'pl\d\d(?:_match)?\.msg' if kind == 'msg' else r'end\d\d\.end'
    guards = {x['file_name']: x for x in native['resources'] if re.fullmatch(pattern, x['file_name'])}
    if (lock['schema'] != 'lilypatch.th09.' + kind + '-source.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['resources']) != count):
        raise ValueError('unreviewed script source identity')
    result = []
    seen = set()
    for row in lock['resources']:
        name = row['resource']
        if (not re.fullmatch(pattern, name) or name in seen or name not in guards or
                row['asset'] != name + '.json' or row['path'] != kind + '/' + name + '.json' or
                row['upstream']['path'] != 'thpatch-' + kind + '/' + name + '.jdiff' or
                row['original'] != {k: guards[name][k] for k in ('byte_length', 'sha256')}):
            raise ValueError('unreviewed MSG resource, path or original guard')
        seen.add(name)
        blob = read_owned_asset(row)
        read_owned_asset(row['upstream'])
        if text_v1_entries(parse_utf8_json(blob), lock['target_id'], name) is None:
            raise ValueError('MSG document identity')
        result.append((row, blob))
    if seen != set(guards):
        raise ValueError('incomplete MSG profile')
    return result


def msg_sources(native=None):
    return script_sources('msg', 30, native)


def end_sources(native=None):
    return script_sources('end', 14, native)


def music_sources(native=None):
    if native is None:
        native = content_contract()
    lock = load_json(SOURCE / 'music-lock.json')
    original = next(x for x in native['resources'] if x['file_name'] == 'musiccmt.txt')
    if (lock['schema'] != 'lilypatch.th09.music-source.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['resources']) != 1):
        raise ValueError('unreviewed music source scope')
    row = lock['resources'][0]
    if (row['resource'] != 'sprt/musiccmt.txt' or row['asset'] != 'data/sprt/musiccmt.txt.json' or
            row['path'] != 'music/musiccmt.txt.json' or row['original'] != {k: original[k] for k in ('byte_length', 'sha256')} or
            [x['path'] for x in row['upstream']] != ['thpatch-music/musiccmt.js', 'thpatch-music/themes.js']):
        raise ValueError('music paths or native guard differ')
    blob = read_owned_asset(row)
    for item in row['upstream']:
        read_owned_asset(item)
    entries = text_v1_entries(parse_utf8_json(blob), 'th09_150a', row['resource'])
    if entries is None or set(entries) != {f'track-{n:02}' for n in range(1, 20)}:
        raise ValueError('music document identity differs')
    return [(row, blob)]


def spell_sources(native=None):
    if native is None:
        native = content_contract()
    lock = load_json(SOURCE / 'spells-lock.json')
    originals = {x['file_name']: x for x in native['resources']}
    if (lock['schema'] != 'lilypatch.th09.spell-source.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['resources']) != 16 or
            lock['file']['path'] != 'spells.json' or lock['upstream']['path'] != 'thpatch-spells/spells.js'):
        raise ValueError('unreviewed spell source scope')
    blob = read_owned_asset(lock['file'])
    read_owned_asset(lock['upstream'])
    entries = text_v1_entries(parse_utf8_json(blob), 'th09_150a', 'spells')
    if entries is None or set(entries) != {f'spell-{role*10+level}' for role in range(16) for level in range(3)}:
        raise ValueError('spell document identity differs')
    for role, row in enumerate(lock['resources']):
        name = f'pl{role:02}.sht'
        if (row['resource'] != name or row['asset'] != name + '.json' or len(row['fields']) != 3 or
                row['original'] != {k: originals[name][k] for k in ('byte_length', 'sha256')}):
            raise ValueError('spell original resource guard differs')
        for level, field in enumerate(row['fields']):
            key = f'spell-{role*10+level}'
            value = entries[key]
            if (field['key'] != key or set(value) != {'original_lines', 'translated_lines'} or
                    len(value['original_lines']) != 1 or len(value['translated_lines']) != 1):
                raise ValueError('spell field identity differs')
            original = value['original_lines'][0].encode('cp932')
            if len(original) != field['byte_length'] or hashlib.sha256(original).hexdigest().upper() != field['sha256']:
                raise ValueError('spell original field guard differs')
    return lock, blob


def menu_image_sources(native=None):
    if native is None:
        native = content_contract()
    lock = load_json(SOURCE / 'menu-images-lock.json')
    originals = {r['file_name']: r for r in native['resources']}
    if (lock['schema'] != 'lilypatch.th09.menu-images.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['images']) != 3):
        raise ValueError('unreviewed menu image scope')
    result = []
    for name, row in zip(('music00.png', 'replay00.png', 'result00.png'), lock['images']):
        if (row['resource'] != 'data/title/' + name or row['path'] != 'complete-images/title/' + name or
                row['upstream']['path'] != 'thpatch-menu/' + name or
                row['original'] != dict(resource=name, **{k: originals[name][k] for k in ('byte_length', 'sha256')}) or
                (row['width'], row['height'], row['encoding'], row['color_type']) != (640, 480, 'PNG', 2) or
                row['composition'] != 'complete-opaque-source-to-original-RGB'):
            raise ValueError('menu image identity/format mismatch')
        data = read_owned_asset(row)
        read_owned_asset(row['upstream'])
        if rgb_png_size(data) != (row['width'],row['height']):
            raise ValueError('menu image must retain original complete RGB PNG format')
        result.append((row, data))
    return result


def image_sources(native=None):
    if native is None:
        native = content_contract()
    lock = load_json(SOURCE / 'staff-lock.json')
    archive = next(x for x in native['resources'] if x['file_name'] == 'staff01.anm')
    if (lock['schema'] != 'lilypatch.th09.staff-images.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['images']) != 4):
        raise ValueError('unreviewed staff image scope')
    result = []
    for n, row in enumerate(lock['images']):
        name = f'staff00a{n:02}.png'
        if (row['resource'] != 'data/end/' + name or row['path'] != 'complete-images/' + name or
                row['upstream']['path'] != 'thpatch-staff/' + name or
                row['archive'] != dict(resource='staff01.anm', byte_length=archive['byte_length'], sha256=archive['sha256']) or
                (row['width'], row['height'], row['format'], row['version'], row['pixel_length']) != (256, 256, 1, 3, 262144) or
                row['pixel_offset'] < 16 or row['pixel_offset'] + row['pixel_length'] > archive['byte_length']):
            raise ValueError('staff image placement/guard mismatch')
        payload = read_owned_asset(row)
        read_owned_asset(row['upstream'])
        if rgba_png_size(payload) != (row['width'],row['height']):
            raise ValueError('staff complete PNG geometry')
        result.append((row, payload))
    return result


def sprite_image_sources(scope, native=None):
    if native is None:
        native = content_contract()
    if scope not in ('ui', 'cutin'): raise ValueError('unreviewed sprite image group')
    lock = load_json(SOURCE / (scope + '-images-lock.json'))
    guards = {r['file_name']: r for r in native['resources']}
    names = ('data/ascii/ascii.png', 'data/ascii/pause.png', 'data/front/front.png', 'data/front/mname.png', 'data/result/result02.png',
             *(f'data/title/slpl{n:02}tx.png' for n in range(16)), 'data/title/selectitem.png', 'data/title/sl_text.png', 'data/title/slstname.png')
    if scope == 'cutin':
        roles = tuple(f'pl{n:02}{suffix}' for n in (*range(14),15) for suffix in ('','b'))
        names = tuple(f'data/pl/{name}/{name}_ct00.png' for name in roles)
    expected_archives = {'ascii.anm', 'front.anm', 'result00.anm', 'title01.anm'} if scope == 'ui' else {name + '.anm' for name in roles}
    if (lock['schema'] != 'lilypatch.th09.' + scope + '-images.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != native['executable']['sha256'] or len(lock['placements']) != (25 if scope == 'ui' else 30) or
            tuple(r['resource'] for r in lock['images']) != names):
        raise ValueError('unreviewed UI image scope')
    placements = lock['placements']
    if {p['archive']['resource'] for p in placements} != expected_archives:
        raise ValueError('unreviewed UI archive scope')
    result = []
    for row in lock['images']:
        relative = row['resource'].removeprefix('data/')
        if (row['path'] != 'complete-images/' + scope + '/' + relative or row['upstream']['path'] != 'thpatch-' + scope + '/' + relative or
                row['format'] not in (1, 5) or not 0 < row['width'] <= 512 or not 0 < row['height'] <= 512 or
                row['pixel_length'] != row['width'] * row['height'] * (4 if row['format'] == 1 else 2)):
            raise ValueError('UI image format/path mismatch')
        if scope == 'cutin' and (row['width'], row['height'], row['format']) != (256, 256, 1):
            raise ValueError('unreviewed cutin format/geometry')
        expected_guards = []
        for p in (p for p in placements if p['resource'] == row['resource']):
            archive = p['archive']['resource']
            if (p['archive'] != dict(resource=archive, **{k: guards[archive][k] for k in ('byte_length', 'sha256')}) or
                    any(p[k] != row[k] for k in ('width', 'height', 'format', 'pixel_length')) or p['version'] != 3 or
                    p['pixel_offset'] < 16 or p['pixel_offset'] + p['pixel_length'] > p['archive']['byte_length']):
                raise ValueError('UI placement/archive guard mismatch')
            guard = dict(sha256=p['pixel_sha256'], byte_length=p['pixel_length'], width=p['width'], height=p['height'], format=p['format'])
            if guard not in expected_guards: expected_guards.append(guard)
        if not expected_guards or row['original_guards'] != expected_guards or row['pixel_sha256'] != expected_guards[0]['sha256']:
            raise ValueError('UI original texture guard set mismatch')
        data = read_owned_asset(row)
        read_owned_asset(row['upstream'])
        if rgba_png_size(data) != (row['width'],row['height']):
            raise ValueError('UI complete PNG geometry/format mismatch')
        result.append((row, data))
    return result, placements


def ui_image_sources(native=None):
    return sprite_image_sources('ui', native)


def cutin_image_sources(native=None):
    return sprite_image_sources('cutin', native)


def hardcoded_menu_sources(doc):
    lock = load_json(SOURCE / 'hardcoded-menu-lock.json')
    if (lock['schema'] != 'lilypatch.th09.hardcoded-menu.v1' or lock['target_id'] != 'th09_150a' or
            lock['executable_sha256'] != '10350095BCF95EDB59E03BEE9849A2DC8A7714B4927AD5909C569C550FCE6822' or
            len(lock['entries']) != 30 or lock['upstream']['path'] != 'thpatch-hardcoded/stringdefs.js'):
        raise ValueError('unreviewed hardcoded menu identity')
    upstream = parse_utf8_json(read_owned_asset(lock['upstream']))
    seen = set()
    for row in lock['entries']:
        key = row['key']
        original = bytes.fromhex(row['original_hex'])
        if (not re.fullmatch(r'[a-z0-9-]+', key) or key in seen or
                row['asset'] != 'lilypatch/th09/hardcoded/' + key + '.json' or
                len(original) != row['original_length'] or not original or b'\0' in original or b'%' in original or
                hashlib.sha256(original).hexdigest().upper() != row['original_sha256'] or
                (row['route'], row['outer_return']) not in ((1, 0x27790), (1, 0x280a4), (1, 0x2a099), (2, 0x27024))):
            raise ValueError('hardcoded literal/profile mismatch')
        seen.add(key)
        value = doc['entries'][key]
        if (set(value) != {'original_lines', 'translated_lines'} or
                value['original_lines'] != [original.decode('cp932')] or
                value['translated_lines'] != [upstream[row['source_id']]]):
            raise ValueError('hardcoded source differs from reviewed snapshot')
    return lock['entries']


def hardcoded_diagnostic_sources(doc):
    lock=load_json(SOURCE/'diagnostic-lock.json')
    menu=load_json(SOURCE/'hardcoded-menu-lock.json')
    if (lock['schema']!='lilypatch.th09.diagnostic-source.v1' or lock['target_id']!='th09_150a' or
            lock['executable_sha256']!=menu['executable_sha256'] or lock['upstream']!=menu['upstream'] or len(lock['entries'])!=123):
        raise ValueError('unreviewed diagnostic source identity')
    upstream = parse_utf8_json(read_owned_asset(lock['upstream']))
    reuse = lock['reuse']
    if reuse['path'] != 'diagnostic-reuse.json':
        raise ValueError('unexpected diagnostic reuse path')
    reused = parse_utf8_json(read_owned_asset(reuse))
    if reused['schema']!='lilypatch.th09.diagnostic-reuse.v1' or len(reused['entries'])!=76:
        raise ValueError('diagnostic reuse identity')
    local = lock['local']
    if local['path'] != 'diagnostic-local.json':
        raise ValueError('unexpected local diagnostic path')
    local_doc = parse_utf8_json(read_owned_asset(local))
    if local_doc['schema']!='lilypatch.th09.diagnostic-local.v1' or len(local_doc['entries'])!=18:
        raise ValueError('local diagnostic identity')
    seen = set()
    for row in lock['entries']:
        original=bytes.fromhex(row['original_hex']);key=row['key']
        if (not re.fullmatch(r'[a-z0-9-]+',key) or key in seen or row['asset']!='lilypatch/th09/hardcoded/'+key+'.json' or
                row['route'] not in (3,4) or row['table_rva'] or row['outer_return'] or not original or len(original)!=row['original_length'] or
                b'\0' in original or hashlib.sha256(original).hexdigest().upper()!=row['original_sha256'] or
                re.findall(b'%[a-zA-Z]',original) not in ([],[b'%s'],[b'%d',b'%d'],[b'%x'],[b'%X']) or
                original.count(b'%')!=len(re.findall(b'%[a-zA-Z]',original))):
            raise ValueError('diagnostic original literal/profile mismatch')
        seen.add(key);value=doc['entries'][key]
        if row['source_kind']=='thpatch':
            translated=upstream[row['source_id']].replace('\r\n','\n').replace('\n','\r\n')
        elif row['source_kind'] in ('lilypatch-reuse','lilypatch-local'):
            owned=(reused if row['source_kind']=='lilypatch-reuse' else local_doc)['entries'][row['source_id']]
            if owned['original_lines']!=[original.decode('cp932')]:raise ValueError('reused diagnostic original mismatch')
            translated=owned['translated_lines'][0]
        else:raise ValueError('unreviewed diagnostic source')
        if 'translation_adjustment' in row:
            translated=row['translation_adjustment']['translated_lines'][0]
        if (set(value)!={'original_lines','translated_lines'} or value['original_lines']!=[original.decode('cp932')] or
                value['translated_lines']!=[translated]):raise ValueError('diagnostic text differs from reviewed source')
    return lock['entries']


def hardcoded_network_sources(doc):
    lock=load_json(SOURCE/'network-text-lock.json')
    if (lock['schema']!='lilypatch.th09.network-text.v1' or lock['target_id']!='th09_150a' or
            lock['executable_sha256']!=load_json(SOURCE/'hardcoded-menu-lock.json')['executable_sha256'] or len(lock['entries'])!=3):
        raise ValueError('unreviewed network text identity')
    locations={(0x90ac4,0x30b1b,0x30b49),(0x90aa8,0x30c01,0x30c13),(0x90a88,0x3100f,0x31030)}
    seen=set()
    for row in lock['entries']:
        original=bytes.fromhex(row['original_hex']);key=row['key'];value=doc['entries'][key]
        if (not re.fullmatch(r'[a-z0-9-]+',key) or key in seen or row['asset']!='lilypatch/th09/hardcoded/'+key+'.json' or
                (row['rva'],row['literal_operand_rva'],row['outer_return']) not in locations or row['route']!=5 or row['table_rva'] or
                not original or len(original)>=68 or len(original)!=row['original_length'] or b'\0' in original or b'%' in original or
                hashlib.sha256(original).hexdigest().upper()!=row['original_sha256'] or
                set(value)!={'original_lines','translated_lines'} or value['original_lines']!=[original.decode('cp932')] or
                len(value['translated_lines'])!=1 or hashlib.sha256(value['translated_lines'][0].encode('utf8')).hexdigest().upper()!=row['translated_utf8_sha256']):
            raise ValueError('network literal/profile/text mismatch')
        seen.add(key);locations.remove((row['rva'],row['literal_operand_rva'],row['outer_return']))
    return lock['entries']


def sources():
    lock = load_json(SOURCE / 'window-title-lock.json')
    if (lock['schema'] != 'lilypatch.th09.window-title.v1' or lock['target_id'] != 'th09_150a' or
            lock['file']['path'] != 'hardcoded.json' or lock['original']['rva'] != 0x901e4 or
            lock['asset'] != 'lilypatch/th09/hardcoded/window-title.json' or
            lock['executable']['sha256'] != '10350095BCF95EDB59E03BEE9849A2DC8A7714B4927AD5909C569C550FCE6822'):
        raise ValueError('unreviewed window caption profile')
    file = lock['file']
    payload = read_locked_file(SOURCE / file['path'], file['byte_length'], file['sha256'])
    original = bytes.fromhex(lock['original']['hex'])
    if len(original) != lock['original']['byte_length'] or hashlib.sha256(original).hexdigest() != lock['original']['sha256']:
        raise ValueError('window caption original guard identity')
    doc = parse_utf8_json(payload)
    entries = text_v1_entries(doc, lock['target_id'], 'hardcoded')
    if entries is None:
        raise ValueError('window caption document identity')
    hardcoded = hardcoded_menu_sources(doc) + hardcoded_diagnostic_sources(doc) + hardcoded_network_sources(doc)
    if set(entries) != {'window-title'} | {r['key'] for r in hardcoded}:
        raise ValueError('window caption document keys')
    row = entries['window-title']
    if (set(row) != {'original_lines', 'translated_lines'} or
            row['original_lines'] != [original.decode('cp932')] or len(row['translated_lines']) != 1):
        raise ValueError('window caption original text')
    text = row['translated_lines'][0]
    if (not isinstance(text, str) or any(ord(c) < 32 for c in text) or
            text != original.decode('cp932').replace('東方花映塚', '东方花映塚')):
        raise ValueError('window caption translation scope')
    return lock, payload, original, hardcoded


def emit(output):
    native = content_contract()
    lock, _, original, hardcoded = sources()
    def array(data):
        return ','.join(str(c) for c in data)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('#pragma once\n#include "target_profile.hpp"\nnamespace lilypatch::th09 {\n'
                      f'inline constexpr char kGameId[]="th09", kLauncherVersion[]="{FLOOR["th09"]}";\n'
                      'inline const auto& kRetailIdentity=kResearchIdentity;\n'
                      f'inline constexpr std::array<unsigned char,{len(original)+1}> kTitleOriginal={{{array(original)},0}};\n'
                      '}\n', encoding='utf8')
    fixed = [dict(key='window-title',asset=lock['asset'],original_hex=original.hex(),rva=lock['original']['rva'],
                  original_length=len(original),table_rva=0,outer_return=0,route=0,original_sha256=lock['original']['sha256'])] + hardcoded
    literals, rows = '', ''
    for n, row in enumerate(fixed):
        data = bytes.fromhex(row['original_hex'])
        literals += f'inline constexpr char kHardcodedOriginal{n}[]={{' + ','.join(f'static_cast<char>({c})' for c in data) + ',0};\n'
        rows += '    {' + ','.join([json.dumps(row['key']),json.dumps(row['asset']),f'kHardcodedOriginal{n}',
            str(row['rva']),str(row['original_length']),str(row['table_rva']),str(row['outer_return']),str(row['route']),str(row.get('literal_operand_rva',0)),
            '{'+array(bytes.fromhex(row['original_sha256']))+'}']) + '},\n'
    (output.parent / 'hardcoded_profile.hpp').write_text('#pragma once\n#include "hardcoded_text.hpp"\n#include <array>\nnamespace lilypatch::th09 {\n' +
        literals + f'inline constexpr std::array<HardcodedTextProfile,{len(fixed)}> kHardcodedProfiles={{{{\n' + rows + '}};\n}\n',encoding='utf8')
    messages, endings = msg_sources(native), end_sources(native)
    tables = ''
    for label, items in [('kMsgProfiles', messages), ('kEndProfiles', endings), ('kTextProfiles', messages + endings)]:
        rows = ''.join('    {"' + row['resource'] + '",' + str(row['original']['byte_length']) + ',{' +
                       array(bytes.fromhex(row['original']['sha256'])) + '}},\n' for row, _ in items)
        tables += f'inline constexpr std::array<MsgTextProfile,{len(items)}> {label}={{{{\n{rows}}}}};\n'
    images = image_sources(native)
    archive = images[0][0]['archive']
    music = music_sources(native)
    row = music[0][0]
    tables += 'inline constexpr MsgTextProfile kMusicProfile={"' + row['resource'] + '",' + str(row['original']['byte_length']) + ',{' + array(bytes.fromhex(row['original']['sha256'])) + '}};\n'
    tables += f'inline constexpr std::array<MsgTextProfile,46> kResourceProfiles={{{{\n'
    for row, _ in messages + endings + music + [(dict(resource=archive['resource'], original=archive), None)]:
        tables += '    {"' + row['resource'] + '",' + str(row['original']['byte_length']) + ',{' + array(bytes.fromhex(row['original']['sha256'])) + '}},\n'
    tables += '}};\n'
    spells, _ = spell_sources(native)
    rows = ''.join('    {"' + row['resource'] + '",' + str(row['original']['byte_length']) + ',{' + array(bytes.fromhex(row['original']['sha256'])) + '}},\n' for row in spells['resources'])
    tables += 'inline constexpr std::array<MsgTextProfile,16> kShtProfiles={{\n' + rows + '}};\n'
    # Keep one shared spells.json object; each logical SHT mapping retains its
    # own complete original-file guard.
    rows = ''.join('    {"' + row['resource'].removeprefix('data/') + '",' + str(row['original']['byte_length']) + ',{' + array(bytes.fromhex(row['original']['sha256'])) + '}},\n' for row, _ in menu_image_sources(native))
    tables += 'inline constexpr std::array<MsgTextProfile,3> kMenuPngProfiles={{\n' + rows + '}};\n'
    ui_images, ui_placements = ui_image_sources(native)
    ui_archives = {p['archive']['resource']: p['archive'] for p in ui_placements}
    rows = ''.join('    {"' + name + '",' + str(row['byte_length']) + ',{' + array(bytes.fromhex(row['sha256'])) + '}},\n' for name, row in sorted(ui_archives.items()))
    tables += 'inline constexpr std::array<MsgTextProfile,4> kUiResourceProfiles={{\n' + rows + '}};\n'
    cutin_images, cutin_placements = cutin_image_sources(native)
    cutin_archives = {p['archive']['resource']: p['archive'] for p in cutin_placements}
    rows = ''.join('    {"' + name + '",' + str(row['byte_length']) + ',{' + array(bytes.fromhex(row['sha256'])) + '}},\n' for name, row in sorted(cutin_archives.items()))
    tables += 'inline constexpr std::array<MsgTextProfile,30> kCutinResourceProfiles={{\n' + rows + '}};\n'
    tables += 'inline constexpr auto kAllResourceProfiles=[] { std::array<MsgTextProfile,99> out{}; std::size_t at=0; '
    tables += 'for(const auto& p:kResourceProfiles)out[at++]=p; for(const auto& p:kShtProfiles)out[at++]=p; for(const auto& p:kMenuPngProfiles)out[at++]=p; for(const auto& p:kUiResourceProfiles)out[at++]=p; for(const auto& p:kCutinResourceProfiles)out[at++]=p; return out;}();\n'
    (output.parent / 'msg_profile.hpp').write_text(
        '#pragma once\n#include "msg_text.hpp"\n#include <array>\nnamespace lilypatch::th09 {\n' +
        tables +
        '}\n', encoding='utf8')
    texture_rows = ''
    for row, _ in images:
        fields = ['"data/staff01.anm"', json.dumps(row['resource']), str(archive['byte_length']),
                  '{' + array(bytes.fromhex(archive['sha256'])) + '}', str(row['entry_offset']), str(row['pixel_offset']),
                  str(row['pixel_length']), '{' + array(bytes.fromhex(row['pixel_sha256'])) + '}', '256', '256', '1']
        texture_rows += '    {' + ','.join(fields) + '},\n'
    (output.parent / 'staff_profile.hpp').write_text(
        '#pragma once\n#include "texture_images.hpp"\nnamespace lilypatch::th09 {\n'
        'inline constexpr std::array<new_engine::TextureImageProfile,4> kStaffProfiles={{\n' + texture_rows + '}};\n}\n', encoding='utf8')
    sparse = Recipes('th09', mode='Automatic', argb4444_format='Argb4444')
    def sprite_rows(placements):
        rows = []
        for p in placements:
            a = p['archive']
            fields = [json.dumps('data/' + a['resource']), json.dumps(p['resource']), str(a['byte_length']), '{' + array(bytes.fromhex(a['sha256'])) + '}',
                      str(p['entry_offset']), str(p['pixel_offset']), str(p['pixel_length']), '{' + array(bytes.fromhex(p['pixel_sha256'])) + '}',
                      str(p['width']), str(p['height']), str(p['format'])]
            field = sparse.field(p['resource'], p['width'], p['height'], p['format'],
                                 rectangles(p['sprites'], p['width'], p['height']))
            rows.append('    {' + ','.join(fields) + field + '},\n')
        return ''.join(rows)

    ui_rows = sprite_rows(ui_placements)
    cutin_rows = sprite_rows(cutin_placements)
    (output.parent / 'ui_profile.hpp').write_text(
        '#pragma once\n#include "staff_profile.hpp"\nnamespace lilypatch::th09 {\n'
        + sparse.declarations()
        + 'inline constexpr std::array<new_engine::TextureImageProfile,25> kUiImageProfiles={{\n' + ui_rows + '}};\n'
        'inline constexpr auto kImageProfiles=[] {std::array<new_engine::TextureImageProfile,29> out{}; std::size_t at=0; '
        'for(const auto& p:kStaffProfiles)out[at++]=p; for(const auto& p:kUiImageProfiles)out[at++]=p; return out;}();\n}\n', encoding='utf8')


    (output.parent / 'cutin_profile.hpp').write_text(
        '#pragma once\n#include "ui_profile.hpp"\nnamespace lilypatch::th09 {\n'
        'inline constexpr std::array<new_engine::TextureImageProfile,30> kCutinImageProfiles={{\n' + cutin_rows + '}};\n'
        'inline constexpr auto kAllImageProfiles=[] {std::array<new_engine::TextureImageProfile,59> out{}; std::size_t at=0; '
        'for(const auto& p:kImageProfiles)out[at++]=p; for(const auto& p:kCutinImageProfiles)out[at++]=p; return out;}();\n}\n', encoding='utf8')


def build(tool, output, work, sparse_images=True, *, contract=NATIVE_LOCK):
    native = content_contract(contract)
    lock, payload, _, hardcoded = sources()
    manifest = dict(schema_version=4, channel='dev', game_id='th09', issued_at='2026-10-31T00:00:00Z',
                    content_version='0.7.0' if sparse_images else '0.5.0',
                    minimum_launcher_version=FLOOR['th09'] if sparse_images else '0.1.6', database_schema_version=2,
                    targets=[dict(target_id='th09_150a', executable_name='th09.exe',
                                  executable_sha256=lock['executable']['sha256'].lower(), architecture=32,
                                  archive_format='thdat', launch_mode='suspended-injection', enabled=1)])
    base = BaseContentManifest(work, manifest, 'th09_150a')
    hardcoded_digest = base.stage_object('files/150a/hardcoded.json', payload)
    original = lock['original']
    base.add_override(lock['asset'], hardcoded_digest, 'UTF-8',
                      guard=dict(original_sha256=original['sha256'], original_byte_length=original['byte_length']))
    for row in hardcoded:
        base.add_override(row['asset'], hardcoded_digest, 'UTF-8',
                          guard=dict(original_sha256=row['original_sha256'].lower(), original_byte_length=row['original_length']))
    for row, data in msg_sources(native) + end_sources(native) + music_sources(native):
        digest = base.stage_object('files/150a/' + row['asset'], data)
        original = row['original']
        base.add_override(row['asset'], digest, 'UTF-8',
                          guard=dict(original_sha256=original['sha256'].lower(), original_byte_length=original['byte_length']))
    for row, data in image_sources(native):
        digest = base.stage_object('files/150a/' + row['resource'], data)
        guard = dict(original_sha256=row['pixel_sha256'].lower(), original_byte_length=row['pixel_length'])
        image_guards = [dict(guard, source_width=row['width'], source_height=row['height'], source_format=row['format'])]
        base.add_override(row['resource'], digest, 'png', guard=guard, image_guards=image_guards)
    spells, data = spell_sources(native)
    digest = base.stage_object('files/150a/spells.json', data)
    for row in spells['resources']:
        original = row['original']
        base.add_override(row['asset'], digest, 'UTF-8',
                          guard=dict(original_sha256=original['sha256'].lower(), original_byte_length=original['byte_length']))
    for row, data in menu_image_sources(native):
        digest = base.stage_object('files/150a/' + row['resource'], data)
        original = row['original']
        base.add_override(row['resource'], digest, 'png',
                          guard=dict(original_sha256=original['sha256'].lower(), original_byte_length=original['byte_length']))
    ui_images, _ = ui_image_sources(native)
    cutin_images, _ = cutin_image_sources(native)
    for row, data in ui_images + cutin_images:
        data, encoding = select_base_image(
            'th09', row['resource'], data,
            lambda: checked_png(SOURCE/row['upstream']['path'], row['upstream']['sha256']),
            sparse_images=sparse_images)
        digest = base.stage_object('files/150a/' + row['resource'], data)
        guard = dict(original_sha256=row['pixel_sha256'].lower(), original_byte_length=row['pixel_length'])
        image_guards = [
            dict(original_sha256=g['sha256'].lower(), original_byte_length=g['byte_length'],
                 source_width=g['width'], source_height=g['height'], source_format=g['format'])
            for g in row['original_guards']
        ]
        base.add_override(row['resource'], digest, encoding, guard=guard, image_guards=image_guards)
    base.assemble(tool, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('emit-profile', 'export-contract', 'base'))
    add_delivery_arguments(parser, '--sparse-portraits')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--work', type=Path)
    parser.add_argument('--tool', type=Path)
    parser.add_argument('--contract', type=Path, default=NATIVE_LOCK, help='TH09 1.50a resource contract for an independent content checkout')
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to((ROOT / 'build').resolve()):
        raise ValueError('output must stay under build/')
    if args.mode == 'export-contract':
        from atomic_file import write_atomic
        write_atomic(output, (json.dumps(content_contract(), indent=2) + '\n').encode('utf-8'))
    elif args.mode == 'emit-profile':
        emit(output)
    else:
        if not args.tool or not args.work or not args.work.resolve().is_relative_to((ROOT / 'build/th09').resolve()):
            raise ValueError('base requires core tool and build/th09 work directory')
        build(args.tool.resolve(), output, args.work.resolve(), args.sparse_images, contract=args.contract)
