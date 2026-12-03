"""TH07 owned-source build: core assembles DBs/signatures; no mirror at build time."""
from pathlib import Path
import argparse
import json
import sys
import tempfile
import re

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "content/tools"))
from base_content_manifest import BaseContentManifest
from cpp_profile import sha256_initializer
from content_source import digest, load_json
from json_objects import parse_utf8_json, text_v1_entries
from locked_file import read_locked_asset as checked
import package_source
from image_compile import load_images, emit_profile as emit_image_profile
from sparse_image_delivery import FLOOR, add_delivery_arguments, checked_png, select_base_image

PACKAGE = ROOT / "content/th07/packages/thpatch-skipgame"
LOCK = PACKAGE / "import-lock.json"
LAUNCHER_VERSION = '0.1.28'
BASE_MINIMUM_LAUNCHER_VERSION = "0.1.11"  # Published base content; optional capabilities declare their own floor.
END_NAMES=['end00.end','end00b.end','end01.end','end10.end','end10b.end','end11.end','end20.end','end20b.end','end21.end']


def load_sources():
    source = package_source.load(PACKAGE / "package.json")
    lock = parse_utf8_json(package_source.read_reviewed_evidence(source, LOCK))
    if (lock["schema"] != "lilypatch.th07.skipgame-import.v1" or lock["target_id"] != "th07_100b" or
            lock["capability"] != "th07-ecl-v1" or lock["package_id"] != "thpatch-skipgame" or
            [x["path"] for x in lock["files"]] != [f"ecldata{i}.ecl" for i in range(1, 9)] or
            not lock["redistribution_basis"].startswith("CC BY-SA 4.0;")):
        raise ValueError("unreviewed TH07 source lock")
    resources = []
    payloads = {}
    for item in lock["files"]:
        if item["resource_path"] != "data/" + item["path"]:
            raise ValueError("unsafe ECL mapping")
        resource = package_source.locked_resource(item["resource_path"], "source/" + item["path"], item["byte_length"],
                                                  item["sha256"], item["original_guard"], encoding=lock["capability"])
        resources.append(resource)
        payloads[resource["sha256"]] = checked(package_source.safe_file(PACKAGE, resource["file"]), item)
    exe = lock["executable"]
    package_source.match_reviewed_source(source, resources,
        dict(game_id="th07", target_id=lock["target_id"], package_id=lock["package_id"],
             executable=dict(file_name=exe["file_name"], architecture=exe["architecture"], sha256=exe["sha256"].lower())))
    return lock, source, payloads


def load_texts(source=None):
    source = ROOT/'content/th07/source' if source is None else source
    lock=load_json(source/'text-import-lock.json')
    if (lock['schema']!='lilypatch.th07.text-import.v1' or lock['target_id']!='th07_100b' or
            not lock['redistribution_basis'].startswith('CC BY-SA 4.0;') or
            [x['path'] for x in lock['files']]!=[f'data/msg{i}.dat.json' for i in range(1,9)]+[f'data/{n}.json' for n in END_NAMES]+['data/musiccmt.txt.json']):
        raise ValueError('unreviewed text source lock')
    result=[]
    for item in lock['files']:
        if item['path']!=item['resource_path']+'.json':
            raise ValueError('unsafe text mapping')
        blob=checked(source/item['path'],item)
        entries = text_v1_entries(json.loads(blob), 'th07_100b', item['resource_path'])
        if entries is None or len(entries) != item['slots']:
            raise ValueError('text source identity/layout')
        result.append((item,blob))
    return result


def load_diagnostics(source=None):
    source = ROOT/'content/th07/source' if source is None else source
    lock=load_json(source/'diagnostic-import-lock.json')
    if (lock['schema']!='lilypatch.th07.diagnostics.v1' or lock['target_id']!='th07_100b' or
        lock['executable_sha256']!='35467EAF8DC7FC85F024F16FB2037255F151CEFDA33CF4867BC9122AAA2E80CA' or
        len(lock['fields'])!=129 or not lock['redistribution_basis'].startswith('CC BY-SA 4.0;')):
        raise ValueError('unreviewed diagnostic lock')
    for n,field in enumerate(lock['fields']):
        if field['key']!=f'diagnostic-{n:03}' or field['asset']!='lilypatch/th07/hardcoded/'+field['key']+'.json' or not 0x95000<=field['rva']<0x99000:
            raise ValueError('diagnostic field identity')
    return lock['fields']


def diagnostic_row(row,field):
    if set(row)!={'original_lines','translated_lines'} or len(row['original_lines'])!=1 or len(row['translated_lines'])!=1:
        raise ValueError('diagnostic row structure')
    before=row['original_lines'][0];after=row['translated_lines'][0];raw=before.encode('cp932')
    if raw.decode('cp932')!=before or dict(byte_length=len(raw),sha256=digest(raw))!=field['original_guard']:
        raise ValueError('diagnostic original guard')
    def tokens(s):
        if '%' in re.sub(r'%%|%[sdf]','',s):raise ValueError('unsupported diagnostic format')
        return re.findall(r'%%|%[sdf]',s)
    if (not after or len(after)>4096 or tokens(before)!=tokens(after) or
        re.findall(r'[\r\n\t]',before)!=re.findall(r'[\r\n\t]',after) or
        any((ord(c)<32 and c not in '\r\n\t') or ord(c)==127 for c in after)):
        raise ValueError('diagnostic text/format/control')


def legacy_fixed_fits(translation, formatted=False):
    try:
        encoded=translation.encode('cp936')
    except UnicodeEncodeError:
        return False
    return bool(encoded and encoded.decode('cp936')==translation and
                len(encoded)+(0 if formatted else translation.count('%'))<=71)


def validate_fixed_translation(translation):
    if (not isinstance(translation,str) or not translation or len(translation.encode('utf-8'))>4096 or
            any(ord(c)<32 or ord(c)==127 for c in translation)):
        raise ValueError('fixed encoding/capacity')


def minimum_spell_launcher(spells):
    minimum=BASE_MINIMUM_LAUNCHER_VERSION
    for key,row in json.loads(spells)['entries'].items():
        if not legacy_fixed_fits(row['translated_lines'][0]):
            if key.startswith('player-'):
                return '0.1.20'
            if key.startswith('name-'):
                minimum='0.1.17'
    return minimum


def minimum_help_launcher(hardcoded, fields):
    minimum=BASE_MINIMUM_LAUNCHER_VERSION
    entries=json.loads(hardcoded)['entries']
    for field in fields:
        key=field['key']
        translation=entries[key]['translated_lines'][0]
        if field.get('mode')==3 and not legacy_fixed_fits(translation):
            return '0.1.23'
        if key.startswith('stats-') and not legacy_fixed_fits(translation,formatted=field.get('mode')==1):
            minimum='0.1.22'
        if key.startswith(('menu-','option-','key-')) and not legacy_fixed_fits(translation):
            minimum=max(minimum,'0.1.21')
    return minimum


def load_fixed(source=None, *, allow_pending_diagnostics=False):
    source = ROOT/'content/th07/source' if source is None else source
    lock=load_json(source/'fixed-import-lock.json')
    if (lock['schema']!='lilypatch.th07.fixed-import.v1' or lock['target_id']!='th07_100b' or
            not lock['redistribution_basis'].startswith('CC BY-SA 4.0;') or [x['path'] for x in lock['files']]!=['spells.json','hardcoded.json']):
        raise ValueError('unreviewed fixed-text source lock')
    keys=[f'name-{n:03}' for n in range(141)]+['player-'+who+'-'+mode for who in ['reimu-a','reimu-b','marisa-a','marisa-b','sakuya-a','sakuya-b'] for mode in ['unfocused','focused']]
    help_keys=['menu-'+x for x in ['start','extra-start','practice-start','replay','result','music-room','option','quit']]+['option-'+x for x in ['player','graphic','bgm','sound','window-mode','slow-mode','reset','key-config','quit']]+['key-'+x for x in ['shot','bomb','slow','skip','pause','up','down','left','right','shotslow','reset','quit']]
    help_keys += ['stats-name-'+str(n) for n in range(7)]+['stats-'+x for x in ['time-since-startup','total-playtime','clear-count','clear-count-phantasm','continue','continue-phantasm','practice','practice-phantasm','retries','retries-phantasm','header','header-phantasm','character-row','character-row-phantasm','character-select']]+['window-title']
    result=[]
    for item,expected_keys,group in zip(lock['files'],[keys,help_keys],['spells','hardcoded']):
        asset='lilypatch/th07/'+group
        if item['asset']!=asset+'.json' or item['resource']!=asset or [x['id'] for x in item['fields']]!=list(range(len(expected_keys))):raise ValueError('unsafe fixed mapping')
        blob=checked(source/item['path'],item)
        entries = text_v1_entries(json.loads(blob), 'th07_100b', asset)
        if group!='hardcoded':
            diagnostics=[]
        elif (source/'diagnostic-import-lock.json').exists():
            diagnostics=load_diagnostics(source)
        elif allow_pending_diagnostics:
            diagnostics=[]
        else:
            diagnostics=load_diagnostics(source)
        if entries is None or list(entries) != expected_keys + [f['key'] for f in diagnostics]:
            raise ValueError('fixed document structure')
        for field in diagnostics:diagnostic_row(entries[field['key']],field)
        for field,key in zip(item['fields'],expected_keys):
            if field['key']!=key or field['asset']!=asset+'/'+key+'.json':raise ValueError('unsafe fixed field')
            row=entries[key]
            if set(row)!={'original_lines','translated_lines'} or len(row['original_lines'])!=1 or len(row['translated_lines'])!=1:raise ValueError('fixed row structure')
            original=row['original_lines'][0].encode('cp932');translation=row['translated_lines'][0]
            if dict(byte_length=len(original),sha256=digest(original))!=field['original_guard']:raise ValueError('fixed original guard')
            validate_fixed_translation(translation)
        result.append((item,blob))
    return result


def emit_profile(output):
    lock, _, _ = load_sources()
    optional_images = emit_image_profile(output.with_name('image_profile.hpp'))
    text = '#pragma once\n#include "target_profile.hpp"\n#include <string_view>\nnamespace lilypatch::th07 {\n'
    text += 'inline constexpr char kGameId[]="th07", kTargetId[]="th07_100b";\n'
    text += 'inline constexpr char kLauncherVersion[]="' + LAUNCHER_VERSION + '";\n'
    text += 'inline constexpr auto kRetailIdentity=kResearchIdentity;\n'
    text += 'struct OptionalImage {const char* path; const char* encoding;};\n'
    text += f'inline constexpr std::array<OptionalImage,{len(optional_images)}> kOptionalImages={{{{\n'
    text += ''.join('{'+json.dumps(path)+','+json.dumps(encoding)+'},\n' for path,encoding in optional_images)
    text += '}};\n'
    text += 'struct EclLock {const char* path; std::uint32_t length; std::array<std::uint8_t,32> hash; std::uint32_t original_length; std::array<std::uint8_t,32> original_hash;};\n'
    text += 'inline constexpr std::array<EclLock,8> kEclLocks={{\n'
    for x in lock["files"]:
        old = x["original_guard"]
        text += '{"%s",%d,%s,%d,%s},\n' % (x["resource_path"], x["byte_length"], sha256_initializer(x["sha256"]), old["byte_length"], sha256_initializer(old["sha256"]))
    text += '}};\nstruct MsgLock {const char* path; const char* asset; std::uint32_t original_length; std::array<std::uint8_t,32> original_hash;};\n'
    text += 'inline constexpr std::array<MsgLock,8> kMsgLocks={{\n'
    for item,_ in load_texts():
        if not item['resource_path'].endswith('.dat'):continue
        old=item['original_guard']
        text += '{"%s","%s",%d,%s},\n' % (item['resource_path'],item['path'],old['byte_length'],sha256_initializer(old['sha256']))
    text += '}};\ninline constexpr std::array<MsgLock,9> kEndLocks={{\n'
    for item,_ in load_texts():
        if not item['resource_path'].endswith('.end'):continue
        old=item['original_guard']
        text += '{"%s","%s",%d,%s},\n' % (item['resource_path'],item['path'],old['byte_length'],sha256_initializer(old['sha256']))
    text += '}};\n'
    item=next(x for x,_ in load_texts() if x['resource_path']=='data/musiccmt.txt')
    old=item['original_guard']
    text += 'inline constexpr MsgLock kMusicLock={"%s","%s",%d,%s};\n' % (item['resource_path'],item['path'],old['byte_length'],sha256_initializer(old['sha256']))
    text += 'struct FixedLock {const char* key;const char* asset;std::uint32_t length;std::array<std::uint8_t,32> hash;std::uint32_t rva,caller,table,index,mode;};\n'
    for (fixed,_),name in zip(load_fixed(),['kSpellLocks','kHelpLocks']):
        text += 'inline constexpr std::array<FixedLock,%d> %s={{\n' % (len(fixed['fields']),name)
        for field in fixed['fields']:
            old=field['original_guard']
            text += '{"%s","%s",%d,%s,%d,%d,%d,%d,%d},\n' % (field['key'],field['asset'],old['byte_length'],sha256_initializer(old['sha256']),field.get('rva',0),field.get('caller_return_rva',0),field.get('table_rva',0),field.get('table_index',0),field.get('mode',0))
        text += '}};\n'
    calls=[(call,field['id']) for field in load_fixed()[1][0]['fields'] for call in field.get('callers',[])]
    text += 'struct DiagnosticLock {const char* key;const char* asset;std::uint32_t length;std::array<std::uint8_t,32> hash;std::uint32_t rva;};\ninline constexpr std::array<DiagnosticLock,129> kDiagnosticLocks={{\n'
    for field in load_diagnostics():
        old=field['original_guard']
        text += '{"%s","%s",%d,%s,%d},\n' % (field['key'],field['asset'],old['byte_length'],sha256_initializer(old['sha256']),field['rva'])
    text += '}};\n'
    text += 'struct StatsCall {std::uint32_t caller,field;};\ninline constexpr std::array<StatsCall,%d> kStatsCalls={{%s}};\n' % (len(calls),','.join('{%d,%d}' % pair for pair in calls))
    text += '}\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.exists() or output.read_text("utf-8") != text:
        output.write_text(text, encoding="utf-8")


def minimum_text_launcher(texts):
    # Existing declarations still work on old materializers. Raise the floor
    # only when their former CP936/native-size requirement would reject data.
    minimum=BASE_MINIMUM_LAUNCHER_VERSION
    for item, blob in texts:
        resource=item['resource_path'];music=resource=='data/musiccmt.txt'
        if not music and not (resource.startswith('data/msg') or resource.endswith('.end')):continue
        for key,row in json.loads(blob)['entries'].items():
            for i,text in enumerate(row['translated_lines']):
                if i<len(row['original_lines']) and text==row['original_lines'][i]:continue
                needed=False
                try:
                    encoded=text.encode('cp936')
                    needed=encoded.decode('cp936')!=text
                except UnicodeEncodeError:
                    needed=True;encoded=b''
                if music:needed|=len(encoded)>127
                elif resource.endswith('.end'):
                    escaped=encoded.replace(b'%',b'%%');needed|=len(escaped)+(len(escaped)%2)>66 or len(encoded)>75 or any(escaped[j]==64 for j in range(0,len(escaped),2))
                else:needed|=len(encoded)>(71 if '_h1_' in key else 75) or len(encoded.replace(b'%',b'%%'))>247
                if needed:minimum=max(minimum,'0.1.15' if music else '0.1.16',key=lambda s:tuple(map(int,s.split('.'))))
    return minimum


def build_base(tool, output, work, sparse_images=True):
    lock, _, _ = load_sources()
    texts=load_texts()
    fixed=load_fixed()
    minimum=max(minimum_text_launcher(texts),minimum_spell_launcher(fixed[0][1]),
                minimum_help_launcher(fixed[1][1],fixed[1][0]['fields']),
                LAUNCHER_VERSION if sparse_images else '0.1.0',
                key=lambda version:tuple(map(int,version.split('.'))))
    exe = lock["executable"]
    manifest = dict(schema_version=4, channel="dev", game_id="th07", issued_at="2026-10-23T00:00:00Z",
                    content_version='0.13.0' if sparse_images else '0.11.1',
                    minimum_launcher_version=minimum, database_schema_version=2,
                    targets=[dict(target_id="th07_100b", executable_name="th07.exe", executable_sha256=exe["sha256"].lower(),
                                  architecture=32, archive_format="thdat", launch_mode="suspended-injection", enabled=1)])
    base = BaseContentManifest(work, manifest, 'th07_100b')
    for item, blob in texts:
        digest = base.stage_object('files/100b/' + item['path'], blob)
        old = item['original_guard']
        base.add_override(item['path'], digest, 'UTF-8',
                          guard=dict(original_sha256=old['sha256'].lower(), original_byte_length=old['byte_length']))
    for item, blob in fixed:
        digest = base.stage_object('files/100b/' + item['path'], blob)
        base.add_override(item['asset'], digest, 'UTF-8')
        for field in item['fields'] + (load_diagnostics() if item['path'] == 'hardcoded.json' else []):
            old = field['original_guard']
            base.add_override(field['asset'], digest, 'UTF-8',
                              guard=dict(original_sha256=old['sha256'].lower(), original_byte_length=old['byte_length']))
    recipe, images = load_images()
    placements = {p['name']: p for p in recipe['placements']}
    for item, payload in images:
        path = item['resource_path']
        payload, encoding = select_base_image(
            'th07', path, payload,
            lambda: checked_png(ROOT/'content/th07/source/image-snapshots'/item['upstream']['path'],
                                item['upstream']['sha256']),
            sparse_images=sparse_images, complete_encoding=item['encoding'].lower())
        digest = base.stage_object('files/100b/' + path, payload)
        old = item['original_guard']
        guard = dict(original_sha256=old['sha256'].lower(), original_byte_length=old['byte_length'])
        image_guards = None
        if path in placements:
            placement = placements[path]
            image_guards = [dict(guard, source_width=placement['width'], source_height=placement['height'],
                                 source_format=placement['format'])]
        base.add_override(path, digest, encoding, guard=guard, image_guards=image_guards)
    base.assemble(tool, output)


def build_skipgame(tool, seed, public_key, output, private_key=None, openssl=None):
    _, source, payloads = load_sources()
    package_source.build(source, None, output, tool, public_key, LAUNCHER_VERSION,
                         seed=seed, private_key=private_key, openssl=openssl, payloads=payloads)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("emit-profile", "base", "skipgame"))
    add_delivery_arguments(parser, '--sparse-portraits')
    for name in ("output", "work", "tool", "public-key"):
        parser.add_argument("--" + name, type=Path, required=name == "output")
    package_source.add_signing_arguments(parser)
    args = parser.parse_args()
    for p in (args.output, args.work):
        unified_profile = p and args.mode == "emit-profile" and p.resolve().is_relative_to((ROOT / "build/unified/profiles/th07").resolve())
        if p and not p.resolve().is_relative_to((ROOT / "build/th07").resolve()) and not unified_profile:
            raise ValueError("TH07 outputs must stay in build/th07")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.mode == "emit-profile":
        emit_profile(args.output)
    else:
        if not args.tool or not args.work:
            parser.error("build requires --tool and --work")
        if args.mode == "base":
            build_base(args.tool.resolve(), args.output.resolve(), args.work.resolve(), args.sparse_images)
        else:
            if not args.public_key or not (args.seed or args.private_key):
                parser.error("signing requires explicit --seed or --private-key, and --public-key")
            if args.seed and not args.seed.resolve().is_relative_to((ROOT / "build/th07").resolve()):
                raise ValueError("this local candidate builder only accepts a build/th07 test seed")
            if args.private_key and (not args.private_key.is_file() or not args.openssl or not args.openssl.is_file()):
                parser.error("release signing requires an existing --private-key and explicit --openssl executable")
            build_skipgame(args.tool.resolve(), args.seed.resolve() if args.seed else None, args.public_key.resolve(),
                           args.output.resolve(),
                           args.private_key.resolve() if args.private_key else None,
                           args.openssl.resolve() if args.openssl else None)


if __name__ == "__main__":
    main()
