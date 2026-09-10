"""Register this checkout in a user-selected Maya modules directory."""
import argparse
import os
from pathlib import Path


def install(directory):
    root = Path(__file__).resolve().parents[1]
    directory = Path(directory).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / 'MotionMakerExtendedEditor.mod'
    try:
        relative = os.path.relpath(root / 'motionmaker_extended', directory)
    except ValueError:  # Different Windows drives cannot have a relative path.
        relative = str(root / 'motionmaker_extended')
    content = '+ MotionMakerExtendedEditor 0.16.1 ' + relative.replace(os.sep, '/') + '\nscripts: .\n'
    if target.exists() and target.read_text() != content:
        raise SystemExit('A different module registration already exists; inspect/remove it before installing.')
    target.write_text(content)
    print('Module registration written. Restart Maya; keep this checkout at its current location.')
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--modules-dir', required=True, help='An existing Maya module search directory')
    install(parser.parse_args().modules_dir)
