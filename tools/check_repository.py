"""Check staged content without printing potential private/secret values."""
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATTERNS = {
    'personal path': re.compile(r'/(?:Users|home)/[^\s/]+/'),
    'installed Maya absolute path': re.compile(r'/(?:Applications/Autodesk|usr/autodesk)/'),
    'credential token': re.compile(r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{25,}|AKIA[A-Z0-9]{16})'),
    'private key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----'),
    'email': re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}'),
}
FORBIDDEN = {'.pyc','.log','.ma','.mb','.fbx','.bundle','.dll','.dylib','.so','.weights'}


def main():
    names = subprocess.check_output(['git','diff','--cached','--name-only','--diff-filter=ACM','-z'],cwd=ROOT).decode().split('\0')
    problems=[];count=0
    for name in filter(None,names):
        count+=1
        path=pathlib.Path(name)
        if path.suffix in FORBIDDEN or '__pycache__' in path.parts or path.name in ('.DS_Store','results.json'):
            problems.append((name,'generated/proprietary candidate'))
        data=subprocess.check_output(['git','show',':'+name],cwd=ROOT)
        if path.suffix=='.png':continue
        try:text=data.decode('utf-8')
        except UnicodeDecodeError:
            problems.append((name,'unexpected binary'));continue
        for label,pattern in PATTERNS.items():
            if pattern.search(text):problems.append((name,label))
    for name,label in problems:print(f'{name}: {label} (value withheld)')
    print(f'Checked {count} staged files; {len(problems)} findings.')
    return bool(problems)


if __name__=='__main__':raise SystemExit(main())
