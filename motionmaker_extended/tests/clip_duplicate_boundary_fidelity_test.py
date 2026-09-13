"""Weighted Path clipboard boundaries and Duplicate-owned fidelity semantics."""
import os
import sys
from copy import deepcopy

import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from motionmaker_extended import clip_manager as cm
from motionmaker_extended import clip_duplicate as duplicate
from motionmaker_extended import timeline_relocation as tr


cmds.loadPlugin('motionMaker', quiet=True)
cmds.file(new=True, force=True)
cmds.currentUnit(time='film')
character = cmds.motionMaker(
    addCharacter='adsk_canine', namespace='duplicate_weighted', characterVersion=1
)[0]
generator = cmds.motionMaker(character, addGenerator=True)[0]
cmds.motionMaker(generator, addPathLocator=True)
action = cmds.motionMaker(generator, addActionStyle='basic_wolf')[0]
path = cm.path_for_generator(generator)
manager = cm.ClipManager()
source = manager.add('Weighted', generator, action, 25, 124)
# This second managed range makes Add's next first-fit target [321, 420],
# reserved [297, 444], immediately after its Post at 296.
manager.add('Blocker', generator, action, 173, 272)
assert manager.next_available_range(generator, 100) == (321.0, 420.0)

# Source reserved [1, 148] has real neighbours on both sides.  Its last key is
# stepped, matching production authoring.  The target's left neighbour at 296
# is also protected and must remain unchanged.
for time, value in (
    (-20, -8), (1, 0), (50, 12), (100, -3), (148, 20),
    (149, 6), (220, 11), (296, 4),
):
    cmds.setKeyframe(path, attribute='translateX', time=time, value=value,
                     inTangentType='linear', outTangentType='linear')
curve = cmds.listConnections(
    path + '.translateX', source=True, destination=False, type='animCurve'
)[0]
cmds.keyTangent(curve, edit=True, weightedTangents=True)
cmds.keyTangent(curve, edit=True, time=(148, 148), outTangentType='step')
cmds.keyTangent(curve, edit=True, time=(296, 296), outTangentType='step')

before = tr.curve_snapshot(curve)
source_keys = [key for key in before['keys'] if 1 <= key[0] <= 148]
delta = 296.0
expected = deepcopy(before)
expected['keys'] += [(key[0] + delta, *key[1:]) for key in source_keys]
expected['keys'].sort(key=lambda key: key[0])

# Prove the fixture recreates the production refusal before testing the fix.
cmds.undoInfo(openChunk=True, chunkName='Duplicate weighted probe')
cmds.copyKey(curve, time=(1, 148), option='keys', clipboard='api')
cmds.pasteKey(curve, time=(297,), option='merge', clipboard='api')
for key in (source_keys[0], source_keys[-1]):
    destination = key[0] + delta
    cmds.keyTangent(curve, edit=True, time=(destination, destination),
                    inTangentType=key[3]['inTangentType'],
                    outTangentType=key[3]['outTangentType'])
raw = tr.curve_snapshot(curve)
cmds.undoInfo(closeChunk=True)
assert not tr._equivalent(expected, raw)
assert duplicate._copy_snapshot_equivalent(expected, raw, 297, 444)
raw_first = next(key for key in raw['keys'] if key[0] == 297)
raw_last = next(key for key in raw['keys'] if key[0] == 444)
assert (raw_first[3]['inWeight'] != source_keys[0][3]['inWeight']
        or raw_last[3]['outWeight'] != source_keys[-1][3]['outWeight'])
assert raw_last[3]['outTangentType'] == 'step'
cmds.undo()
assert tr._equivalent(before, tr.curve_snapshot(curve))

# The actual service now accepts only those two outward differences.
cmds.flushUndo()
created = duplicate.duplicate_clip(manager, source.record_id)
assert (created.start_frame, created.end_frame) == (321.0, 420.0)
after = tr.curve_snapshot(curve)
assert duplicate._copy_snapshot_equivalent(expected, after, 297, 444)
created_last = next(key for key in after['keys'] if key[0] == 444)
assert created_last[3]['outTangentType'] == 'step'

# Every original key, including keys outside the source range, is unchanged.
after_by_time = {key[0]: key for key in after['keys']}
assert all(tr._equivalent(key, after_by_time[key[0]]) for key in before['keys'])
assert cmds.undoInfo(query=True, undoName=True) == duplicate.CHUNK
cmds.undo()
manager.load()
assert len(manager.records) == 2
assert tr._equivalent(before, tr.curve_snapshot(curve))
cmds.redo()
manager.load()
assert manager.get(created.record_id).name == 'Weighted_Copy'
assert duplicate._copy_snapshot_equivalent(
    expected, tr.curve_snapshot(curve), 297, 444
)
cmds.undo()
manager.load()
print('PASS production-like weighted boundary normalization, step, outside keys and Undo/Redo', flush=True)


# Pure verifier mutations prove that only first.inWeight and last.outWeight are
# excluded.  These snapshots deliberately use fixed tangents so fixed angles
# and all other stored fields participate in the comparison.
def tangent(seed):
    return {
        'inTangentType': 'fixed', 'outTangentType': 'fixed',
        'inAngle': seed + .1, 'outAngle': seed + .2,
        'inWeight': seed + .3, 'outWeight': seed + .4,
        'lock': False, 'weightLock': True,
    }


strict = {
    'keys': [
        (100.0, 1.0, False, tangent(1)),
        (110.0, 2.0, True, tangent(2)),
        (120.0, 3.0, False, tangent(3)),
    ],
    'weighted': [True], 'pre': 1, 'post': 2, 'uuid': 'curve-uuid',
}


def changed_key(index, field, value):
    candidate = deepcopy(strict)
    candidate['keys'][index][3][field] = value
    return candidate


assert duplicate._copy_snapshot_equivalent(
    strict, changed_key(0, 'inWeight', 999), 100, 120
)
assert duplicate._copy_snapshot_equivalent(
    strict, changed_key(2, 'outWeight', 999), 100, 120
)
for candidate in (
    changed_key(0, 'outWeight', 999),
    changed_key(2, 'inWeight', 999),
    changed_key(1, 'inWeight', 999),
    changed_key(1, 'outWeight', 999),
    changed_key(1, 'inTangentType', 'linear'),
    changed_key(1, 'inAngle', 999),
    changed_key(1, 'lock', True),
    changed_key(1, 'weightLock', False),
):
    assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)
candidate = deepcopy(strict)
candidate['keys'][1] = (110.0, 999.0, True, candidate['keys'][1][3])
assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)
candidate = deepcopy(strict)
candidate['keys'][1] = (111.0, 2.0, True, candidate['keys'][1][3])
assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)
candidate = deepcopy(strict)
candidate['keys'].pop(1)
assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)
candidate = deepcopy(strict)
candidate['keys'][1] = (110.0, 2.0, False, candidate['keys'][1][3])
assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)
for field, value in (
    ('weighted', [False]), ('pre', 0), ('post', 0), ('uuid', 'different')
):
    candidate = deepcopy(strict)
    candidate[field] = value
    assert not duplicate._copy_snapshot_equivalent(strict, candidate, 100, 120)

# A single copied key owns neither tangent side outside its zero-length span.
single = deepcopy(strict)
single['keys'] = [strict['keys'][1]]
candidate = deepcopy(single)
candidate['keys'][0][3]['inWeight'] = 777
candidate['keys'][0][3]['outWeight'] = 888
assert duplicate._copy_snapshot_equivalent(single, candidate, 110, 110)
candidate['keys'][0][3]['inAngle'] = 999
assert not duplicate._copy_snapshot_equivalent(single, candidate, 110, 110)
print('PASS outward-only exclusion; internal weights, values, times, count and metadata remain strict', flush=True)

# A generic verification refusal retains the concrete curve/channel without
# the disproven advice that an outgoing Step always isolates an Auto incoming
# tangent. Unsafe managed-boundary preservation has its own precise error.
message = str(duplicate._path_copy_verification_error('pathLocator_translateX'))
assert 'Path key copy verification failed: pathLocator_translateX' in message
assert 'Setting the preceding key to Step' not in message
boundary = duplicate._BoundaryTangent(
    'pathLocator_translateX', 296.0, 'in', ('record-id',), {}, True
)
boundary_message = str(
    duplicate._boundary_preservation_error('pathLocator_translateX', boundary)
)
assert 'neighbouring managed Path animation' in boundary_message
assert 'frame 296 (incoming)' in boundary_message
print('PASS Path verification and managed-boundary errors are precise', flush=True)

cmds.quit(force=True)
