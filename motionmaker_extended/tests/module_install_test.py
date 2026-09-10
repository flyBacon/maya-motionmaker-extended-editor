"""Real Maya Module discovery without sys.path insertion or package PYTHONPATH."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[2]
code='''import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
import motionmaker_extended
from pathlib import Path
assert Path(motionmaker_extended.__file__).resolve() == Path(__import__('os').environ['MME_EXPECTED_PACKAGE'])
assert cmds.moduleInfo(moduleName='MotionMakerExtendedEditor',path=True)
assert callable(motionmaker_extended.restore)
print('MODULE_IMPORT_OK')
'''
with tempfile.TemporaryDirectory(prefix='mme_module_') as tmp:
    env=dict(os.environ,MAYA_MODULE_PATH=str(root),PYTHONPATH='',MME_EXPECTED_PACKAGE=str(root/'motionmaker_extended/motionmaker_extended/__init__.py'))
    p=subprocess.run([sys.executable,'-c',code],cwd=tmp,env=env,capture_output=True,text=True)
    print(p.stdout);print(p.stderr)
    assert p.returncode==0 and 'MODULE_IMPORT_OK' in p.stdout and 'Traceback' not in p.stderr
    # Test installation helper's portable registration, including spaces in directory.
    import importlib.util
    spec=importlib.util.spec_from_file_location('installer',root/'tools/install_module.py')
    installer=importlib.util.module_from_spec(spec);spec.loader.exec_module(installer)
    registration=installer.install(Path(tmp)/'user modules')
    installer.install(registration.parent)
    relative=registration.read_text().splitlines()[0].split(' ',3)[3]
    assert (registration.parent/relative).resolve()==root/'motionmaker_extended'
print('MODULE_INSTALL_PASS')
