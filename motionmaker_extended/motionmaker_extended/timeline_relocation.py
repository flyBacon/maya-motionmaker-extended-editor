"""Read-only preflight and range-local, native-key Maya layout transaction.

No curve serialization/paste, no generated replacement skeleton. Every affected
range goes to a unique empty staging interval before any destination is filled.
"""
from copy import deepcopy
from dataclasses import dataclass, field
import math
import json

import maya.cmds as cmds
from maya.plugin.motionMaker.nodes.momaactioncontrol import node_interface as action_interface

from . import clip_manager as cm, root_guide as rg, root_motion as rm, undo_safety, character_export
from .timeline_layout import LayoutClip, TimelineLayoutPlan, intersects

CHUNK = 'MotionMaker Extended Timeline Layout'
TR = ('translateX', 'translateY', 'translateZ', 'rotateX', 'rotateY', 'rotateZ')


class RelocationError(cm.ClipManagerError):
    """Hard error: never bypassed by force=True."""
    category = 'hard_error'


class ForceableConflict(RelocationError):
    category = 'forceable_conflict'

    def __init__(self, plan):
        self.plan = plan
        super().__init__(plan.conflict_report())


@dataclass(frozen=True)
class CurveRange:
    curve: str
    record_id: str
    start: float
    end: float
    delta: float
    kind: str


@dataclass
class RelocationPlan:
    layout: TimelineLayoutPlan
    ranges: list
    attributes: dict
    guides: dict
    roots: dict
    signatures: dict
    warnings: list
    token: str
    ownership: list = field(default_factory=list)
    conflicts: dict = field(default_factory=dict)
    removals: list = field(default_factory=list)
    interpolation_diagnostics: list = field(default_factory=list)

    def conflict_report(self):
        lines = [f'{sum(len(ts) for ts in self.conflicts.values())} unmanaged destination keys '
                 f'on {len(self.conflicts)} curves. Clear Conflicts & Apply deletes only these keys.']
        for curve, times in sorted(self.conflicts.items()):
            plugs = cmds.listConnections(curve+'.output', source=False, destination=True, plugs=True) or []
            lines.append(f'{curve} → {", ".join(plugs)}: {len(times)} keys at {times}')
        return '\n'.join(lines)

    def report(self):
        lines = []
        for c in self.layout.moved:
            old = self.layout.original[c.record_id]
            kinds = sorted({r.kind for r in self.ranges if r.record_id == c.record_id})
            lines.append(f'{c.name}: {old.start:.12g}–{old.end:.12g} → {c.start:.12g}–{c.end:.12g} '
                         f'(Δ {c.start-old.start:+.12g}); ' + ', '.join(kinds))
            lines.append(f'  Reserved {old.start-self.layout.context:.12g}–{old.end+self.layout.context:.12g} → '
                         f'{c.start-self.layout.context:.12g}–{c.end+self.layout.context:.12g}; '
                         f'{len({r.curve for r in self.ranges if r.record_id == c.record_id})} curves')
        lines += [f'Rename: {self.layout.original[c.record_id].name} → {c.name}' for c in self.layout.renamed]
        lines += [f'Add: {c.name} [{c.start:g}–{c.end:g}]' for c in self.layout.added]
        lines += [f'Delete: {c.name} (remove Guide segment; retain source/baked keys and exporter tombstone)' for c in self.layout.deleted]
        if self.conflicts:
            lines.append(self.conflict_report())
        return '\n'.join(lines + (['Warnings:'] + self.warnings if self.warnings else []))


def capture_layout(manager):
    """Explicitly avoid legacy Guide migration and native info queries here."""
    clips = []
    for r in manager.records:
        resolved = manager.resolve(r)
        clips.append(LayoutClip(r.record_id, r.name, character_export.character_identity(resolved.character),
                                r.generator_uuid, r.action_style_uuid,
                                r.start_frame, r.end_frame))
    return TimelineLayoutPlan(clips, cm.context_frames())


def _metadata_token(manager):
    if not manager.metadata_node or not cmds.objExists(manager.metadata_node):
        if manager.records:
            raise RelocationError('Clip metadata is missing; reload the Clip Manager.')
        return ''
    return str(cmds.getAttr(manager.metadata_node + '.' + cm.DATA_ATTR))


def _curves(node, channels=None):
    """Only direct, exclusively connected time animCurves; never traverse layers."""
    result = set()
    attrs = set(channels if channels is not None else (cmds.listAttr(node, keyable=True) or []))
    if channels is None:
        connections = cmds.listConnections(node, source=True, destination=False,
                                           connections=True, plugs=True, type='animCurve') or []
        for plug in connections[::2]:
            attrs.add(plug.split('.', 1)[1])
    for attr in attrs:
        plug = node + '.' + attr
        if not cmds.objExists(plug):
            continue
        inputs = cmds.listConnections(plug, source=True, destination=False, plugs=True) or []
        if not inputs:
            continue
        if len(inputs) != 1:
            raise RelocationError('Ambiguous animated channel: ' + plug)
        curve = inputs[0].split('.')[0]
        if cmds.nodeType(curve) not in ('animCurveTA', 'animCurveTL', 'animCurveTT', 'animCurveTU'):
            raise RelocationError('Unsupported driven/layered channel: ' + plug)
        destinations = cmds.listConnections(curve + '.output', source=False, destination=True, plugs=True) or []
        if len(destinations) != 1:
            raise RelocationError('Shared animation driver has unrelated consumers: ' + curve)
        clock = cmds.listConnections(curve + '.input', source=True, destination=False, plugs=True) or []
        if clock and (len(clock) != 1 or cmds.nodeType(clock[0].split('.')[0]) != 'time'):
            raise RelocationError('Time-warped animation cannot be relocated: ' + curve)
        if cmds.referenceQuery(curve, isNodeReferenced=True) or any(cmds.lockNode(curve, query=True, lock=True)):
            raise RelocationError('Referenced/locked animation: ' + curve)
        if cmds.getAttr(plug, lock=True):
            raise RelocationError('Locked animated channel: ' + plug)
        result.add(curve)
    return result


def curve_snapshot(curve):
    """Whole-curve invariant, including untouched keys and native tangent state."""
    times = cmds.keyframe(curve, query=True, timeChange=True) or []
    values = cmds.keyframe(curve, query=True, valueChange=True) or []
    flags = ('inTangentType', 'outTangentType', 'inAngle', 'outAngle',
             'inWeight', 'outWeight', 'lock', 'weightLock')
    tangent = {f: cmds.keyTangent(curve, query=True, **{f: True}) or [] for f in flags}
    breakdowns = set(cmds.keyframe(curve, query=True, breakdown=True, timeChange=True) or [])
    keys = []
    for i, (t, value) in enumerate(zip(times, values)):
        data = {f: tangent[f][i] for f in flags}
        # Derived tangent angles depend on the new inter-Clip gap. Fixed tangent
        # data is stored, not derived, and must survive bit-for-bit (tolerance).
        for side in ('in', 'out'):
            if data[side + 'TangentType'] != 'fixed':
                data.pop(side + 'Angle')
        keys.append((float(t), float(value), t in breakdowns, data))
    return {'keys': keys, 'weighted': cmds.keyTangent(curve, query=True, weightedTangents=True),
            'pre': cmds.getAttr(curve + '.preInfinity'), 'post': cmds.getAttr(curve + '.postInfinity'),
            'uuid': cm.node_uuid(curve)}


def _equivalent(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, abs_tol=1e-7, rel_tol=1e-10)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equivalent(a[k], b[k]) for k in a)
    if isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        return len(a) == len(b) and all(_equivalent(x, y) for x, y in zip(a, b))
    return a == b


def preflight(manager, layout):
    """Resolve *all* owners first, including stationary Clips on shared Paths."""
    current = capture_layout(manager)
    fresh = cm.ClipManager()
    if any(getattr(fresh, name) != getattr(manager, name) for name in
           ('exporter_mappings', 'export_excluded_ids', 'clip_export_options')):
        raise RelocationError('Scene export metadata changed; Reset the layout.')
    if capture_layout(fresh).original != current.original:
        raise RelocationError('Scene Clip records changed; Reset the layout.')
    if current.original != layout.original or current.context != layout.context:
        raise RelocationError('Scene records/FPS changed; Reset the layout.')
    proposed = cm.ClipManager(auto_load=False)
    proposed.records = [_as_record(c) for c in layout.clips.values()]
    for key, c in layout.clips.items():
        if key != c.record_id or not c.name.strip():
            raise RelocationError('Invalid Clip identity/name.')
        if key in layout.original:
            old = layout.original[key]
            if (c.character, c.generator, c.action_style, c.end-c.start) != (
                    old.character, old.generator, old.action_style, old.end-old.start):
                raise RelocationError('Existing Clips may only change name and time location.')
        else:
            resolved_new = proposed.validate_record(_as_record(c), exclude_record_id=key)
            if character_export.character_identity(resolved_new.character) != c.character:
                raise RelocationError('New Clip Character identity mismatch.')
    if current.conflicts() or layout.conflicts():
        raise RelocationError('Same-Character reserved ranges overlap.')
    if not undo_safety.recording_enabled():
        raise RelocationError('Enable Maya Undo before Apply; transactional rollback requires it.')
    ranges, guides, roots, warnings, signatures = [], {}, {}, [], {}
    moved = {c.record_id for c in layout.moved}
    resolved = {r.record_id: manager.resolve(r) for r in manager.records}
    # info queries in Maya 2027 can otherwise leave blank undo items.
    with undo_safety.suspend_recording():
        joints = {x.character: rm.character_joints(x.character) for x in resolved.values()}
    for r in manager.records:
        x = resolved[r.record_id]
        c = layout.clips.get(r.record_id, layout.original[r.record_id])
        delta = c.start - r.start_frame
        timing = manager.timing(r)
        def add(nodes, channels, start, end, kind):
            for node in nodes:
                for curve in _curves(node, channels):
                    ranges.append(CurveRange(curve, r.record_id, start, end, delta, kind))
        add(joints[x.character], TR, timing.reserved_start, timing.reserved_end, 'Source joints')
        path = cm.path_for_generator(x.generator)
        if not path:
            raise RelocationError('Missing Path: ' + r.name)
        shapes = cmds.listRelatives(path, shapes=True, fullPath=True) or []
        add([path] + shapes, None, timing.reserved_start, timing.reserved_end, 'Path')
        visual = cm._generator_visualization(x.generator)
        if visual:
            add([visual], TR, timing.reserved_start, timing.reserved_end, 'Visualization')
        guide = rg.guide_for_character(x.character, migrate=False)
        # Legacy ownership must be migrated through existing workflow, never in preview.
        legacy = rg._guides_for_identity(c.character)[1]
        if legacy:
            raise RelocationError('Legacy Guide needs migration through Root Motion workflow first.')
        if guide:
            payload = guides.setdefault(guide, rg.metadata_for(guide))
            segment = payload.get('segments', {}).get(r.record_id)
            if segment:
                _check_range(segment, r)
                add([guide], rg.GUIDE_CHANNELS, r.start_frame, r.end_frame, 'Root Guide')
                signatures[r.record_id] = {
                    'stable': rg.curve_signature(guide, r.start_frame, r.end_frame),
                    'legacy': rg.legacy_curve_signature(
                        guide, r.start_frame, r.end_frame
                    ),
                }
        export_roots = rm.find_character_export_roots(x.character, include_legacy=True)
        if len(export_roots) > 1:
            raise RelocationError('Multiple/legacy export rigs for ' + r.name)
        for root in export_roots:
            if root not in roots:
                if (not cmds.attributeQuery(rm.EXPORT_SCHEMA_ATTR, node=root, exists=True)
                        or cmds.getAttr(root+'.'+rm.EXPORT_SCHEMA_ATTR) < 2):
                    raise RelocationError('Legacy canonical rig needs current prepared ownership metadata: ' + root)
                try:
                    entries = json.loads(cmds.getAttr(root+'.'+rm.EXPORT_PREPARED_RANGES_ATTR))
                except Exception as exc:
                    raise RelocationError('Invalid canonical prepared metadata: ' + root) from exc
                if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                    raise RelocationError('Invalid canonical prepared entries: ' + root)
                roots[root] = entries
            entries = roots[root]
            matches = [e for e in entries if e.get('record_id') == r.record_id]
            if len(matches) > 1:
                raise RelocationError('Duplicate prepared ranges: ' + r.name)
            for entry in matches:
                _check_range(entry, r)
                if not guide or r.record_id not in signatures:
                    raise RelocationError('Prepared range lacks holistic Guide ownership: ' + r.name)
                # Relative paths from the canonical topology validator, no wildcard node claims.
                mapping = rm._export_joint_map_by_relative_key(root)
                with undo_safety.suspend_recording():
                    discovery = character_export.discover_character_skeleton(x.character)
                expected_paths = {rm._source_relative_key(j, discovery.source_root) for j in discovery.production_joints}
                nodes = list(mapping.values())
                if set(mapping) != expected_paths:
                    raise RelocationError('Canonical topology differs from production skeleton: ' + root)
                add([root] + nodes, rm.BAKED_CHANNELS, entry['start'], entry['end'], 'Canonical bake')
    # Deduplicate exact ownership, refuse a shared curve serving overlapping Clips.
    for guide, payload in guides.items():
        _validate_stored_ranges(list(payload.get('segments', {}).values()), layout, guide)
    for root, entries in roots.items():
        _validate_stored_ranges(entries, layout, root)
    ranges = list({(r.curve, r.record_id, r.start, r.end): r for r in ranges}.values())
    by_curve = {}
    for r in ranges:
        by_curve.setdefault(r.curve, []).append(r)
    conflicts = {}
    for curve, owners in by_curve.items():
        active = [r for r in owners if r.record_id in moved]
        if not active:
            continue
        times = cmds.keyframe(curve, query=True, timeChange=True) or []
        for a in active:
            for b in owners:
                if a is b:
                    continue
                if intersects((a.start, a.end), (b.start, b.end)) or intersects(
                    (a.start+a.delta, a.end+a.delta), (b.start+b.delta, b.end+b.delta)):
                    raise RelocationError('Shared curve range ownership overlaps: ' + curve)
            for t in times:
                if a.start+a.delta <= t <= a.end+a.delta and not any(
                        b.record_id in moved and b.start <= t <= b.end for b in owners):
                    if any(b.start <= t <= b.end for b in owners):
                        raise RelocationError(f'Managed stationary destination key: {curve} @ {t:.12g}')
                    # Orphan Guide/canonical metadata also protects managed data.
                    for g, payload in guides.items():
                        if curve in _curves(g, rg.GUIDE_CHANNELS) and any(
                                float(e['start']) <= t <= float(e['end']) for e in payload.get('segments', {}).values()):
                            raise RelocationError('Stored Guide ownership protects destination: '+curve)
                    for root, entries in roots.items():
                        if any(r.kind == 'Canonical bake' and r.record_id in {e.get('record_id') for e in entries} for r in owners) and any(
                                float(e['start']) <= t <= float(e['end']) for e in entries):
                            raise RelocationError('Stored canonical ownership protects destination: '+curve)
                    conflicts.setdefault(curve, set()).add(t)
    attributes = _action_attributes(manager, layout, resolved, warnings)
    metadata_plugs = ([manager.metadata_node+'.'+cm.DATA_ATTR, manager.metadata_node+'.'+cm.SCHEMA_ATTR]
                      if manager.metadata_node else [])
    metadata_plugs += [g+'.'+rg.GUIDE_METADATA_ATTR for g in guides]
    metadata_plugs += [r+'.'+rm.EXPORT_PREPARED_RANGES_ATTR for r in roots]
    for plug in [*attributes, *metadata_plugs]:
        if cmds.getAttr(plug, lock=True) or cmds.listConnections(plug, source=True, destination=False):
            raise RelocationError('Driven/locked time metadata: ' + plug)
    if any(r.record_id in manager.exporter_mappings for r in [*layout.moved, *layout.renamed]):
        warnings.append('Managed Game Exporter entries remain unchanged; status becomes Out of Sync. Use Sync Selected later.')
    warnings.append('Source/Path ownership is Clip reserved-range based; Maya stores no per-key author identity. Unkeyed static values and inter-Clip gap interpolation are not relocated.')
    return RelocationPlan(deepcopy(layout), [r for r in ranges if r.record_id in moved],
                          attributes, guides, roots, signatures, warnings, _metadata_token(manager),
                          ranges, {c: sorted(ts) for c, ts in conflicts.items()},
                          [r for r in ranges if r.kind == 'Root Guide' and r.record_id in {c.record_id for c in layout.deleted}])


def _validate_stored_ranges(entries, layout, node):
    for entry in entries:
        key = entry.get('record_id')
        if key not in {c.record_id for c in layout.moved}:
            continue
        a = (float(entry['start']), float(entry['end']))
        new = layout.clips[key]
        for other in entries:
            if other is entry:
                continue
            other_key = other.get('record_id')
            b = (float(other['start']), float(other['end']))
            target = layout.clips.get(other_key)
            future = (target.start, target.end) if target else b
            if intersects(a, b) or intersects((new.start, new.end), future):
                raise RelocationError('Stored segment ownership overlap (possibly orphan metadata): ' + node)


def _check_range(data, record):
    for field in ('generator_uuid', 'action_style_uuid'):
        if field in data and data[field] != getattr(record, field):
            raise RelocationError('Stored source identity differs from Clip: ' + record.name)
    if (float(data.get('start', float('nan'))), float(data.get('end', float('nan')))) != (
            record.start_frame, record.end_frame):
        raise RelocationError('Stored range differs from Clip; resolve stale metadata first: ' + record.name)


def _action_attributes(manager, layout, resolved, warnings):
    result = {}
    for action in sorted({x.action_style for x in resolved.values()}):
        users = [r for r in manager.records if resolved[r.record_id].action_style == action]
        interface = action_interface.NodeInterface(action)
        def owner(start, end):
            matches = [r for r in users if intersects((start, end), layout.reserved(layout.original[r.record_id]))]
            if len(matches) == 1:
                r = matches[0]
                a, b = layout.reserved(layout.original[r.record_id])
                if a <= start <= end <= b:
                    return r
            return None
        def delta(r):
            return layout.clips.get(r.record_id, layout.original[r.record_id]).start - r.start_frame
        for index, start, end in cm.action_style_time_ranges(action):
            r = owner(start, end)
            if r and delta(r):
                plug = interface.getTimeRangesPlugName(index)
                result[plug+'.rangeStart'] = start + delta(r)
                result[plug+'.rangeEnd'] = end + delta(r)
            elif any(delta(u) and intersects((start, end), layout.reserved(layout.original[u.record_id])) for u in users):
                warnings.append(f'{cm.short_name(action)} window {index}: ambiguous/shared range left unchanged ({start:.12g}–{end:.12g}).')
        for group in (interface.getActionGroupsIndexMap() or {}):
            plug = interface.getKeysPlugName(group)
            indices = cmds.getAttr(plug, multiIndices=True) or []
            keys = sorted((float(cmds.getAttr(f'{plug}[{i}].ks')), i) for i in indices)
            # Action tags are interval events, not animCurve keys. Move only a
            # fully contained run, including its terminating default (-1) event.
            group_plug = interface.getValidActionGroupsPlugName(group)
            tag_indices = cmds.getAttr(group_plug+'.actionGroupTags', multiIndices=True) or []
            default_tags = {-1} | {i for i in tag_indices if str(cmds.getAttr(f'{group_plug}.actionGroupTags[{i}]')).casefold() == 'default'}
            blocks, block = [], []
            for t, i in keys:
                tag = int(cmds.getAttr(f'{plug}[{i}].ktag'))
                if tag in default_tags and not block:
                    continue
                block.append((t, i))
                if tag in default_tags:
                    blocks.append(block)
                    block = []
            if block:
                warnings.append(f'{cm.short_name(action)} group {group}: open-ended tags from {block[0][0]:.12g} left unchanged; related Jump Guide/Bake may become Stale.')
            moved_indices = set()
            for block in blocks:
                r = owner(block[0][0], block[-1][0])
                if r and delta(r):
                    for t, i in block:
                        result[f'{plug}[{i}].ks'] = t + delta(r)
                        moved_indices.add(i)
                elif any(delta(u) and intersects((block[0][0], block[-1][0]), layout.reserved(layout.original[u.record_id])) for u in users):
                    warnings.append(f'{cm.short_name(action)} group {group}: ambiguous tags {block[0][0]:.12g}–{block[-1][0]:.12g} left unchanged; related Jump Guide/Bake may become Stale.')
            final = [result.get(f'{plug}[{i}].ks', t) for t, i in keys]
            if len(final) != len(set(final)):
                raise RelocationError('Action tag destination collision: ' + plug)
            for block in blocks:
                if not any(i in moved_indices for _, i in block):
                    continue
                a, b = (result[f'{plug}[{block[j][1]}].ks'] for j in (0, -1))
                if any(a <= t <= b and i not in moved_indices for t, i in keys):
                    raise RelocationError('Unmanaged tag inside destination interval: ' + plug)
            if moved_indices:
                final_keys = sorted((result.get(f'{plug}[{i}].ks', t), cmds.getAttr(f'{plug}[{i}].ktag')) for t, i in keys)
                # Native Action Control expects a chronological key array. Keep
                # its sparse slots, preserve every unmoved time/tag pair.
                for i, (t, tag) in zip(sorted(indices), final_keys):
                    result[f'{plug}[{i}].ks'] = t
                    result[f'{plug}[{i}].ktag'] = tag
    return result


def _shift_metadata(data, delta):
    for key in ('start', 'end', 'auto_takeoff', 'auto_peak', 'auto_landing'):
        if data.get(key) is not None:
            data[key] += delta
    for key in ('jump_candidate_ranges',):
        if key in data:
            data[key] = [[t + delta for t in row] for row in data[key]]
    for key in ('jump_vertical_offsets',):
        if key in data:
            data[key] = [[row[0] + delta, row[1]] for row in data[key]]
    if 'jump_bout' in data:
        data['jump_bout'] = [t + delta for t in data['jump_bout']]
    if 'jump_intent' in data:
        data['jump_intent'] = [[row[0]+delta, None if row[1] is None else row[1]+delta, *row[2:]] for row in data['jump_intent']]


def _commit_metadata(manager, plan):
    for guide, payload in plan.guides.items():
        changed = False
        for c in plan.layout.deleted:
            if payload.get('segments', {}).pop(c.record_id, None) is not None:
                changed = True
        for c in plan.layout.moved:
            segment = payload.get('segments', {}).get(c.record_id)
            if not segment:
                continue
            changed = True
            was_unmodified = segment.get('extracted_signature') in set(
                plan.signatures[c.record_id].values()
            )
            _shift_metadata(segment, c.start-plan.layout.original[c.record_id].start)
            if was_unmodified:
                segment['extracted_signature'] = rg.curve_signature(guide, c.start, c.end)
                segment['signature_schema'] = rg.CURVE_SIGNATURE_SCHEMA
            # A modified segment retains its old mismatch, so it stays Modified.
        if changed:
            rg._set_metadata(guide, payload)
    for root, entries in plan.roots.items():
        changed = False
        for entry in entries:
            key = entry.get('record_id')
            if key in {c.record_id for c in plan.layout.renamed}:
                entry['name'] = plan.layout.clips[key].name
                changed = True
            if key not in {c.record_id for c in plan.layout.moved}:
                continue
            changed = True
            c = plan.layout.clips[key]
            _shift_metadata(entry, c.start-plan.layout.original[key].start)
            if entry.get('guide_signature') in set(plan.signatures.get(key, {}).values()):
                guide = next(g for g, p in plan.guides.items() if key in p.get('segments', {}))
                entry['guide_signature'] = rg.curve_signature(guide, c.start, c.end)
                entry['guide_signature_schema'] = rg.CURVE_SIGNATURE_SCHEMA
        if changed:
            rm._set_prepared_entries(root, entries)
            legacy_id = cmds.getAttr(root+'.'+rm.EXPORT_RECORD_ATTR)
            if legacy_id in {c.record_id for c in plan.layout.moved}:
                c = plan.layout.clips[legacy_id]
                cmds.setAttr(root+'.'+rm.EXPORT_START_ATTR, c.start)
                cmds.setAttr(root+'.'+rm.EXPORT_END_ATTR, c.end)
    for c in plan.layout.moved:
        r = manager.get(c.record_id)
        r.start_frame, r.end_frame = c.start, c.end
    for c in plan.layout.renamed:
        manager.get(c.record_id).name = c.name
    for c in plan.layout.deleted:
        manager.delete(c.record_id)  # Preserves strict exporter mapping tombstones.
    for c in plan.layout.added:
        record = _as_record(c)
        manager.validate_record(record, exclude_record_id=c.record_id)
        manager.records.append(record)
    manager.save()


def relocate_clips(manager, layout, failure_hook=None, force=False):
    """Re-preflight immediately; one chunk, verified keys, metadata and rollback.

    failure_hook is an integration-test seam called after staging / placed (before validation) / keys / metadata.
    """
    plan = preflight(manager, layout)
    if plan.conflicts and not force:
        raise ForceableConflict(plan)
    if not plan.layout.dirty:
        return plan
    curves = sorted({r.curve for r in [*plan.ranges, *plan.removals]})
    before = {curve: curve_snapshot(curve) for curve in curves}
    expected = deepcopy(before)
    evaluations = []
    for curve in curves:
        owners = [r for r in plan.ownership if r.curve == curve]
        removed = [r for r in plan.removals if r.curve == curve]
        expected[curve]['keys'] = []
        for key in before[curve]['keys']:
            t = key[0]
            if t in plan.conflicts.get(curve, ()) or any(r.start <= t <= r.end for r in removed):
                continue
            r = next((r for r in plan.ranges if r.curve == curve and r.start <= t <= r.end), None)
            expected[curve]['keys'].append((t + (r.delta if r else 0), *key[1:]))
        expected[curve]['keys'].sort(key=lambda k: k[0])
        # Evaluation belongs only between actual keys of the same managed owner.
        # Empty Pre/Post tails and extrapolation are not authored Clip content.
        for r in owners:
            if r.record_id not in layout.clips:
                continue
            times = [k[0] for k in before[curve]['keys'] if r.start <= k[0] <= r.end]
            probes = set(times)
            for a, b in zip(times, times[1:]):
                probes.update(a+(b-a)*f for f in (0.25, 0.5, 0.75))
            for t in sorted(probes):
                value = cmds.keyframe(curve, query=True, eval=True, time=(t,t))[0]
                evaluations.append((r, t, value))
    poses = []
    topology = {}
    for root, entries in plan.roots.items():
        if not any(e.get('record_id') in {c.record_id for c in layout.moved} for e in entries):
            continue
        nodes = [root, *rm._export_joint_map_by_relative_key(root).values()]
        for node in nodes:
            topology[node] = (cm.node_uuid(node), cmds.listRelatives(node,parent=True,fullPath=True) or [])
        for entry in entries:
            key = entry.get('record_id')
            if key not in layout.clips or key not in layout.original:
                continue
            delta = layout.clips[key].start-layout.original[key].start
            keyed_times = sorted({k[0] for r in plan.ownership
                                  if r.kind == 'Canonical bake' and r.record_id == key
                                  for k in before.get(r.curve, {}).get('keys', [])
                                  if r.start <= k[0] <= r.end})
            for t in keyed_times:
                for node in nodes:
                    poses.append((node,t+delta,cmds.getAttr(node+'.worldMatrix[0]',time=t)))
    # Empty, disjoint staging intervals beyond every source/destination key.
    high = max([0.0] + [k[0] for s in before.values() for k in s['keys']] +
               [r.end+r.delta for r in plan.ranges]) + 10000
    staged = []
    for r in plan.ranges:
        staged.append((r, high - r.start))
        high += r.end-r.start + 100
    if not math.isfinite(high) or high > 1e12:
        raise RelocationError('Timeline exceeds safe staging precision.')
    metadata_before = ({manager.metadata_node+'.'+cm.DATA_ATTR: plan.token} if manager.metadata_node else {})
    metadata_before.update({g+'.'+rg.GUIDE_METADATA_ATTR: cmds.getAttr(g+'.'+rg.GUIDE_METADATA_ATTR) for g in plan.guides})
    for root in plan.roots:
        for attr in (rm.EXPORT_PREPARED_RANGES_ATTR, rm.EXPORT_START_ATTR, rm.EXPORT_END_ATTR):
            metadata_before[root+'.'+attr] = cmds.getAttr(root+'.'+attr)
    metadata_before.update({plug: cmds.getAttr(plug) for plug in plan.attributes})
    chunk_open = False
    wrote = False
    try:
        cmds.undoInfo(openChunk=True, chunkName=CHUNK)
        chunk_open = True
        # A guaranteed owned undo item makes even first-operation failures safe.
        if manager.metadata_node:
            cmds.setAttr(manager.metadata_node+'.'+cm.DATA_ATTR, plan.token, type='string')
            wrote = True
        else:
            # Create a guaranteed undoable sentinel before the multi-command save.
            sentinel = cmds.createNode('network', name='MME_TimelineTransaction', skipSelect=True)
            wrote = True
            manager.save()
            cmds.delete(sentinel)
        for curve, times in plan.conflicts.items():
            for t in times:
                cmds.cutKey(curve, time=(t,t), clear=True)
        for r in plan.removals:
            cmds.cutKey(r.curve, time=(r.start,r.end), clear=True)
        for r, offset in staged:
            cmds.keyframe(r.curve, edit=True, animation='objects', time=(r.start, r.end),
                          relative=True, timeChange=offset, option='over', adjustBreakdown=False)
        if failure_hook:
            failure_hook('staging')
        for r, offset in staged:
            cmds.keyframe(r.curve, edit=True, animation='objects',
                          time=(r.start+offset, r.end+offset), relative=True,
                          timeChange=r.delta-offset, option='over', adjustBreakdown=False)
        if failure_hook:
            failure_hook('placed')
        for curve in curves:
            if (not cmds.objExists(curve) and not expected[curve]['keys']
                    and any(r.curve == curve for r in plan.removals)):
                # Native cutKey deletes an empty animCurve when the final Guide
                # segment is deleted. Its owning Guide node stays; Undo restores
                # the curve UUID and all keys. This is not permitted for moves.
                continue
            if not _equivalent(expected[curve], curve_snapshot(curve)):
                raise RelocationError('Native key/tangent fidelity check failed: ' + curve)
        drift = {}
        for r, old_time, value in evaluations:
            t = old_time+r.delta
            actual = cmds.keyframe(r.curve, query=True, eval=True, time=(t,t))[0]
            if not _equivalent(value, actual):
                # Key snapshots above remain hard. Derived interpolation is Maya's
                # responsibility; keep one worst sample per curve for the report.
                error = abs(value-actual)
                if r.curve not in drift or error > drift[r.curve]['error']:
                    drift[r.curve] = _diagnostic(r, old_time, value, actual, before[r.curve],
                        next((offset for item, offset in staged if item == r), None), layout)
        plan.interpolation_diagnostics = [drift[c] for c in sorted(drift)]
        if drift:
            plan.warnings.append(f'Interpolation changed on {len(drift)} curves (including automatic tangent recalculation). '
                                 'Managed key values are preserved. No Force Apply is required.')
            for d in sorted(drift.values(), key=lambda d: d['error'], reverse=True)[:5]:
                plan.warnings.append(f"{', '.join(d['channel'])}: max sampled error {d['error']:.12g} "
                                     f"(channel units), {d['sample_old']:g} → {d['sample_final']:g}")
        for node, t, matrix in poses:
            if not _equivalent(matrix,cmds.getAttr(node+'.worldMatrix[0]',time=t)):
                raise RelocationError(f'Canonical world pose changed: {node} at {t:g}')
        for node, identity in topology.items():
            if identity != (cm.node_uuid(node),cmds.listRelatives(node,parent=True,fullPath=True) or []):
                raise RelocationError('Canonical hierarchy/identity changed: '+node)
        if failure_hook:
            failure_hook('keys')
        for plug, value in plan.attributes.items():
            cmds.setAttr(plug, value)
        _commit_metadata(manager, plan)
        if failure_hook:
            failure_hook('metadata')
        for guide, payload in plan.guides.items():
            if not _equivalent(rg.metadata_for(guide), payload):
                raise RelocationError('Final Guide metadata verification failed: ' + guide)
        for root, entries in plan.roots.items():
            if not _equivalent(rm._prepared_entries(root), entries):
                raise RelocationError('Final prepared metadata verification failed: ' + root)
        if capture_layout(cm.ClipManager()).original != layout.clips:
            raise RelocationError('Final scene layout differs from proposal.')
        for plug, value in plan.attributes.items():
            if not _equivalent(cmds.getAttr(plug), value):
                raise RelocationError('Final action time verification failed: ' + plug)
        cmds.undoInfo(closeChunk=True)
        chunk_open = False
    except Exception as error:
        if chunk_open:
            cmds.undoInfo(closeChunk=True)
        if not wrote:
            raise
        if cmds.undoInfo(query=True, undoName=True) != CHUNK:
            raise RelocationError('Rollback blocked: layout undo chunk is no longer at queue top.') from error
        try:
            cmds.undo()
        except Exception as rollback_error:
            raise RelocationError('Rollback failed; stop editing and recover the scene.') from rollback_error
        manager.load()
        if capture_layout(manager).original != layout.original or any(not _equivalent(cmds.getAttr(p), v) for p, v in metadata_before.items()) or any(
                not _equivalent(before[c], curve_snapshot(c)) for c in curves):
            raise RelocationError('Rollback verification failed; stop editing and recover the scene.') from error
        raise
    return plan


def _as_record(c):
    return cm.ClipRecord(c.record_id, c.name, c.generator, c.action_style, c.start, c.end)


def propose_add(manager, layout, generator, duration, action_style=None):
    """Reuse ClipManager first-fit and validation against in-memory proposal."""
    import uuid
    generator = cm.require_node(generator, cm.GENERATOR_NODE_TYPE, 'Generator')
    actions = cm.action_style_nodes(generator)
    action_style = action_style or (actions[0][1] if actions else '')
    if not action_style:
        raise RelocationError('The current Generator has no Action Style.')
    virtual = cm.ClipManager(auto_load=False)
    virtual.records = [_as_record(c) for c in layout.clips.values()]
    start, end = virtual.next_available_range(generator, duration)
    record = cm.ClipRecord(str(uuid.uuid4()), cm.next_clip_name(virtual.records), cm.node_uuid(generator),
                           cm.node_uuid(action_style), start, end)
    resolved = virtual.validate_record(record)
    clip = LayoutClip(record.record_id, record.name, character_export.character_identity(resolved.character),
                      record.generator_uuid, record.action_style_uuid, start, end)
    layout.clips[clip.record_id] = clip
    return clip


def _diagnostic(r, t, before_value, after_value, snapshot, offset, layout):
    def neighbours(keys, time):
        left = [k for k in keys if k[0] <= time]
        right = [k for k in keys if k[0] >= time]
        def describe(k):
            return {'time': k[0], 'in': k[3]['inTangentType'], 'out': k[3]['outTangentType']} if k else None
        return {'left': describe(left[-1] if left else None), 'right': describe(right[0] if right else None)}
    original = layout.original[r.record_id]
    classification = ('moved owned range' if r.delta else 'stationary Clip owned range')
    if t < original.start or t > original.end:
        classification += ' / reserved Pre/Post'
    return {'source_curve': r.curve,
            'staging_curve': r.curve, 'staging_range': [r.start+offset, r.end+offset] if offset is not None else None,
            'staging_note': 'Native time staging on the same curve; comparison is FINAL only. TMP in a name is not ownership.',
            'channel': cmds.listConnections(r.curve+'.output', source=False, destination=True, plugs=True) or [],
            'kind': r.kind, 'record_id': r.record_id, 'old_range': [r.start,r.end],
            'new_range': [r.start+r.delta,r.end+r.delta], 'delta': r.delta,
            'sample_old': t, 'sample_final': t+r.delta, 'before': before_value, 'after': after_value,
            'error': abs(before_value-after_value), 'classification': classification,
            'old_neighbours': neighbours(snapshot['keys'],t),
            'final_neighbours': neighbours(curve_snapshot(r.curve)['keys'],t+r.delta)}
