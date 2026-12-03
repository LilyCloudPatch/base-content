"""Build the normal TH08 local base DB and dialogue/music/END/literal metadata.

Original resource bytes and mixed candidates stay under build/th08. The UTF-8
recipe contains only owned text; DB assembly reuses the shared content schema.
"""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "content/tools"))
from content_source import digest, load_json
from atomic_file import exclusive_output, write_staged_outputs
from base_content_db import BaseContentWriter
from cpp_profile import sha256_byte_list
from locked_file import read_locked_asset
from sparse_image_delivery import ENCODING, FLOOR, add_delivery_arguments, select_base_image
from msg_compile import CompiledMessage, compile_message, verify_roundtrip
from music_compile import compile_music, profile_source
from end_compile import compile_end, profile_source as end_profile_source
from hardcoded_compile import build_table_groups, profile_source as hardcoded_profile_source
from spell_names_compile import profile_source as spell_name_profile_source
from spell_menu_compile import profile_source as menu_profile_source
from image_compile import build_images, image_assets, profile_source as image_profile_source
from translation_source import read_inherited_snapshot, read_source_snapshot
from info_compile import build_info, profile_source as info_profile_source
from alphes_compile import profile_source as alphes_profile_source
from text_compile import profile_source as translated_profile_source
from text_json import COMPLETE as TRANSLATED_SOURCE, build_json_texts, minimum_launcher_version as text_minimum
from music_json import COMPLETE as MUSIC_SOURCE, load_source as build_music, profile as music_json_profile, minimum_launcher_version as music_minimum
from window_title_compile import profile as window_title_profile, minimum_launcher_version as title_minimum
from spell_import import build_spells
from fixed_text_json import (CONTRACT, contract_tables, load_contract, group_tables, locked_documents, spell_minimum, fixed_keys_profile,
                             menu_description_needs_unicode, statistics_needs_unicode, hardcoded_needs_unicode)


def select_images(images, upstream_files, sparse_images):
    delivery_images = []
    for entry, png in image_assets(images):
        png, encoding = select_base_image(
            'th08', entry['name'], png, lambda: upstream_files[entry['source']], sparse_images=sparse_images)
        delivery_images.append((entry, png, encoding))
    return delivery_images


def assemble_database(database, *, executable_sha256, fixed_documents, hardcoded, fixed_tables, music, music_guard,
                      translated_music, translated, delivery_images, info_images, sparse_images,
                      native_message=None, native_ending=None):
    music_sha = hashlib.sha256(music).digest()
    if native_message is not None:
        candidate, guard = native_message
        sha = hashlib.sha256(candidate).digest()
    if native_ending is not None:
        end, end_guard = native_ending
        end_sha = hashlib.sha256(end).digest()
    hardcoded_document = json.loads(fixed_documents['hardcoded'])
    with closing(sqlite3.connect(database)) as connection, connection:
        floor = music_minimum(json.loads(music)) if translated_music else '0.1.3'
        if any(text_minimum(json.loads(payload)) == '0.1.6' for _, payload in translated):
            floor = '0.1.6'
        if title_minimum(hardcoded_document['entries']['window-title']) == '0.1.7':
            floor = '0.1.7'
        spell_floor = spell_minimum(json.loads(fixed_documents['spells']))
        if spell_floor != '0.1.3':
            floor = spell_floor
        if menu_description_needs_unicode(hardcoded, hardcoded_document):
            floor = '0.1.10'
        if statistics_needs_unicode(hardcoded, hardcoded_document):
            floor = '0.1.11'
        if hardcoded_needs_unicode(hardcoded, hardcoded_document):
            floor = '0.1.13'
        if sparse_images:
            floor = FLOOR['th08']
        metadata = [("schema_version", "2"), ("game_id", "th08"), ("package_id", "base"),
                    ("content_version", "local-content-2" if sparse_images else "local-content-1"),
                    ("minimum_launcher_version", floor)]
        target = ("th08_100d", "th08.exe", bytes.fromhex(executable_sha256), 32,
                  "thdat", "suspended-injection", 1)
        writer = BaseContentWriter(connection, metadata, target)
        if native_message is not None:
            writer.add_resource("data/msg1a.dat", candidate, "binary", digest=sha)
            writer.add_guard("data/msg1a.dat", bytes.fromhex(guard["sha256"]), guard["byte_length"])
        music_asset = "data/sprt/musiccmt.txt.json" if translated else "data/sprt/musiccmt.txt"
        writer.add_resource(music_asset, music, "UTF-8" if translated else "binary", digest=music_sha)
        writer.add_guard(music_asset, bytes.fromhex(music_guard["sha256"]), music_guard["byte_length"])
        from window_title_compile import guard as window_guard
        title_guard = window_guard()
        title_asset = 'lilypatch/th08/hardcoded/window-title.json'
        writer.add_resource(title_asset, fixed_documents['hardcoded'], 'UTF-8')
        writer.add_guard(title_asset, bytes.fromhex(title_guard['original_sha256']), title_guard['original_length'])
        if native_ending is not None:
            writer.add_resource("data/end00b.end", end, "binary", digest=end_sha)
            writer.add_guard("data/end00b.end", bytes.fromhex(end_guard["sha256"]), end_guard["byte_length"])
        for entry, table in fixed_tables:
            writer.add_resource(entry['asset'], table, "UTF-8")
            writer.add_guard(entry['asset'], bytes.fromhex(entry['original_sha256']), entry['original_length'])
        for entry, png, encoding in delivery_images:
            pixels = bytes.fromhex(entry['pixel_sha256']), entry['pixel_length']
            writer.add_resource(entry['name'], png, encoding)
            writer.add_guard(entry['name'], *pixels)
            writer.add_image_guard(entry['name'], *pixels, entry['width'], entry['height'], entry['format'])
        for entry, jpeg in info_images:
            writer.add_resource(entry['path'], jpeg, 'jpeg')
            writer.add_guard(entry['path'], bytes.fromhex(entry['original_sha256']), entry['original_length'])
        for entry, data in translated:
            writer.add_resource(entry['asset'], data, 'UTF-8')
            writer.add_guard(entry['asset'], bytes.fromhex(entry['original_sha256']), entry['original_length'])
        writer.check_integrity()
        if native_message is not None:
            if connection.execute("SELECT payload FROM blob WHERE sha256=?",(sha,)).fetchone() != (candidate,):
                raise ValueError("dialogue DB readback failure")
        if connection.execute("SELECT payload FROM blob WHERE sha256=?",(music_sha,)).fetchone() != (music,):
            raise ValueError("music DB readback failure")
        if native_ending is not None:
            if connection.execute("SELECT payload FROM blob WHERE sha256=?",(end_sha,)).fetchone() != (end,):
                raise ValueError("END DB readback failure")
        for _,table in fixed_tables:
            if connection.execute("SELECT payload FROM blob WHERE sha256=?",(hashlib.sha256(table).digest(),)).fetchone()!=(table,):
                raise ValueError("hardcoded DB readback failure")
        for entry,png,encoding in delivery_images:
            if connection.execute("SELECT payload,source_encoding FROM blob JOIN resource_override ON sha256=blob_sha256 WHERE resource_path=?",
                                  (entry['name'],)).fetchone() != (png,encoding):
                raise ValueError('image DB readback failure')


def build_owned(args):
    output = args.output.resolve()
    if output.name != 'lilypatch.th08.db' or not output.is_relative_to((ROOT / 'build/th08').resolve()):
        raise ValueError('write the normal TH08 database under build/th08')
    lock_path = output.with_name(f'.{output.name}.lock')
    source_dirs = (args.translated_texts.resolve(), args.translated_music.resolve())
    for destination in (output, lock_path.resolve()):
        if destination == args.contract.resolve() or any(destination.is_relative_to(source) for source in source_dirs):
            raise ValueError('TH08 database and lock must be separate from content inputs')
    contract = load_contract(args.contract)
    snapshot = read_source_snapshot()
    upstream, files = snapshot
    manifest, documents = locked_documents()
    fixed = contract_tables(contract, manifest, documents, upstream_lock=upstream,
                            inherited_snapshot=read_inherited_snapshot())
    translated = build_json_texts(args.translated_texts, upstream_lock=upstream, resources=contract['resources'])
    music_guard = next(row for row in contract['resources'] if row['file_name'] == 'musiccmt.txt')
    _, music = build_music(args.translated_music, original_guard=music_guard)
    images = select_images(build_images(upstream_snapshot=snapshot), files, args.sparse_images)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='base-content-', dir=output.parent) as temporary:
        database = Path(temporary) / 'candidate.db'
        assemble_database(database, executable_sha256=contract['executable']['sha256'], fixed_documents=documents,
                          hardcoded=fixed['hardcoded'], fixed_tables=fixed['hardcoded'] + fixed['spells'],
                          music=music, music_guard=music_guard, translated_music=True, translated=translated,
                          delivery_images=images, info_images=build_info(upstream_lock=upstream),
                          sparse_images=args.sparse_images)
        with exclusive_output(lock_path):
            write_staged_outputs([(output, database.read_bytes())], only_if_changed=True)


def build(args):
    upstream_snapshot = read_source_snapshot()
    upstream_lock, upstream_files = upstream_snapshot
    translated = (build_json_texts(args.translated_texts, upstream_lock=upstream_lock)
                  if getattr(args, 'translated_texts', None) else [])
    sparse_images = getattr(args, 'sparse_images', bool(translated))
    build_root = (ROOT / "build/th08").resolve()
    paths = [path.resolve() for path in (args.original,args.music_original,args.end_original,args.output,
                                       args.profile,args.music_profile,args.end_profile,args.work,
                                       args.hardcoded_exe,args.hardcoded_profile,args.spell_original,args.spell_profile,args.menu_profile)]
    if any(not path.is_relative_to(build_root) for path in paths) or len(set(paths)) != 13:
        raise ValueError("dialogue research input/output must be distinct paths under build/th08")
    if args.output.name != "lilypatch.th08.db":
        raise ValueError("dialogue DB must use the normal base filename")
    hardcoded_exe = args.hardcoded_exe.read_bytes()
    inherited_snapshot = read_inherited_snapshot()
    recipes = (ROOT / 'content/th08/hardcoded.json' if translated else args.hardcoded_recipe,
               ROOT / 'content/th08/hardcoded-additional.json', ROOT / 'content/th08/music-locked.json')
    tables, additional, music_locked = build_table_groups(
        hardcoded_exe, map(load_json, recipes), inherited_snapshot=inherited_snapshot)
    additional_header=hardcoded_profile_source(additional).replace('kHardcodedProfiles','kAdditionalHardcodedProfiles')
    window_header=window_title_profile(hardcoded_exe)
    hardcoded_header=hardcoded_profile_source(tables)
    music_locked_header=hardcoded_profile_source(music_locked).replace('kHardcodedProfiles','kMusicLockedProfiles')

    if translated:
        spell_pairs, menu_pairs = build_spells(upstream_lock=upstream_lock, inherited_snapshot=inherited_snapshot)
    else:
        from spell_names_compile import build_pairs
        from spell_menu_compile import build_tables as build_menu_tables
        spell_original = args.spell_original.read_bytes()
        spell_pairs = build_pairs(spell_original, load_json(args.spell_recipe))
        menu_pairs = build_menu_tables(hardcoded_exe, spell_original, load_json(args.menu_recipe))
    native_hardcoded=tables+music_locked+additional
    native_spell_pairs,native_menu_pairs=spell_pairs,menu_pairs
    selected, fixed_documents=group_tables({'hardcoded':native_hardcoded,'spells':spell_pairs+menu_pairs},
        locked_documents()[1] if translated else None)
    count=len(tables);locked_count=len(music_locked)
    tables=selected['hardcoded'][:count]
    music_locked=selected['hardcoded'][count:count+locked_count]
    additional=selected['hardcoded'][count+locked_count:]
    spell_pairs=selected['spells'][:len(spell_pairs)]
    menu_pairs=selected['spells'][len(spell_pairs):]
    spell_header=spell_name_profile_source(spell_pairs)
    menu_header=menu_profile_source(menu_pairs)
    images = build_images(upstream_snapshot=upstream_snapshot)
    delivery_images = select_images(images, upstream_files, sparse_images)
    info_images = build_info(upstream_lock=upstream_lock)
    lock = load_json(ROOT / "game-adapters/legacy/th08/research/input-lock.json")
    recipe = load_json(args.recipe)
    if (recipe.get("schema") != "lilypatch.th08.msg-replacements.v1" or
            recipe.get("research_only") is not True or recipe.get("resource") != "msg1a.dat"):
        raise ValueError("unsupported dialogue recipe")
    guard = next(row for row in lock["resources"] if row["file_name"] == recipe["resource"])
    # Native script compilation is confined to explicit regression fixtures.
    if translated:
        result = CompiledMessage(b'', (), 0)
    else:
        original = read_locked_asset(args.original, guard)
        result = compile_message(original,recipe["replacements"])
        if not result.texts:
            raise ValueError("dialogue recipe must select drawing fields")
    candidate = result.data
    sha = hashlib.sha256(candidate).digest()
    music_recipe = load_json(args.music_recipe)
    if (music_recipe.get("schema") != "lilypatch.th08.music-replacements.v1" or
            music_recipe.get("research_only") is not True or music_recipe.get("resource") != "musiccmt.txt"):
        raise ValueError("unsupported music recipe")
    music_guard = next(row for row in lock["resources"] if row["file_name"] == "musiccmt.txt")
    if getattr(args,"translated_music",None):
        music_manifest,music=build_music(args.translated_music)
        music_header=music_json_profile()
        music_recipe["replacements"]=[line for row in json.loads(music)['entries'].values() for line in row['translated_lines']]
    else:
        music_original = read_locked_asset(args.music_original, music_guard)
        music = compile_music(music_original,music_recipe["replacements"])
        music_header = profile_source(music,music_recipe["replacements"])
    music_sha = hashlib.sha256(music).digest()
    end_recipe=load_json(args.end_recipe)
    if (set(end_recipe)!={"schema","research_only","resource","replacements"} or
            end_recipe["schema"]!="lilypatch.th08.end-replacements.v1" or
            end_recipe["research_only"] is not True or end_recipe["resource"]!="end00b.end"):
        raise ValueError("unsupported END recipe")
    end_guard=next(row for row in lock["resources"] if row["file_name"]==end_recipe["resource"])
    if translated:
        end, end_header = b'', ''
    else:
        end_original = read_locked_asset(args.end_original, end_guard)
        end=compile_end(end_original,end_recipe["replacements"])
        end_header=end_profile_source(end,end_recipe["replacements"],end_recipe["resource"])
    end_sha=hashlib.sha256(end).digest()
    args.work.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dialogue-content-",dir=args.work) as directory:
        stage = Path(directory)
        if not translated:
            verify_roundtrip(args.thmsg,candidate,stage)
        database = stage/"candidate.db"
        assemble_database(database, executable_sha256=lock["executable"]["sha256"], fixed_documents=fixed_documents,
                          hardcoded=native_hardcoded, fixed_tables=tables+music_locked+additional+spell_pairs+menu_pairs,
                          music=music, music_guard=music_guard, translated_music=bool(getattr(args, 'translated_music', None)),
                          translated=translated, delivery_images=delivery_images, info_images=info_images,
                          sparse_images=sparse_images, native_message=None if translated else (candidate, guard),
                          native_ending=None if translated else (end, end_guard))
        db_bytes = database.read_bytes()
    byte_list = sha256_byte_list(sha.hex().upper())
    offsets = ",".join(str(text.encrypted_offset) for text in result.texts)
    header = ("// Generated dialogue metadata only. No original MSG bytes.\n#pragma once\n"
        '#include "patch_core/runtime_resources.hpp"\nnamespace lilypatch::th08 {\n'
        f"inline constexpr patch_core::Sha256Digest kDialogueDigest{{{byte_list}}};\n"
        f"inline constexpr std::array<std::size_t,{len(result.texts)}> kDialogueOffsets{{{offsets}}};\n"
        f"inline constexpr std::size_t kDialogueLength = {len(candidate)};\n}}\n")
    report = {"research_only":True,"resource":"data/msg1a.dat","original_sha256":guard["sha256"],
        "candidate_sha256":sha.hex().upper(),"candidate_byte_length":len(candidate),
        "changed_instructions":len(result.texts),"instruction_count":result.instruction_count,
        "length_delta":len(candidate)-guard['byte_length'],"all_other_instructions_unchanged":True,
        "thmsg_roundtrip_exact":True,"selected":[dict(instruction=t.instruction,encrypted_offset=t.encrypted_offset,
            opcode=t.opcode,text=t.text,encoded_bytes=len(t.encoded)) for t in result.texts]}
    outputs = []
    if not translated:
        outputs.append((args.work/"msg1a.dat", candidate))
    report["music"] = dict(resource="data/sprt/musiccmt.txt",original_sha256=music_guard["sha256"],
        candidate_sha256=music_sha.hex().upper(),candidate_byte_length=len(music),selected_fields=len(music_recipe["replacements"]))
    outputs.append((args.work/("musiccmt.txt.json" if translated else "musiccmt.txt"), music))
    report["end"] = dict(resource="data/end00b.end",original_sha256=end_guard["sha256"],
        candidate_sha256=end_sha.hex().upper(),candidate_byte_length=len(end),selected_fields=len(end_recipe["replacements"]))
    if not translated:
        outputs.append((args.work/"end00b.end", end))
    report['hardcoded']=[dict(asset=entry['asset'],original_sha256=entry['original_sha256'],
        original_byte_length=entry['original_length'],candidate_byte_length=len(table),
        candidate_sha256=hashlib.sha256(table).hexdigest().upper()) for entry,table in tables]
    report['additional_hardcoded']=[dict(asset=e['asset'],sha256=digest(data),byte_length=len(data)) for e,data in additional]
    report['music_locked']=[dict(asset=e['asset'],sha256=digest(data),byte_length=len(data)) for e,data in music_locked]
    outputs.extend((args.work/(name+'.json'), data) for name, data in fixed_documents.items())
    generated = args.profile.parent
    outputs.append((generated/'fixed_text_keys.hpp', fixed_keys_profile(native_hardcoded).encode('utf-8')))
    if not translated:
        outputs.extend((args.work/(entry['id']+'.lpts'), table) for entry, table in native_hardcoded)
        outputs.extend((args.work/f'spell-name-{entry["card_id"]:03}.lpts', table)
                       for entry, table in native_spell_pairs)
        outputs.append((args.profile, header.encode("utf-8")))
        outputs.append((args.end_profile, end_header.encode("utf-8")))
    profiles = [
        (args.music_profile, music_header),
        (args.hardcoded_profile, hardcoded_header),
        (generated/'music_locked_profile.hpp', music_locked_header),
        (generated/'additional_hardcoded_profile.hpp', additional_header),
        (generated/'window_title_profile.hpp', window_header),
        (args.spell_profile, spell_header),
        (args.menu_profile, menu_header),
        (generated/'image_profile.hpp', image_profile_source(images)),
        (generated/'info_profile.hpp', info_profile_source(info_images)),
        (generated/'alphes_profile.hpp', alphes_profile_source()),
    ]
    if translated:
        profiles.append((generated/'translated_text_profile.hpp', translated_profile_source(translated)))
    outputs.extend((path, text.encode('utf-8')) for path, text in profiles)
    sparse_paths = {entry['name'] for entry, _, encoding in delivery_images if encoding == ENCODING}
    report['images']=[dict(resource=entry['name'],archive=entry['archive_path'],source_sha256=entry['source_sha256'],complete_sha256=entry['complete_sha256'],native_sha256=entry['native_sha256'],replacement='runtime_sprites' if entry['name'] in sparse_paths else 'complete_texture',import_derivation=entry['composition']) for entry,_ in images]
    report['menu']=[dict(**entry,candidate_byte_length=len(table),candidate_sha256=hashlib.sha256(table).hexdigest().upper()) for entry,table in menu_pairs]
    report['info_images']=[dict(resource=e['path'],sha256=hashlib.sha256(jpeg).hexdigest().upper(),byte_length=len(jpeg)) for e,jpeg in info_images]
    if translated:report['translated_scripts']=[dict(resource=e['path'],asset=e['asset'],sha256=e['json_sha256'],drawing_lines=len(e['text_offsets'])) for e,_ in translated]
    if not translated:
        outputs.extend((args.work/('menu-'+Path(entry['asset']).name), table)
                       for entry, table in native_menu_pairs)
    if translated:
        for key in ('resource','original_sha256','candidate_sha256','candidate_byte_length','changed_instructions',
                    'instruction_count','length_delta','all_other_instructions_unchanged','thmsg_roundtrip_exact','selected','end'):
            report.pop(key,None)
        report.update(research_only=False,delivery_format='UTF-8 JSON',text_resources=len(translated),
                      drawing_fields=sum(len(e['text_offsets']) for e,_ in translated))
    outputs.append((args.work/"verification.json", (json.dumps(report,ensure_ascii=False,indent=2)+"\n").encode("utf-8")))
    outputs.append((args.output, db_bytes))
    destinations = [path.resolve() for path, _ in outputs]
    inputs = {path.resolve() for path in (
        args.original, args.recipe, args.music_original, args.music_recipe, args.end_original,
        args.end_recipe, args.hardcoded_exe, args.hardcoded_recipe, args.spell_original,
        args.spell_recipe, args.menu_recipe, args.thmsg,
    )}
    source_dirs = [path.resolve() for name in ('translated_texts', 'translated_music')
                   if (path := getattr(args, name, None))]
    database_path = args.output.resolve()
    lock_path = database_path.with_name(f'.{database_path.name}.lock')
    if (len(set(destinations)) != len(destinations) or
            any(not path.is_relative_to(build_root) or path in inputs or path == lock_path or
                any(path.is_relative_to(source) for source in source_dirs) for path in destinations)):
        raise ValueError("dialogue outputs must stay in build/th08 without overwriting inputs or one another")
    with exclusive_output(lock_path):
        write_staged_outputs(outputs, only_if_changed=True)
    print(f"TH08 base built: {len(translated)} JSON scripts / {len(result.texts)} native fixture dialogue, {len(music_recipe['replacements'])} music, "
          f"{len(end_recipe['replacements'])} END fields, {len(tables)+len(music_locked)+len(additional)} hardcoded tables, {len(spell_pairs)} drawing-only spell names, "
          f"{len(delivery_images)} PNGs / {len(images)} texture placements.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_delivery_arguments(parser)
    parser.add_argument('--translated-texts',type=Path,default=TRANSLATED_SOURCE)
    parser.add_argument('--translated-music',type=Path,default=MUSIC_SOURCE)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--contract', type=Path, help='reviewed TH08 1.00d resource contract')
    fixture_options = ("recipe","original","profile","work","thmsg","music-original","music-recipe","music-profile",
                       "end-original","end-recipe","end-profile","hardcoded-exe","hardcoded-recipe","hardcoded-profile",
                       "spell-original","spell-recipe","spell-profile","menu-recipe","menu-profile")
    for name in fixture_options:
        parser.add_argument("--"+name, type=Path)
    args = parser.parse_args()
    supplied = [getattr(args, name.replace('-', '_')) for name in fixture_options]
    if any(supplied):
        if not all(supplied) or args.contract:
            parser.error('the native evidence build requires the complete fixture argument set')
        build(args)
    else:
        args.contract = args.contract or CONTRACT
        build_owned(args)
