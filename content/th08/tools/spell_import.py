"""Read the single editable spell document and verify its original fields."""
from fixed_text_json import COMPLETE, locked_documents, read_document, spell_reference, selector, player_spell
from translation_source import read_inherited_snapshot, verify_source
from hardcoded_compile import load_json, ROOT


def build_spells(source=COMPLETE, *, upstream_lock=None, inherited_snapshot=None):
    manifest, documents = locked_documents(source)
    return reference_spells(manifest, documents, upstream_lock=upstream_lock,
                            inherited_snapshot=inherited_snapshot)


def reference_spells(manifest, documents, *, upstream_lock=None, inherited_snapshot=None, executable=None):
    provenance = manifest['spell_source']
    if (provenance['schema'] != 'lilypatch.th08.final-spells.v1' or provenance['target_id'] != 'th08_100d' or
            provenance['card_count'] != 222 or provenance['original_instances'] != 431 or len(manifest['spell_entries']) != 890):
        raise ValueError('unsupported spell provenance')
    if executable is None:
        executable = load_json(ROOT/'game-adapters/legacy/th08/research/hardcoded-spell-lock.json')['executable']
    if provenance['executable'] != executable:
        raise ValueError('spell executable provenance changed')
    if upstream_lock is None:
        upstream_lock = verify_source()
    if inherited_snapshot is None:
        inherited_snapshot = read_inherited_snapshot()
    if (provenance['sources'] != [r for r in upstream_lock['files'] if r['path'] in ('spells.js', 'spellcomments.js')]
            or provenance['inherited_source_sha256'] != inherited_snapshot.sha256):
        raise ValueError('spell source provenance changed')
    document=read_document(documents['spells'],'spells')
    names=[];menu=[];seen=set()
    for row in manifest['spell_entries']:
        key=(row['card_id'],row['role'])
        if key in seen:raise ValueError('duplicate spell selector')
        seen.add(key)
        table=spell_reference(row,document['entries'][selector(row,'spells')])
        # Keep logical selectors independent of the delivery spelling. The
        # common grouper emits JSON aliases and preserves each original guard.
        role=('name','owner','comment1','comment2','name_format','owner_format')[row['role']]
        entry=dict(row,asset='lilypatch/th08/spell-menu/'+role+(f'-{row["card_id"]:03}' if row['role']<4 else '')+'.lpts')
        menu.append((entry,table))
        if row['role']==0:
            names.append((dict(card_id=row['card_id'],original_length=row['original_length'],original_sha256=row['original_sha256'],asset=f'lilypatch/th08/spell/name-{row["card_id"]:03}.lpts'),table))
    if seen != {(card,role) for card in range(222) for role in range(4)}|{(0xFFFFFFFF,4),(0xFFFFFFFF,5)} or {k for k in document['entries'] if not player_spell(k)} != {selector(e,'spells') for e,_ in menu}:
        raise ValueError('spell field coverage mismatch')
    return names,menu
