"""One declarative source protocol and signed builder for optional packages.

Importers prepare complete resources and evidence. This module knows no game,
plugin, ANM layout, executable address, or upstream resource format.
"""
import argparse
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
from json_objects import unique_json_object
from locked_file import read_locked_file
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = 'lilypatch.package-source.v1'
CAPABILITY_SCHEMA = 'lilypatch.capability-package-source.v1'
MAX_SOURCE_BYTES = 4*1024*1024
MAX_INCLUDES = 256
METADATA = ('content_version', 'game_id', 'minimum_launcher_version', 'package_id', 'package_version', 'target_id')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def exact(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= value.keys() or value.keys()-set(required)-set(optional):
        raise ValueError('invalid package source fields')


def uint(value, maximum=0xffffffff):
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError('invalid positive package length/dimension')


def digest(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('package digest must be lowercase SHA-256')


def package_id(value):
    if (not isinstance(value, str) or not re.fullmatch('[a-z0-9][a-z0-9.-]{0,94}[a-z0-9]|[a-z0-9]', value)
            or '..' in value or '--' in value):
        raise ValueError('unsafe package identifier')


def relative(value):
    if not isinstance(value, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._/-]{0,1023}', value):
        raise ValueError('unsafe package resource/file path')
    for part in value.split('/'):
        if (part in ('', '.', '..') or part.endswith(('.', ' ')) or
                re.fullmatch('(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])', part.split('.')[0])):
            raise ValueError('unsafe package path component')


def safe_file(root, value):
    relative(value)
    root = Path(root).resolve()
    path = root/value
    if not path.resolve().is_relative_to(root) or any(p.is_symlink() for p in (path, *path.parents) if p != root):
        raise ValueError('package file escapes source root or uses a link')
    return path


def checked(path, identity):
    return read_locked_file(path, identity['byte_length'], identity['sha256'])


def read_source_payload(source, item):
    return checked(safe_file(source, item['file']), item)


def _read_json(path, remaining):
    raw = Path(path).read_bytes()
    if len(raw) > remaining:
        raise ValueError('package source JSON total exceeds bound')
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_json_object,
                       parse_constant=lambda x: (_ for _ in ()).throw(ValueError('nonfinite JSON number')))
    return value, len(raw)


def load(path):
    """Expand explicitly referenced resource JSONs into the canonical model."""
    value, used = _read_json(path, MAX_SOURCE_BYTES)
    if not isinstance(value, dict):
        raise ValueError('package entry must be a JSON object')
    includes = value.pop('includes', [])
    value.setdefault('resources', [])
    _validate_header(value)
    if not isinstance(value['resources'], list):
        raise ValueError('invalid package resource list')
    if not isinstance(includes, list) or len(includes)>MAX_INCLUDES:
        raise ValueError('invalid package includes list')
    seen = set();entry = Path(path).resolve()
    for name in includes:
        included = safe_file(entry.parent, name)
        if not name.lower().endswith('.json') or name.casefold() in seen or included.resolve()==entry:
            raise ValueError('duplicate, self or non-JSON package include')
        seen.add(name.casefold())
        fragment, length = _read_json(included, MAX_SOURCE_BYTES-used)
        used += length
        exact(fragment, ('resources',))
        if not isinstance(fragment['resources'], list):
            raise ValueError('invalid included resource list')
        value['resources'].extend(fragment['resources'])
        if len(value['resources'])>4096:
            raise ValueError('included resource count exceeds bound')
    validate(value)
    return value


def _validate_header(value):
    exact(value, ('schema', *METADATA, 'executable', 'payload_kind', 'resources', 'dependencies', 'conflicts'), ('evidence','capabilities'))
    capability_only = value['payload_kind']=='capabilities'
    if (capability_only and value['schema']!=CAPABILITY_SCHEMA or not capability_only and
            (value['schema']!=SCHEMA or value['payload_kind'] not in ('images','resources') or 'capabilities' in value)):
        raise ValueError('unsupported package source schema/kind')
    for key in METADATA:
        text = value[key]
        if not isinstance(text, str) or not re.fullmatch('[a-z0-9][a-z0-9_.-]{0,95}', text):
            raise ValueError('unsafe package metadata: '+key)
    package_id(value['package_id'])
    minimum_version = value['minimum_launcher_version']
    if len(minimum_version) > 24 or not re.fullmatch(r'[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}', minimum_version):
        raise ValueError('invalid minimum launcher version')
    exe = value['executable']
    exact(exe, ('file_name', 'sha256', 'architecture'))
    relative(exe['file_name']);digest(exe['sha256'])
    if '/' in exe['file_name'] or not exe['file_name'].endswith('.exe') or type(exe['architecture']) is not int or exe['architecture'] not in (32,64):
        raise ValueError('invalid exact executable identity')
    if 'evidence' in value:
        item = value['evidence'];exact(item, ('file','sha256','byte_length'))
        relative(item['file']);digest(item['sha256']);uint(item['byte_length'],4*1024*1024)
    for key in ('dependencies','conflicts'):
        ids = value[key]
        if not isinstance(ids,list) or len(ids)>32:
            raise ValueError('invalid package relations')
        for item in ids: package_id(item)
        if len(set(ids)) != len(ids) or value['package_id'] in ids:
            raise ValueError('duplicate/self package relation')
    if set(value['dependencies']) & set(value['conflicts']):
        raise ValueError('dependency also declared as a conflict')


def validate(value):
    _validate_header(value)
    resources = value['resources']
    if value['payload_kind']=='capabilities':
        caps=value.get('capabilities')
        if (resources!=[] or 'evidence' in value or not isinstance(caps,list) or not 1<=len(caps)<=8 or
                any(not isinstance(c,str) or not re.fullmatch('[a-z0-9][a-z0-9_.-]{0,95}',c) for c in caps) or
                len(set(caps))!=len(caps)):
            raise ValueError('capability-only packages require finite unique names and zero resources')
        return
    if not isinstance(resources,list) or not 0 < len(resources) <= 4096:
        raise ValueError('invalid package resource count')
    seen = set();guards = 0
    for item in resources:
        exact(item, ('resource_path','file','sha256','byte_length','source_encoding','guard'), ('image_guards','image'))
        path = item['resource_path'];relative(path);relative(item['file'])
        if len(path)>320 or '..' in path:
            raise ValueError('resource path exceeds shared manifest grammar')
        if Path(path).suffix.lower() in ('.exe','.dll','.js','.ps1','.py','.bat','.cmd','.sql'):
            raise ValueError('executable/script package object is forbidden')
        if path.casefold() in seen:
            raise ValueError('duplicate/case-aliased package resource')
        seen.add(path.casefold());digest(item['sha256']);uint(item['byte_length'])
        encoding = item['source_encoding']
        if not isinstance(encoding,str) or not re.fullmatch('[a-z0-9._-]{1,96}',encoding):
            raise ValueError('unsafe resource capability/encoding')
        guard = item['guard'];exact(guard,('sha256','byte_length'));digest(guard['sha256']);uint(guard['byte_length'])
        entries = item.get('image_guards',[])
        if not isinstance(entries,list): raise ValueError('invalid image guard list')
        digests = set()
        for g in entries:
            exact(g,('sha256','byte_length','width','height'));digest(g['sha256']);uint(g['byte_length'])
            uint(g['width'],16384);uint(g['height'],16384)
            if g['sha256'] in digests: raise ValueError('duplicate image guard identity')
            digests.add(g['sha256']);guards += 1
        image = item.get('image')
        if encoding in ('png','png-sprites-v1','jpeg'):
            if not path.endswith('.jpg' if encoding=='jpeg' else '.png') or not item['file'].endswith('.jpg' if encoding=='jpeg' else '.png'):
                raise ValueError('image encoding/path mismatch; no ANM image payloads')
            exact(image,('width','height','mode','opaque','channel_quantum'))
            uint(image['width'],4096);uint(image['height'],4096)
            if image['mode'] not in (('RGB','RGBA','P') if encoding=='png-sprites-v1' else ('RGB','RGBA')) or type(image['opaque']) is not bool or type(image['channel_quantum']) is not int or image['channel_quantum'] not in (1,17):
                raise ValueError('invalid bounded image validation')
            if item['byte_length']>16*1024*1024 or (encoding=='jpeg' and (entries or image['mode']!='RGB')):
                raise ValueError('invalid encoded image size/guard')
        elif image is not None or entries or value['payload_kind']=='images':
            raise ValueError('image-only source accepts images only')
    if guards>4096: raise ValueError('image guard count exceeds bound')
    return value


def _image(item, data):
    from PIL import Image
    with Image.open(BytesIO(data)) as image:
        expected = item['image']
        if (image.format != {'png':'PNG','png-sprites-v1':'PNG','jpeg':'JPEG'}[item['source_encoding']] or
                image.size != (expected['width'],expected['height']) or image.mode != expected['mode']):
            raise ValueError('package image encoding/canvas/mode mismatch')
        image.load()
        if item['source_encoding']=='jpeg' and (image.info.get('progressive') or image.info.get('progression')):
            raise ValueError('JPEG requires baseline RGB encoding')
        rgba = image.convert('RGBA')
        if expected['opaque'] and rgba.getchannel('A').getextrema() != (255,255):
            raise ValueError('image requires fully opaque pixels')
        if expected['channel_quantum']==17 and any(c%17 for p in rgba.getdata() for c in p):
            raise ValueError('image requires canonical native channel expansion')


def validated(value, source=None, payloads=None):
    validate(value)
    if (source is None)==(payloads is None):
        raise ValueError('choose source root or explicit imported payloads')
    if value['payload_kind']=='capabilities':
        if payloads:
            raise ValueError('capability-only packages cannot carry blobs')
        return {}
    if source is not None and 'evidence' in value:
        checked(safe_file(source,value['evidence']['file']),value['evidence'])
    blobs = {}
    for item in value['resources']:
        if source is not None:
            data = read_source_payload(source, item)
        else:
            data = payloads[item['sha256']]
            if not isinstance(data,bytes) or len(data)!=item['byte_length'] or sha(data)!=item['sha256']:
                raise ValueError('imported package payload hash/length mismatch')
        if 'image' in item: _image(item,data)
        blobs[item['sha256']] = data
    return blobs


def manifest(value):
    validate(value)
    capability_only=value['payload_kind']=='capabilities'
    lines = ['lilypatch-package-capability-manifest-v1' if capability_only else 'lilypatch-package-content-manifest-v2']+[key+'='+value[key] for key in METADATA]
    resources = sorted(value['resources'],key=lambda x:x['resource_path'])
    lines.append('resource_count='+str(len(resources)))
    for item in resources:
        g = item['guard']
        lines.append('resource='+'|'.join((item['resource_path'],item['sha256'],str(item['byte_length']),g['sha256'],str(g['byte_length']),item['source_encoding'])))
    guards = [(item['resource_path'],g) for item in resources for g in item.get('image_guards',[])]
    guards.sort(key=lambda x:(x[0],x[1]['sha256']))
    lines.append('imageguard_count='+str(len(guards)))
    for path,g in guards:
        lines.append('imageguard='+'|'.join((path,g['sha256'],str(g['byte_length']),str(g['width']),str(g['height']))))
    if capability_only:
        caps=sorted(value['capabilities']);lines.append('capability_count='+str(len(caps)))
        lines.extend('capability='+c for c in caps)
        exe=value['executable'];lines.extend(('executable_name='+exe['file_name'],
            'executable_sha256='+exe['sha256'],'architecture='+str(exe['architecture'])))
    for key,singular in (('dependencies','dependency'),('conflicts','conflict')):
        entries = sorted(value[key]);lines.append(singular+'_count='+str(len(entries)))
        lines.extend(singular+'='+item for item in entries)
    return ('\n'.join(lines)+'\n').encode('ascii')


def read_reviewed_evidence(value, evidence, selected=None):
    reference = value.get('evidence')
    if not reference or reference['file'] != Path(evidence).name:
        raise ValueError('package source lost its reviewed import evidence')
    return checked(Path(evidence if selected is None else selected), reference)


def match_reviewed_source(value, resources, identity):
    if (any(value[key] != expected for key,expected in identity.items()) or
            sorted(value['resources'],key=lambda r:r['resource_path']) != sorted(resources,key=lambda r:r['resource_path'])):
        raise ValueError('package declaration differs from reviewed imported resources/target')
    return value


def locked_resource(resource_path, file, byte_length, sha256, original_guard, *, encoding):
    return dict(resource_path=resource_path, file=file, byte_length=byte_length, sha256=sha256.lower(),
                source_encoding=encoding, guard=dict(byte_length=original_guard['byte_length'],
                                                     sha256=original_guard['sha256'].lower()))


def locked_resources(assets, *, encoding):
    """Convert flat import records into package resources with original guards."""
    return [
        locked_resource(asset['resource'], asset['file'], asset['bytes'], asset['sha256'],
                        dict(sha256=asset['original_sha256'], byte_length=asset['original_bytes']),
                        encoding=encoding)
        for asset in assets
    ]


def reviewed_locked_resources(value, lock, *, architecture):
    """Bind a validated flat import lock to the editable package source."""
    resources = locked_resources(lock['assets'], encoding=lock['capability'])
    executable = lock['executable']
    identity = dict(game_id=lock['game_id'], target_id=lock['target_id'], package_id=lock['package_id'],
                    executable=dict(file_name=executable['file'], sha256=executable['sha256'],
                                    architecture=architecture))
    return match_reviewed_source(value, resources, identity)


def output_path(value, output):
    output = Path(output).resolve();tree = (ROOT/'build'/value['game_id']).resolve()
    output.relative_to(tree)
    if output.name != 'lilypatch.'+value['package_id']+'.'+value['game_id']+'.db':
        raise ValueError('noncanonical package filename')
    return output


def build(value, source, output, tool, public_key, launcher_version, *, seed=None, private_key=None, openssl=None, payloads=None):
    validate(value)
    output = output_path(value,output);tree = (ROOT/'build'/value['game_id']).resolve()
    if bool(seed)==bool(private_key) or (private_key and not openssl):
        raise ValueError('choose existing test seed or explicit private key and OpenSSL')
    if seed: Path(seed).resolve().relative_to(tree)
    blobs = validated(value,source,payloads)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='package-',dir=output.parent) as tmp:
        stage = Path(tmp);(stage/'blobs').mkdir()
        for key,data in blobs.items(): (stage/'blobs'/key).write_bytes(data)
        (stage/'manifest').write_bytes(manifest(value))
        if seed:
            subprocess.run([str(tool),'sign',str(seed),str(stage/'manifest'),str(stage/'signature')],check=True)
        else:
            subprocess.run([str(openssl),'pkeyutl','-sign','-rawin','-in',str(stage/'manifest'),'-inkey',str(private_key),'-out',str(stage/'signature')],check=True)
        if len((stage/'signature').read_bytes()) != 64: raise ValueError('invalid Ed25519 signature length')
        exe = value['executable'];candidate = stage/output.name
        subprocess.run([str(tool),'assemble',str(stage/'manifest'),str(stage/'signature'),str(public_key),value['game_id'],value['target_id'],
            exe['file_name'],exe['sha256'],str(exe['architecture']),str(stage/'blobs'),str(candidate),launcher_version,*value.get('capabilities',[])],check=True)
        os.replace(candidate,output)
    return output


def add_signing_arguments(parser, *, required=False, private_key_option='--private-key'):
    signing = parser.add_mutually_exclusive_group(required=required)
    signing.add_argument('--seed', type=Path, help='Existing test seed in the game build tree')
    signing.add_argument(private_key_option, type=Path, help='Explicit existing release Ed25519 PEM')
    parser.add_argument('--openssl', type=Path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('validate','manifest','build'))
    parser.add_argument('--source',type=Path,required=True)
    for name in ('output','tool','public-key'): parser.add_argument('--'+name,type=Path)
    add_signing_arguments(parser)
    parser.add_argument('--launcher-version')
    args = parser.parse_args();value = load(args.source/'package.json')
    if args.mode=='validate':
        blobs = validated(value,args.source);print('Validated',len(value['resources']),'resources /',len(blobs),'objects')
    elif args.mode=='manifest':
        validated(value,args.source)
        if args.output is None: parser.error('--output is required')
        args.output.resolve().relative_to((ROOT/'build').resolve())
        args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_bytes(manifest(value))
    else:
        if any(getattr(args,key) is None for key in ('output','tool','public_key','launcher_version')):
            parser.error('--output, --tool, --public-key and --launcher-version are required')
        print('Signed package:',build(value,args.source,args.output,args.tool,args.public_key,args.launcher_version,
            seed=args.seed,private_key=args.private_key,openssl=args.openssl))


if __name__=='__main__': main()
