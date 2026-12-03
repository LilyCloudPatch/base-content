"""TH08 approved text data compiler and locked, completed source reader.

Jdiff is parsed as data. No upstream code, script or address table is executed.
Original scripts are required only for the explicit import and offline checks.
"""
from pathlib import Path
import hashlib,json,struct
from msg_compile import parse_message,text_bytes,encode_text,DRAWING_OPCODES
from end_compile import parse_end,check_text_bytes
from translation_source import SOURCE,verify_source
from cpp_profile import sha256_initializer

CONTENT=Path(__file__).resolve().parents[1]
INPUT_LOCK=CONTENT.parents[1]/'game-adapters/legacy/th08/research/input-lock.json'
sha=lambda data:hashlib.sha256(data).hexdigest().upper()


def message_boxes(data):
    entries,rows=parse_message(data)
    boxes=[]
    for begin in sorted(set(entries)):
        entry=entries.index(begin)
        end=min((v for v in entries if v>begin),default=len(data))
        current=None;time=None;number=-1
        for index,row in enumerate(rows):
            if not begin<=row.offset<end:
                continue
            if time!=row.time:
                # Automatic lines start a new source box on a timestamp change
                # even without a wait (msg5a: 133 -> 193). Explicit hard-box
                # line indices can continue across timestamps (msg1a: 63 -> 124).
                time=row.time;number=-1
                if current and current['kind']=='auto':
                    current=None
            if row.opcode in (4,15) and current and current['kind']=='auto':
                current=None
            if row.opcode not in DRAWING_OPCODES:
                continue
            kind='hard' if row.opcode==3 else 'auto'
            line=struct.unpack_from('<H',row.payload,2)[0] if kind=='hard' else 0
            if not current or current['kind']!=kind or kind=='hard' and line==0:
                number+=1
                current=dict(entry=str(entry),key=f'{time}_{number}',kind=kind,rows=[])
                boxes.append(current)
            current['rows'].append(index)
    return entries,rows,boxes


def lines(spec):
    if not isinstance(spec,dict) or set(spec)!={'lines'} or not isinstance(spec['lines'],list) or not spec['lines']:
        raise ValueError('translation must declare nonempty lines only')
    return spec['lines']


def compile_dialogue(original,translation):
    entries,rows,boxes=message_boxes(original)
    changed={};inserted={};selected=set();consumed=set();adjustments=[]
    for box in boxes:
        key=(box['entry'],box['key'])
        spec=translation.get(key[0],{}).get(key[1])
        if spec is None or key in consumed:
            raise ValueError('missing/duplicate exact MSG translation slot: '+str(key))
        translated=lines(spec);encoded=[encode_text(t) for t in translated]
        indices=box['rows'];consumed.add(key)
        if len(indices)!=len(encoded):
            if box['kind']!='auto' or len({rows[i].opcode for i in indices})!=1:
                raise ValueError('unverified hard/mixed-opcode line count change')
            adjustments.append(dict(entry=key[0],slot=key[1],original=len(indices),translated=len(encoded)))
        for n,index in enumerate(indices):
            if n>=len(encoded):
                changed[index]=None
            else:
                changed[index]=encoded[n];selected.add(index)
        if len(encoded)>len(indices):
            inserted[indices[-1]]=encoded[len(indices):]
    body=bytearray();rebased={};offsets=[];changes=[]
    header=4+4*len(entries)
    def append(row,encoded):
        at=header+len(body)
        payload=row.payload
        if encoded is not None:
            skip=4 if row.opcode==3 else 0
            payload=payload[:skip]+bytes(v^0x77 for v in encoded+bytes(4-len(encoded)%4))
            offsets.append(at+4+skip)
        body.extend(struct.pack('<HBB',row.time,row.opcode,len(payload))+payload)
    for i,row in enumerate(rows):
        rebased[row.offset]=header+len(body)
        if i not in changed:
            append(row,None)
        elif changed[i] is not None:
            append(row,changed[i])
        for encoded in inserted.get(i,[]):
            append(row,encoded)
    candidate=struct.pack('<I',len(entries))+struct.pack(f'<{len(entries)}I',*(rebased[v] for v in entries))+body
    _,after=parse_message(candidate)
    # Every control and non-drawing text record must survive byte for byte.
    fixed=lambda rs:[(r.time,r.opcode,r.payload) for r in rs if r.opcode not in DRAWING_OPCODES]
    if fixed(rows)!=fixed(after) or len(offsets)!=sum(len(lines(translation[b['entry']][b['key']])) for b in boxes):
        raise ValueError('MSG controls or translated coverage changed')
    unused=[dict(entry=e,slot=k,lines=lines(v),reason='non-drawing opcode 8 metadata' if '_h1_' in k else 'no exact original drawing slot')
            for e,group in translation.items() for k,v in group.items() if (e,k) not in consumed]
    if any(row['reason']!='non-drawing opcode 8 metadata' for row in unused):
        raise ValueError('unmatched MSG drawing translation slots: '+str([(row['entry'],row['slot']) for row in unused]))
    return candidate,offsets,dict(boxes=len(boxes),drawing_lines=len(offsets),line_count_changes=adjustments,unused=unused)


def compile_ending(original,translation):
    rows=parse_end(original);groups=[];current=[]
    for row in rows:
        if row.text:
            current.append(row)
        elif current:
            groups.append(current);current=[]
    if current:
        groups.append(current)
    replacements={};consumed=set();padding=[]
    for group in groups:
        key=str(group[0].line)
        if key not in translation:
            raise ValueError('missing END paragraph '+key)
        encoded=[]
        for n,text in enumerate(lines(translation[key])):
            if not isinstance(text,str) or not text or any(ord(c)<32 or ord(c)==127 for c in text):
                raise ValueError('invalid END translation line')
            escaped=text.replace('%','%%')
            raw=escaped.encode('cp936',errors='strict')
            if raw.decode('cp936')!=escaped:
                raise ValueError('END encoding roundtrip')
            if len(raw)%2:
                raw+=b' ';padding.append(dict(paragraph=key,line=n,padding='one trailing ASCII space for two-byte reader'))
            check_text_bytes(raw)
            encoded.append(raw+b'\0\n')
        replacements[group[0].line]=(group,b''.join(encoded));consumed.add(key)
    if consumed!=set(translation):
        raise ValueError('unmatched END paragraph keys')
    parts=[];before=0;offsets=[];size=0
    for group in groups:
        _,data=replacements[group[0].line]
        start=group[0].offset;end=group[-1].offset+len(group[-1].data)+1
        prefix=original[before:start];parts.extend((prefix,data));size+=len(prefix)
        at=size
        for line in data.split(b'\n')[:-1]:
            offsets.append(at);at+=len(line)+1
        size+=len(data);before=end
    parts.append(original[before:]);candidate=b''.join(parts)
    after=parse_end(candidate)
    if [(r.command,r.data) for r in rows if r.command]!=[(r.command,r.data) for r in after if r.command]:
        raise ValueError('END command bytes changed')
    return candidate,offsets,dict(paragraphs=len(groups),drawing_lines=len(offsets),padding=padding)


def json_profile_rows(resources):
    rows = ['{'+json.dumps(e['path'])+','+json.dumps(e['asset'])+',{'+str(e['original_length'])+','+sha256_initializer(e['original_sha256'])+'}}' for e,_ in resources]
    return f'inline constexpr std::array<JsonTextResource,{len(rows)}> kJsonTextResources{{{{'+','.join(rows)+'}};'


def json_profile_source(resources):
    return ('#pragma once\n#include "json_text.hpp"\nnamespace lilypatch::th08 {\n'
            + json_profile_rows(resources) + '\n}\n')


def profile_source(resources, *, native_only=False):
    out=['// Generated exact final text metadata. No original script bytes.','#pragma once',
         '#include "end_text_sources.hpp"','#include "msg_resource.hpp"','#include "json_text.hpp"','namespace lilypatch::th08 {',
         'struct TranslatedMessage { const char* path;std::size_t length; patch_core::Sha256Digest digest; std::span<const std::size_t> offsets; };']
    msg=[];ends=[]
    for i,(e,data) in enumerate(resources):
        offsets='kTranslatedOffsets'+str(i)
        out.append(f'inline constexpr std::array<std::size_t,{len(e["text_offsets"])}> {offsets}{{'+','.join(map(str,e['text_offsets']))+'};')
        item='{'+str(e['byte_length'])+','+sha256_initializer(e['sha256'])+','+offsets+'}'
        if e['file'].endswith('.dat'):
            msg.append('{'+json.dumps(e['path'])+','+item[1:])
        else:
            ends.append('{'+json.dumps(e['path'])+',{'+str(e['original_length'])+','+sha256_initializer(e['original_sha256'])+'},'+item+'}')
    if not native_only:
        out.append(json_profile_rows(resources))
    out.extend([f'inline constexpr std::array<TranslatedMessage,{len(msg)}> kTranslatedMessages{{{{'+','.join(msg)+'}};',
                f'inline constexpr std::array<EndResourceProfile,{len(ends)}> kTranslatedEndResources{{{{'+','.join(ends)+'}};','}'])
    return '\n'.join(out)+'\n'
