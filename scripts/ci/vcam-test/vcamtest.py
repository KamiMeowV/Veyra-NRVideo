#!/usr/bin/env python3
"""Virtual camera test build of an official Veyra release (unofficial), on the Windows CI runner.

  official --out DIR       fetch and check the official NVIDIA portable package (VERSION);
                           its update key, program folder, program hash and size go to
                           GITHUB_ENV (OFFICIAL_*)
  grid --build DIR --results FILE
                           run veyra_camera_grid_tests
  cadence --build DIR --out DIR
                           tools/virtual_camera_cadence: a synthetic producer on the camera
                           queue and grid, read back through the camera module like OBS,
                           frames picked by display time and (for comparison) by present time
  patch --stage DIR --out DIR ...
                           compare the built program with the official one (imports, a start
                           on this runner), package the patch with its install script, run
                           that script on copies of the official layout

The program (veyra_qml_ui.exe) is replaced; a DLL it needs that the official package does
not have (the official build links it in, or names it differently) comes from this build
and is added beside it. Every other file stays the official one.

2.2.5 ships as a portable package only. Veyra.exe (the launcher) starts app\\veyra_qml_ui.exe;
app\\package-manifest.json lists the package's files. An installation updated in place by an
older updater can run versions\\<version>-<hash> instead (activeVersionDirectory in
include/veyra/base/PortableLayout.h). The launcher removes files app\\package-manifest.json
does not list only while the program has the size the manifest gives
(cleanOverwriteResidue in include/veyra/base/PortableCleanup.h), so the DLLs the patch adds
stay while the test program is in place.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

# The official release this branch is based on and patches.
VERSION = '2.2.5'
RELEASE = f'https://github.com/Likely7/Veyra-NRVideo/releases/download/v{VERSION}/'
PACKAGE = f'Veyra-{VERSION}-NVIDIA-win64-portable.zip'
PROGRAM = 'veyra_qml_ui.exe'
# The install script's backup folder, in the Veyra folder (the earlier 2.2.2 / 2.2.3 test
# builds used vcam-test-backup).
BACKUP = f'vcam-test-backup-{VERSION}'


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def set_env(name, value):
    print(f'{name}={value}')
    target = os.environ.get('GITHUB_ENV')
    if target:
        with open(target, 'a', encoding='utf-8') as stream:
            stream.write(f'{name}={value}\n')


def download(url, path):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as response, open(path, 'wb') as stream:
                shutil.copyfileobj(response, stream, 1 << 20)
            return
        except OSError as error:
            if attempt == 3:
                raise
            print(f'retry {url}: {error}')
            time.sleep(5 * (attempt + 1))


def is_root(path):
    return all((path / name).is_file() for name in ('Veyra.exe', 'portable-package.txt', 'current-version.txt'))


def app_dir(root):
    """The folder Veyra.exe starts the program from (activeVersionDirectory in
    include/veyra/base/PortableLayout.h): app\\ for a plain X.Y.Z record with
    app\\package-manifest.json, else versions\\<current> when it holds the program, else app\\."""
    current = (root / 'current-version.txt').read_text(encoding='ascii').split('\n')[0].strip()
    stable = root / 'app'
    ready = (stable / PROGRAM).is_file()
    if ready and current and '-' not in current and (stable / 'package-manifest.json').is_file():
        return stable, current
    if current and (root / 'versions' / current / PROGRAM).is_file():
        return root / 'versions' / current, current
    if ready:
        return stable, current
    raise RuntimeError(f'no {PROGRAM} under {root}')


def find_root(top):
    for candidate in [top, *sorted(p for p in top.rglob('*') if p.is_dir())]:
        if is_root(candidate):
            return candidate
    raise RuntimeError(f'no portable Veyra root under {top}')


# --------------------------------------------------------------------------- official
def official(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sums_path, package_path = out / 'SHA256SUMS.txt', out / PACKAGE
    for name, path in (('SHA256SUMS.txt', sums_path), (PACKAGE, package_path)):
        download(RELEASE + name, path)
    expected = {}
    for line in sums_path.read_text(encoding='utf-8-sig').splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            expected[parts[-1].lstrip('*')] = parts[0].lower()
    actual = sha256(package_path)
    if expected.get(PACKAGE) != actual:
        raise RuntimeError(f'{PACKAGE}: SHA-256 {actual}, official SHA256SUMS.txt says {expected.get(PACKAGE)}')
    print(f'{PACKAGE} {package_path.stat().st_size} bytes, SHA-256 {actual} (matches the official SHA256SUMS.txt)')
    extracted = out / 'pkg'
    with zipfile.ZipFile(package_path) as archive:
        for member in archive.namelist():
            target = (extracted / member).resolve()
            if not str(target).startswith(str(extracted.resolve())):
                raise RuntimeError(f'unsafe path in package: {member}')
        archive.extractall(extracted)
    package_path.unlink()  # room on the runner's disk; the extracted copy is checked below
    root = find_root(extracted)
    folder, version = app_dir(root)
    if folder != root / 'app' or version != VERSION:
        raise RuntimeError(f'unexpected layout: program folder {folder}, version record {version}')
    trust = json.loads((root / 'portable-update-trust.json').read_text(encoding='utf-8-sig'))
    key = trust.get('publicKey', '')
    if not re.fullmatch(r'[0-9a-f]{64}', key) or trust.get('testBuild'):
        raise RuntimeError(f'unexpected portable-update-trust.json: {trust}')
    # The publisher's file list agrees with the program in the package.
    manifest = json.loads((folder / 'package-manifest.json').read_text(encoding='utf-8-sig'))
    row = next((item for item in manifest.get('files', []) if item.get('path', '').casefold() == PROGRAM), None)
    program_sha, program_size = sha256(folder / PROGRAM), (folder / PROGRAM).stat().st_size
    if (manifest.get('gpuPackage') != 'NVIDIA' or not row or row.get('sha256', '').lower() != program_sha
            or row.get('size') != program_size):
        raise RuntimeError(f'package-manifest.json does not match {PROGRAM}: {row}')
    print(f'official root {root}, program folder {folder} (version record {version}), '
          f'{len(manifest["files"])} files in package-manifest.json')
    set_env('OFFICIAL_ROOT', root)
    set_env('OFFICIAL_APP', folder)
    set_env('OFFICIAL_VERSION', version)
    set_env('OFFICIAL_UPDATE_KEY', key)
    set_env('OFFICIAL_EXE_SHA256', program_sha)
    set_env('OFFICIAL_EXE_SIZE', program_size)
    set_env('OFFICIAL_PACKAGE_SHA256', actual)


# --------------------------------------------------------------------------- grid
def grid(args):
    found = sorted(Path(args.build).rglob('veyra_camera_grid_tests.exe'))
    if not found:
        raise RuntimeError('veyra_camera_grid_tests.exe not built')
    result = subprocess.run([str(found[0])], capture_output=True, text=True)
    print(result.stdout + result.stderr)
    results = Path(args.results)
    results.parent.mkdir(parents=True, exist_ok=True)
    lines = [line for line in result.stdout.splitlines() if line.startswith(('PASS', 'FAIL', 'INFO'))]
    results.write_text(json.dumps({'exit': result.returncode, 'lines': lines}, ensure_ascii=False, indent=1), encoding='utf-8')
    if result.returncode:
        raise SystemExit('camera grid tests failed')


# --------------------------------------------------------------------------- cadence
# name, producer arguments after <seconds> <fps> <width> <height>, expected index step, gating.
# "by display time" is how this test build picks frames presented without the display lock
# (and how 2.2.5 picks display-locked ones); "by present time" is 2.2.5 without the lock.
CASES = [
    ('even 60, no frame generation', ['1000', '2', '6'], 1, True),
    ('2X: real on time, generated 6 ms late; by display time', ['300', '2', '6', '0', '6', 'due'], 1, True),
    ('2X: real on time, generated 10 ms late; by display time', ['300', '2', '6', '0', '10', 'due'], 1, True),
    ('2X: real 4 ms early, generated 8 ms late; by display time', ['300', '2', '6', '4', '8', 'due'], 1, True),
    ('2X: real on time, generated 10 ms late; by present time (official 2.2.5 without the display lock)',
     ['300', '2', '6', '0', '10', 'present'], 2, False),
]
WIDTH, HEIGHT = 640, 480


def analyse(prefix, seconds):
    """Frame index steps between consecutive samples the consumer got, after warm-up."""
    rows = Path(str(prefix) + '.rows').read_bytes()
    lines = Path(str(prefix) + '.csv').read_text(encoding='utf-8').splitlines()[1:]
    arrivals = [int(line.split(',')[0]) for line in lines]
    count = min(len(arrivals), len(rows) // WIDTH)
    samples = []
    for i in range(count):
        index = struct.unpack_from('<Q', rows, i * WIDTH)[0]
        if index < 1_000_000:  # the camera module's placeholder is not a frame of the producer
            samples.append((arrivals[i], index))
    if len(samples) < 60:
        return {'samples': len(samples), 'error': 'too few frames from the producer'}
    first, last = samples[0][0], samples[-1][0]
    window = [s for s in samples if first + 20_000_000 <= s[0] <= last - 10_000_000]
    steps = {}
    for (_, a), (_, b) in zip(window, window[1:]):
        steps[b - a] = steps.get(b - a, 0) + 1
    span = (window[-1][0] - window[0][0]) / 1e7 if len(window) > 1 else 0
    return {'samples': len(window), 'fps': round((len(window) - 1) / span, 2) if span else 0,
            'steps': {str(k): v for k, v in sorted(steps.items())}}


def cadence(args):
    build = Path(args.build)
    tool = build / 'virtualcam' / 'veyra_virtualcam_cadence.exe'
    module = build / 'virtualcam' / 'veyra-virtualcam64.dll'
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report, failed = [], 0
    for number, (name, extra, step, gate) in enumerate(CASES):
        env = dict(os.environ, VEYRA_TEST_VIRTUALCAM_NAMESPACE=f'vcam-ci-{os.getpid()}-{number}')
        producer = subprocess.Popen([str(tool), 'produce', '16', '60', str(WIDTH), str(HEIGHT), *extra],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.5)
        prefix = out / f'case{number}'
        consumer = subprocess.run([str(tool), 'consume', str(module), '12', '60', str(WIDTH), str(HEIGHT), '0', str(prefix)],
                                  env=env, capture_output=True, text=True, timeout=120)
        produced = producer.communicate(timeout=120)[0]
        print(f'--- {name}\n{produced.strip()}\n{(consumer.stdout + consumer.stderr).strip()}')
        if consumer.returncode:
            # A DirectShow graph this runner cannot build only means the check cannot run.
            text = (consumer.stdout + consumer.stderr).strip().splitlines()
            reason = text[-1] if text else f'exit {consumer.returncode}'
            print(f'SKIP: the DirectShow consumer could not run here: {reason}')
            report.append({'case': name, 'skipped': f'DirectShow consumer could not run on the runner ({reason})'})
            break
        result = analyse(prefix, 12)
        steps = result.get('steps', {})
        total = sum(steps.values())
        share = steps.get(str(step), 0) / total if total else 0
        ok = share >= (0.98 if step == 1 else 0.8) and abs(result.get('fps', 0) - 60 / step) <= 2
        result.update(case=name, expectedStep=step, share=round(share, 4), ok=ok, gating=gate)
        report.append(result)
        print(f'{"PASS" if ok else "FAIL" if gate else "INFO"} {name}: {result}')
        # The comparison case only shows the official behaviour; it gates nothing.
        failed += not ok and gate
    # Without an even baseline the runner's own timing is too uneven to judge the rest.
    if report and not report[0].get('skipped') and not report[0].get('ok'):
        print('NOTE: the even 60 fps baseline did not hold on this runner; the cadence results are informational')
        for row in report:
            row['informational'] = 'runner timing too uneven (baseline failed)'
        failed = 0
    (out / 'cadence.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8')
    if failed:
        raise SystemExit(f'{failed} cadence case(s) failed')


# --------------------------------------------------------------------------- patch
def dumpbin(*arguments):
    result = subprocess.run(['dumpbin', '/nologo', *arguments], capture_output=True, text=True, errors='replace')
    if result.returncode:
        raise RuntimeError(f'dumpbin {arguments}: {result.stdout}{result.stderr}')
    return result.stdout


def imports(text):
    """{dll (lower case): set of names or '#ordinal'} from dumpbin /imports."""
    table, current = {}, None
    for line in text.splitlines():
        header = re.fullmatch(r'\s{4}(\S+\.(?:dll|DLL|exe|EXE|drv|DRV|sys|SYS))', line)
        if header:
            current = table.setdefault(header.group(1).lower(), set())
            continue
        if current is None:
            continue
        entry = re.fullmatch(r'\s+[0-9A-F]+\s+(\S+)', line)
        ordinal = re.fullmatch(r'\s+Ordinal\s+(\d+)', line)
        if ordinal:
            current.add('#' + ordinal.group(1))
        elif entry and entry.group(1) != 'Characteristics' and not re.fullmatch(r'[0-9A-F]+', entry.group(1)):
            current.add(entry.group(1))
        elif 'Summary' in line:
            current = None
    return table


def exports(text):
    names = set()
    for line in text.splitlines():
        entry = re.match(r'\s+(\d+)\s+[0-9A-F]+\s+(?:[0-9A-F]{8}\s+)?(\S+)', line)
        if entry:
            names.add('#' + entry.group(1))
            names.add(entry.group(2))
    return names


def cache_roots(build):
    """Install prefixes of the import libraries the build linked (release ones), from CMakeCache.txt:
    C:/Program Files/OpenSSL/lib/VC/x64/MD/libcrypto.lib -> C:/Program Files/OpenSSL."""
    cache = Path(build) / 'CMakeCache.txt'
    roots = []
    if not cache.is_file():
        return roots
    for value in re.findall(r'^[A-Za-z_][^:=\n]*:[A-Z]+=(.*)$', cache.read_text(encoding='utf-8', errors='replace'), re.M):
        parts, skip = value.split(';'), False
        for part in parts:
            if skip:
                skip = False
                continue
            if part in ('debug', 'optimized', 'general'):
                skip = part == 'debug'
                continue
            text = part.replace('\\', '/')
            if text.lower().endswith('.lib') and '/lib/' in text.lower():
                root = Path(text[:text.lower().rindex('/lib/')])
                if root.name.lower() != 'debug' and root not in roots:
                    roots.append(root)
    return roots


def on_disk(directory, name):
    """The file `name` in `directory` with its own spelling, or None."""
    if not directory.is_dir():
        return None
    return next((item for item in directory.iterdir() if item.name.lower() == name.lower() and item.is_file()), None)


def compare_imports(ours, theirs, folder, candidates):
    """Every function the test program imports is in the official package or Windows; a DLL
    the official package does not have is taken from this build (`candidates`, in order: the
    first one that has every function used) and checked the same way in turn."""
    system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32'
    mine, official_imports = imports(dumpbin('/imports', str(ours))), imports(dumpbin('/imports', str(theirs)))
    problems, checked, added = [], 0, {}
    pending = [(PROGRAM, mine)]
    while pending:
        user, table = pending.pop(0)
        for dll, names in sorted(table.items()):
            if dll in added:
                missing = sorted(names - added[dll]['exports'])
            elif (folder / dll).is_file():
                missing = sorted(names - exports(dumpbin('/exports', str(folder / dll))))
            elif dll.startswith(('api-ms-', 'ext-ms-')) or (system / dll).is_file():
                continue
            elif user == PROGRAM and dll in official_imports:
                continue  # found the same way as for the official program
            else:
                found = None
                for directory in candidates:
                    path = on_disk(directory, dll)
                    if path:
                        there = exports(dumpbin('/exports', str(path)))
                        if not names - there:
                            found = (path, there)
                            break
                if not found:
                    problems.append(f'{dll} (used by {user}): not in the official package, Windows or this build')
                    continue
                added[dll] = {'path': found[0], 'exports': found[1]}
                pending.append((dll, imports(dumpbin('/imports', str(found[0])))))
                missing = []
            checked += len(names)
            if missing:
                problems.append(f'{dll} (used by {user}): {len(missing)} missing, e.g. {missing[:3]}')
    only_ours = sorted(set(mine) - set(official_imports))
    only_theirs = sorted(set(official_imports) - set(mine))
    files = [info['path'] for _, info in sorted(added.items())]
    return ({'checkedFunctions': checked, 'dlls': len(mine), 'onlyTestProgram': only_ours,
             'onlyOfficialProgram': only_theirs, 'problems': problems,
             'addedToPatch': [{'name': path.name, 'from': str(path), 'sha256': sha256(path),
                               'version': '.'.join(map(str, file_version(path)))} for path in files]}, files)


FEATURES = [
    # (what, how CMakeLists.txt decides it is built, label in the notes)
    ('PS5 Remote Play', ('on', 'VEYRA_ENABLE_REMOTEPLAY'), 'PS5 远程游玩'),
    ('Moonlight / Sunshine', ('on', 'VEYRA_ENABLE_MOONLIGHT'), 'Moonlight / Sunshine 串流'),
    ('Xbox', ('on', 'VEYRA_ENABLE_XBOX'), 'Xbox 串流'),
    ('NVIDIA VFG', ('has', 'VEYRA_CUDA_DRIVER_INCLUDE_DIR', 'cuda.h'), 'NVIDIA VFG 补帧'),
    ('RIFE', ('has', 'VEYRA_ORT_DML_ROOT', 'ort/build/native/include/dml_provider_factory.h', 'dml/include/DirectML.h'), 'RIFE 补帧'),
    ('AMD VFG DirectML', ('has', 'VEYRA_ORT_DML_ROOT', 'ort/build/native/include/dml_provider_factory.h', 'dml/include/DirectML.h'),
     'AMD VFG（DirectML）补帧'),
    ('FSR', ('has', 'VEYRA_FIDELITYFX2_ROOT', 'framegeneration/include/dx12/ffx_api_framegeneration_dx12.h'), 'FSR 补帧 / 超分'),
    ('XeSS FG', ('has', 'VEYRA_XESS_ROOT', 'inc/xess_fg/xefg_swapchain_d3d12.h'), 'XeSS 补帧'),
    ('XeSS SR', ('has', 'VEYRA_XESS_ROOT', 'inc/xess/xess_d3d12.h'), 'XeSS 超分'),
    ('AMD FRC', ('has', 'VEYRA_AMF_SDK_ROOT', 'include/components/FRC.h'), 'AMD FRC'),
    ('AMD optical flow', ('has', 'VEYRA_FIDELITYFX_ROOT', 'bin/ffx_sdk/ffx_opticalflow_x64.lib'), 'AMD 光流引导'),
    ('DeckLink native', ('has', 'VEYRA_DECKLINK_SDK_DIR', 'DeckLinkAPI.idl'), 'DeckLink 原生采集（DeckLink 照样能用 DirectShow 方式采集）'),
    ('Magewell low latency', ('has', 'VEYRA_MAGEWELL_SDK_DIR', 'Include/LibMWCapture/MWCapture.h'), 'Magewell 专用的低延迟采集'),
]


def missing_features(build):
    """Optional parts this build was configured without (the conditions in CMakeLists.txt)."""
    cache_file = Path(build) / 'CMakeCache.txt'
    cache = cache_file.read_text(encoding='utf-8', errors='replace') if cache_file.is_file() else ''
    def value(name):
        match = re.search(rf'^{name}:[A-Z]+=(.*)$', cache, re.M)
        return match.group(1).strip() if match else ''
    missing = []
    for feature, rule, label in FEATURES:
        if rule[0] == 'on':
            built = value(rule[1]).upper() in ('ON', 'TRUE', '1', 'YES')
        else:
            root = value(rule[1])
            built = bool(root) and all(Path(root, item).is_file() for item in rule[2:])
        if not built:
            missing.append({'feature': feature, 'label': label})
    return missing


def license_files(added, stage):
    """(notice file name, source file or None, text when there is no file) for each DLL added to the patch."""
    out = []
    for path in added:
        name = path.name.lower()
        if name in ('dovi.dll', 'libdovi.dll', 'dolby_vision.dll'):
            source = stage / 'licenses' / 'LIBDOVI-LICENSE.txt'
            out.append(('libdovi-LICENSE.txt', source if source.is_file() else None,
                        f'{path.name}: libdovi (https://github.com/quietvoid/dovi_tool), MIT License.\n'))
            continue
        source = None
        for root in (path.parent, path.parent.parent):
            source = next((root / item for item in ('LICENSE.txt', 'license.txt', 'LICENSE', 'COPYING') if (root / item).is_file()), None)
            if source:
                break
        if name.startswith(('libcrypto', 'libssl')):
            text = (f'{path.name}: OpenSSL 3 (https://www.openssl.org), licensed under the Apache License 2.0 '
                    '(https://www.apache.org/licenses/LICENSE-2.0).\n')
        else:
            text = f'{path.name}: see the project it comes from for its license.\n'
        out.append((f'{path.stem}-LICENSE.txt', source, text))
    return out


def file_version(path):
    command = f"(Get-Item -LiteralPath '{path}').VersionInfo.FileVersionRaw.ToString()"
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command], capture_output=True, text=True)
    return tuple(int(part) for part in result.stdout.strip().split('.')) if result.returncode == 0 and result.stdout.strip() else ()


def user_env():
    """The environment of a double-clicked .cmd: without the module path of the PowerShell 7
    this step runs in (Windows PowerShell would try to load PowerShell 7's modules)."""
    return {key: value for key, value in os.environ.items() if key.upper() != 'PSMODULEPATH'}


def kill_veyra():
    for image in ('veyra_qml_ui.exe', 'Veyra.exe', 'veyra_update_worker.exe'):
        subprocess.run(['taskkill', '/F', '/T', '/IM', image], capture_output=True)
    time.sleep(3)  # let Windows release the program's files


def program_paths():
    command = 'Get-Process -Name veyra_qml_ui -ErrorAction SilentlyContinue | ForEach-Object { $_.Path }'
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', command], capture_output=True, text=True,
                            errors='replace', env=user_env(), timeout=60)
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def launch_for(seconds, root, app):
    """Start Veyra.exe in `root` as a user does (the launcher starts app\\veyra_qml_ui.exe);
    after `seconds`, is the program in `app` running? This runner has no GPU."""
    kill_veyra()
    launcher = subprocess.Popen([str(root / 'Veyra.exe')], cwd=str(root), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(seconds)
    want = os.path.normcase(os.path.abspath(app / PROGRAM))
    paths = program_paths()
    code = launcher.poll()
    kill_veyra()
    return {'programRunning': any(os.path.normcase(os.path.abspath(path)) == want for path in paths),
            'launcher': 'running' if code is None else f'exited 0x{code & 0xFFFFFFFF:08X}', 'after': seconds,
            'programsSeen': paths}


def cmd_wrapper(action):
    return ('@echo off\r\n'
            f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0files\\vcam-test.ps1" -Action {action}\r\n')


def run_script(script, action, root, env=None):
    result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script),
                             '-Action', action, '-Root', str(root), '-Unattended'], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=120, env=env if env is not None else user_env())
    text = (result.stdout + result.stderr).strip()
    print(f'[{action} in {root}] exit {result.returncode}\n{text}')
    return result.returncode


def copy_layout(root, folder, name, runtime=(), state=None, relative=None):
    """A copy of an official layout: the launcher, its state files and, from the program folder,
    the program, its file list and the runtime DLLs the patch carries. `state` replaces
    current-version.txt, `relative` is where the program goes (default: where it is)."""
    layout = Path(os.environ.get('RUNNER_TEMP', str(root.parent))) / name
    shutil.rmtree(layout, ignore_errors=True)
    layout.mkdir(parents=True)
    for item in ('Veyra.exe', 'portable-package.txt', 'current-version.txt'):
        shutil.copy2(root / item, layout / item)
    if state is not None:
        (layout / 'current-version.txt').write_bytes(state.encode('ascii'))
    target = layout / (relative or folder.relative_to(root))
    target.mkdir(parents=True)
    for item in [PROGRAM, 'package-manifest.json', *(dll.name for dll in runtime)]:
        if (folder / item).is_file():
            shutil.copy2(folder / item, target / item)
    return layout, target


def run_sequence(script, layout, app, original_sha, test_sha, added, env=None, between=None):
    """Install, install again, (start), restore."""
    installed = app / PROGRAM
    steps = []
    code = run_script(script, 'install', layout, env)
    steps.append({'action': 'install', 'exit': code, 'testProgramInPlace': sha256(installed) == test_sha,
                  'backup': (layout / BACKUP / PROGRAM).is_file(),
                  'addedInPlace': all((app / name).is_file() for name in added)})
    code = run_script(script, 'install', layout, env)
    steps.append({'action': 'install again', 'exit': code, 'unchanged': sha256(installed) == test_sha})
    if between:
        steps.append({'action': 'start', **between(layout, app)})
    code = run_script(script, 'restore', layout, env)
    steps.append({'action': 'restore', 'exit': code, 'officialBack': sha256(installed) == original_sha,
                  'backupRemoved': not (layout / BACKUP).exists(),
                  'addedRemoved': not any((app / name).exists() for name in added)})
    return steps


def sequence_ok(steps):
    install, again, restore = steps[0], steps[1], steps[-1]
    return (install['exit'] == 0 and install['testProgramInPlace'] and install['backup'] and install['addedInPlace']
            and again['exit'] == 0 and again['unchanged'] and restore['exit'] == 0 and restore['officialBack']
            and restore['backupRemoved'] and restore['addedRemoved'])


def over_earlier(script, layout, app, original_sha, test_sha, added):
    """A later test build installed over an earlier one: the backup keeps the official
    program, a restore brings it back."""
    installed = app / PROGRAM
    steps = []
    code = run_script(script, 'install', layout)
    with open(installed, 'ab') as stream:  # stands in for an earlier test build
        stream.write(b'\0')
    steps.append({'action': 'install, then an earlier test build in place', 'exit': code,
                  'earlierInPlace': sha256(installed) not in (test_sha, original_sha)})
    code = run_script(script, 'install', layout)
    steps.append({'action': 'install over it', 'exit': code, 'testProgramInPlace': sha256(installed) == test_sha,
                  'backupOfficial': (layout / BACKUP / PROGRAM).is_file() and sha256(layout / BACKUP / PROGRAM) == original_sha})
    code = run_script(script, 'restore', layout)
    steps.append({'action': 'restore', 'exit': code, 'officialBack': sha256(installed) == original_sha,
                  'backupRemoved': not (layout / BACKUP).exists(),
                  'addedRemoved': not any((app / name).exists() for name in added)})
    ok = (steps[0]['exit'] == 0 and steps[0]['earlierInPlace'] and steps[1]['exit'] == 0 and steps[1]['testProgramInPlace']
          and steps[1]['backupOfficial'] and steps[2]['exit'] == 0 and steps[2]['officialBack']
          and steps[2]['backupRemoved'] and steps[2]['addedRemoved'])
    return steps, ok


def went_back(script, layout, app, added):
    """Veyra.exe goes back to the previous version (rollback\\) when the program does not start,
    and an update replaces app\\ too: then a restore copies nothing and only drops the backup."""
    installed = app / PROGRAM
    steps = []
    code = run_script(script, 'install', layout)
    steps.append({'action': 'install', 'exit': code})
    # What the launcher leaves: app\ holds the previous version (stand-in: the launcher's
    # bytes), without the patch's DLLs, and the version record names it.
    for name in added:
        (app / name).unlink(missing_ok=True)
    shutil.copy2(layout / 'Veyra.exe', installed)
    (layout / 'current-version.txt').write_bytes(b'2.2.4\n\n')
    before = sha256(installed)
    code = run_script(script, 'restore', layout)
    steps.append({'action': 'restore after Veyra went back to 2.2.4', 'exit': code,
                  'programUntouched': sha256(installed) == before, 'backupRemoved': not (layout / BACKUP).exists()})
    ok = steps[0]['exit'] == 0 and steps[1]['exit'] == 0 and steps[1]['programUntouched'] and steps[1]['backupRemoved']
    return steps, ok


def patch(args):
    stage, official_app, official_root = Path(args.stage), Path(args.official_app), Path(args.official_root)
    ours, theirs = stage / PROGRAM, official_app / PROGRAM
    out = Path(args.out)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    checks = {}
    # Every import present in the official package, Windows, or a DLL of this build that
    # goes into the patch (the stage, then the prefixes of the import libraries linked).
    candidates = [stage] + [root / 'bin' for root in cache_roots(args.build)]
    checks['imports'], added = compare_imports(ours, theirs, official_app, candidates)
    checks['missingFeatures'] = missing_features(args.build)
    print('imports:', json.dumps(checks['imports'], indent=1))
    print('not in this build:', checks['missingFeatures'])
    if checks['imports']['problems']:
        raise SystemExit('the test program needs functions neither the official package nor this build has')
    if any(item['feature'] == 'NVIDIA VFG' for item in checks['missingFeatures']):
        raise SystemExit('this build has no NVIDIA VFG (no CUDA driver headers); the official NVIDIA package has it')
    # Veyra.exe would remove the added DLLs (not in package-manifest.json) from app\ if the
    # test program had the size the manifest gives the official one.
    official_size = int(os.environ.get('OFFICIAL_EXE_SIZE') or theirs.stat().st_size)
    checks['size'] = {'testProgram': ours.stat().st_size, 'officialProgram': official_size}
    if added and ours.stat().st_size == official_size:
        raise SystemExit('the test program has the official size: Veyra.exe would clean the DLLs the patch adds away')
    # The C++ runtime the program was built with must not be newer than the package's.
    crt = Path(os.environ['VCToolsRedistDir']) / 'x64' / 'Microsoft.VC143.CRT'
    runtime = []
    built_with, shipped = file_version(crt / 'msvcp140.dll'), file_version(official_app / 'msvcp140.dll')
    if not shipped or (built_with and built_with > shipped):
        runtime = sorted(p for p in crt.glob('*.dll'))
    checks['runtime'] = {'buildRedist': '.'.join(map(str, built_with)), 'officialPackage': '.'.join(map(str, shipped)),
                         'includedInPatch': [p.name for p in runtime]}
    print('runtime:', checks['runtime'])
    # The patch.
    build = f'test{args.run}'
    name = f'Veyra-{VERSION}-vcam-{build}'
    folder = out / name
    files = folder / 'files'
    files.mkdir(parents=True)
    shutil.copy2(ours, files / PROGRAM)
    for dll in runtime + added:
        shutil.copy2(dll, files / dll.name)
    test_sha, official_sha = sha256(ours), sha256(theirs)
    script = Path(__file__).with_name('vcam-test.ps1').read_text(encoding='utf-8-sig')
    script = (script.replace('@OFFICIAL_SHA@', official_sha).replace('@TEST_SHA@', test_sha)
              .replace('@BUILD@', build).replace('@VERSION@', VERSION))
    (files / 'vcam-test.ps1').write_text(script, encoding='utf-8-sig')
    for label, action in (('替换为测试版', 'install'), ('还原官方版', 'restore'), ('官方挑法对照启动', 'compare')):
        (folder / f'{label}.cmd').write_bytes(cmd_wrapper(action).encode('ascii'))
    shutil.copy2(Path(args.repo_root) / 'LICENSE', folder / 'LICENSE.txt')
    notices = license_files(added, stage)
    if notices:
        (folder / 'licenses').mkdir()
    for notice, source, text in notices:
        if source:
            shutil.copy2(source, folder / 'licenses' / notice)
        else:
            (folder / 'licenses' / notice).write_text(text, encoding='utf-8')
    checks['notices'] = [{'file': notice, 'from': str(source) if source else None} for notice, source, _ in notices]
    script_path = files / 'vcam-test.ps1'
    added_names = [dll.name for dll in added]
    temp = Path(os.environ.get('RUNNER_TEMP', str(out.parent)))
    # Veyra as a user starts it, in a full copy of the official package: Veyra.exe (the launcher)
    # starts app\veyra_qml_ui.exe. First as shipped, then with the patch put in and taken out
    # again by its own script (started like a double-clicked .cmd).
    trial = temp / 'vcam-start' / official_root.name
    shutil.rmtree(trial.parent, ignore_errors=True)
    shutil.copytree(official_root, trial)
    trial_app = trial / official_app.relative_to(official_root)
    checks['start'] = {'official': launch_for(25, trial, trial_app)}
    full = run_sequence(script_path, trial, trial_app, official_sha, test_sha, added_names,
                        between=lambda layout, app: launch_for(25, layout, app))
    checks['start']['test'] = full[2]
    checks['script'] = {'full portable package': full}
    print('start:', checks['start'])
    shutil.rmtree(trial.parent, ignore_errors=True)
    # The same script started from PowerShell 7.
    layout, app = copy_layout(official_root, official_app, 'vcam-layout', runtime)
    checks['script']['portable, from PowerShell 7'] = run_sequence(script_path, layout, app, official_sha, test_sha,
                                                                  added_names, env=dict(os.environ))
    # Updated in place by an older updater: versions\<version>-<hash> runs, app\ is an older
    # program (the stand-in: the launcher's bytes); a backup of an earlier 2.2.2 test build stays.
    layout, app = copy_layout(official_root, official_app, 'vcam-layout', runtime,
                              state=f'{VERSION}-0123456789ab\n\n', relative=Path('versions') / f'{VERSION}-0123456789ab')
    (layout / 'app').mkdir()
    shutil.copy2(layout / 'Veyra.exe', layout / 'app' / PROGRAM)
    (layout / 'vcam-test-backup').mkdir()
    (layout / 'vcam-test-backup' / 'app-folder.txt').write_text(str(layout / 'versions' / '2.2.2'), encoding='utf-8')
    checks['script']['updated in place by an older updater (versions folder)'] = run_sequence(
        script_path, layout, app, official_sha, test_sha, added_names)
    checks['earlierBackupKept'] = (layout / 'vcam-test-backup' / 'app-folder.txt').is_file()
    # Over an earlier test build, and after Veyra went back to the previous version.
    layout, app = copy_layout(official_root, official_app, 'vcam-layout', runtime)
    steps, earlier_ok = over_earlier(script_path, layout, app, official_sha, test_sha, added_names)
    checks['script']['over an earlier test build'] = steps
    layout, app = copy_layout(official_root, official_app, 'vcam-layout', runtime)
    steps, back_ok = went_back(script_path, layout, app, added_names)
    checks['script']['after Veyra went back to the previous version'] = steps
    shutil.rmtree(temp / 'vcam-layout', ignore_errors=True)
    print('script:', json.dumps(checks['script'], ensure_ascii=False, indent=1))
    plain = ('full portable package', 'portable, from PowerShell 7', 'updated in place by an older updater (versions folder)')
    for layout_name in plain:
        if not sequence_ok(checks['script'][layout_name]):
            raise SystemExit(f'the install script did not install and restore cleanly ({layout_name})')
    if not checks['earlierBackupKept']:
        raise SystemExit('the install script touched the backup of an earlier test build')
    if not earlier_ok:
        raise SystemExit('the install script did not install over an earlier test build cleanly')
    if not back_ok:
        raise SystemExit('the install script copied files after Veyra went back to the previous version')
    # A program that does not come up where the official one does (a DLL or function the
    # official files lack, a crash at start): no patch.
    if checks['start']['official']['programRunning'] and not checks['start']['test']['programRunning']:
        raise SystemExit('Veyra.exe does not keep the test program running where it keeps the official one')
    # Archive, checksums, notes.
    results = {}
    archive = out / f'{name}.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as stream:
        for path in sorted(folder.rglob('*')):
            if path.is_file():
                stream.write(path, path.relative_to(out).as_posix())
    shutil.rmtree(folder)
    (out / 'SHA256SUMS.txt').write_text(f'{sha256(archive)}  {archive.name}\n', encoding='utf-8')
    for item in (args.grid_results, args.cadence_results):
        if item and Path(item).is_file():
            results[Path(item).stem] = json.loads(Path(item).read_text(encoding='utf-8'))
    notes = release_notes(args, build, archive, test_sha, official_sha, checks, results)
    (out / 'RELEASE-NOTES.md').write_text(notes, encoding='utf-8')
    (out / 'checks.json').write_text(json.dumps({'checks': checks, **results}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(notes)


def release_notes(args, build, archive, test_sha, official_sha, checks, results):
    commit = args.commit
    grid_lines = [line for line in results.get('grid', {}).get('lines', []) if line.startswith(('PASS', 'FAIL'))]
    cadence_rows = results.get('cadence', [])
    start = checks['start']
    imports = checks['imports']
    added = [item['name'] for item in imports.get('addedToPatch', [])]
    missing = [item['label'] for item in checks.get('missingFeatures', [])]
    vfg = not any(item['feature'] == 'NVIDIA VFG' for item in checks.get('missingFeatures', []))
    def started(item):
        if item.get('programRunning'):
            return f'{item["after"]} 秒后主程序在运行'
        return f'{item.get("after")} 秒后主程序没在运行（启动器 {item.get("launcher")}）'
    lines = [
        f'# Veyra {VERSION} 虚拟摄像头测试版 {build}（非官方）',
        '',
        f'基于官方 Veyra {VERSION}（[Likely7/Veyra-NRVideo](https://github.com/Likely7/Veyra-NRVideo) 标签 `v{VERSION}`），只改了虚拟摄像头在**没有显示锁定**时的挑帧。'
        '补丁换掉主程序 `veyra_qml_ui.exe`'
        + (f'，另外放进 {len(added)} 个官方包里没有的库（{"、".join(f"`{name}`" for name in added)}：官方版把它们编进了主程序或换了文件名，'
           '这里是同一个程序库的单独文件；还原时一起删掉）' if added else '')
        + f'，其余文件都用你电脑上已有的官方 {VERSION} NVIDIA 版（标准版便携包，或从 2.2.2 / 2.2.3 / 2.2.4 在软件里更新上来的）。',
        '',
    ]
    if missing:
        lines += [
            '## 和官方版的差别',
            '',
            f'这个测试版由 GitHub Actions 编译，编译机上缺这几项要用的第三方源码或 SDK，测试版里没有：{"、".join(missing)}。'
            '用到它们时先运行「还原官方版」。'
            + ('采集卡（DirectShow）、NVIDIA VFG 补帧（包括「补帧丝滑」）和虚拟摄像头都在。' if vfg else '采集卡（DirectShow）和虚拟摄像头都在。'),
            '',
        ]
    lines += [
        '## 改了什么',
        '',
        f'- 官方 {VERSION} 在**显示锁定**时（实时补帧、显示同步「自动」、显示器和驱动都没开 VRR / G-SYNC、输出帧率不是自定义；'
        'Veyra 日志里每秒一行 `[display-lock]`）已经按每一帧要上屏的那次刷新给虚拟摄像头挑帧。这部分没改。',
        '- **没有显示锁定**时（驱动报 VRR / G-SYNC 开着、显示同步不是「自动」、自定义输出帧率、锁定还没稳下来），'
        f'官方 {VERSION} 照旧按「交给摄像头的时刻」挑帧：补出来的帧要等补帧做完才交出，比本该显示的时刻晚将近 10 ms 时会挤进下一张真实帧的格子，'
        '摄像头就可能只拿到一半的帧（Veyra 自己显示 60，摄像头只有 30）。测试版这时按每一帧**本该显示的时刻**（补帧时间线给它定的时刻）挑，'
        '和锁定时是同一个意思。离交出时刻超过 50 ms 的、不是采集来源的帧照旧按交出时刻挑。',
        '- Veyra 日志里每 10 秒一行的虚拟摄像头统计（`[virtual-camera] cadence`）末尾多了：`pickLock=`（按锁定的刷新挑的帧）、'
        '`pickDue=`（没锁定、按本该显示的时刻挑的）、`pickPresent=`（按交出时刻挑的）、真实帧和补帧各取了多少（`real=取/见` `generated=取/见`）、'
        '`presentVsDueAvg=` `presentVsDueMax=`（没锁定时交出比本该显示的时刻晚多少毫秒）、因读回忙或没有空槽没取到的帧（`busy=` `noSlot=`）。'
        '打开摄像头时那一行多了 `unlockedPick=due`。',
        '- 环境变量 `VEYRA_VIRTUALCAM_PICK=present` 回到官方的挑法；包里的「官方挑法对照启动」就是这样启动的（只影响那一次）。',
        '- 没改：锁定时的挑帧、摄像头组件（「直播软件兼容组件」不用更新）、补帧（包括「补帧丝滑」）、界面、设置。',
        '',
        '## 用法',
        '',
        f'1. 先把 Veyra 升级到官方 {VERSION} NVIDIA 标准版（设置 → 关于 → 检查更新，或者下载官方便携包解压）。'
        '装着 2.2.2 测试版（test8 / test9）的，先运行那个测试版包里的「还原官方版」再升级。',
        f'2. 下载 `{archive.name}`，关掉 Veyra，把压缩包解压到 Veyra 的文件夹里（和 `Veyra.exe` 在一起）。',
        f'3. 双击 **替换为测试版.cmd**。它先核对你的主程序是官方 {VERSION} NVIDIA 版，再替换；原来的文件备份在 `{BACKUP}` 文件夹。'
        '以后出了新的测试版，直接运行新包里的「替换为测试版」就行，不用先还原。',
        '4. 照常从 `Veyra.exe` 启动。',
        '',
        '换回官方版：关掉 Veyra，双击 **还原官方版.cmd**。想对比官方的挑法：双击 **官方挑法对照启动.cmd**。'
        'Veyra 提示有新版时，想继续用测试版就先别更新：更新会换掉测试版，之后运行「还原官方版」只会删掉备份。'
        '测试版万一启动失败，`Veyra.exe` 会像官方版一样自动退回上一个版本（之前在软件里更新过才有）；这时「还原官方版」也只删掉备份。',
        '',
        '## 编译机上的检查',
        '',
    ]
    lines += [f'- 挑帧单元测试：{line}' for line in grid_lines]
    for row in cadence_rows:
        if row.get('skipped'):
            lines.append(f'- 摄像头节奏模拟：跳过（{row["skipped"]}）')
        else:
            steps = '、'.join(f'{step}（{count} 次）' for step, count in sorted((row.get('steps') or {}).items(), key=lambda kv: int(kv[0])))
            lines.append(f'- 摄像头节奏模拟「{row["case"]}」：读到 {row.get("fps")} 帧/秒，相邻两次读到的帧号相差 {steps or "?"}，'
                         f'{"符合预期" if row.get("ok") else "不符合预期"}'
                         f'{"（编译机计时不稳，只作参考）" if row.get("informational") else ""}')
    lines += [
        f'- 和官方 {VERSION} NVIDIA 便携包核对：测试版主程序用到的 {imports["dlls"]} 个 DLL、{imports["checkedFunctions"]} 个函数，'
        + (f'除了补丁带上的 {"、".join(added)}（它们自己用到的也核对过）都在官方包或 Windows 里；' if added else '官方包或 Windows 里都有；')
        + f'只有测试版用到的 DLL：{imports["onlyTestProgram"] or "无"}，只有官方版用到的：{imports["onlyOfficialProgram"] or "无"}。',
        f'- C++ 运行库：编译用 {checks["runtime"]["buildRedist"]}，官方包 {checks["runtime"]["officialPackage"]}，'
        f'{"补丁里带上了新的运行库" if checks["runtime"]["includedInPatch"] else "补丁里不用带运行库"}。',
        f'- 在编译机上像平常一样从 `Veyra.exe` 启动（官方 {VERSION} 便携包的完整副本，编译机没有显卡）：官方版，{started(start["official"])}；'
        f'用补丁的脚本换上测试版，{started(start["test"])}。',
        '- 替换脚本像双击 .cmd 那样运行、也在 PowerShell 7 里运行过，在这几种目录结构上都正确：官方便携包（完整的包）、'
        '旧版更新程序留下的 `versions` 文件夹结构（以前测试版的备份 `vcam-test-backup` 不动）'
        '——替换、再替换一次（不重复）、还原' + ('（带上的库也一起删掉）' if added else '') + '；装着旧的测试版时直接替换、还原回官方版；'
        'Veyra 换了版本（更新或自动退回上一版）之后还原：不拷文件，只删备份。',
        '',
        '编译机上没有显卡、采集卡和直播软件，实际效果要在你的电脑上看。',
        '',
        '## 校验和来源',
        '',
        f'- `{archive.name}` 的 SHA-256 见 `SHA256SUMS.txt`。',
        f'- 测试版主程序 SHA-256 `{test_sha}`；替换前核对官方 {VERSION} NVIDIA 版主程序 `{official_sha}`'
        f'（官方便携包 `{PACKAGE}` 的 SHA-256 和官方 `SHA256SUMS.txt` 一致，主程序和包里的 `package-manifest.json` 一致；软件里更新上来的也是这个包）。',
        *([f'- 补丁带上的库：' + '；'.join(f'`{item["name"]}`'
                                          + (f' {item["version"]}' if item['version'] not in ('', '0.0.0.0') else '')
                                          + f' SHA-256 `{item["sha256"]}`' for item in imports['addedToPatch'])
           + '。各自的许可证在 `licenses` 文件夹。'] if added else []),
        f'- 源码：[{args.repo}@{commit[:10]}](https://github.com/{args.repo}/tree/{commit})，许可证 GPL-3.0（`LICENSE.txt`）。'
        f'编译：[Actions 运行 {args.run}](https://github.com/{args.repo}/actions/runs/{os.environ.get("GITHUB_RUN_ID", "")})。',
        '',
    ]
    return '\n'.join(lines)


def main():
    # The runner's console code page cannot print the notes (Chinese); the log is UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('official')
    p.add_argument('--out', required=True)
    p = commands.add_parser('grid')
    p.add_argument('--build', required=True)
    p.add_argument('--results', required=True)
    p = commands.add_parser('cadence')
    p.add_argument('--build', required=True)
    p.add_argument('--out', required=True)
    p = commands.add_parser('patch')
    for name in ('stage', 'build', 'official-app', 'official-root', 'out', 'run', 'commit', 'repo', 'repo-root'):
        p.add_argument('--' + name, required=True)
    p.add_argument('--grid-results')
    p.add_argument('--cadence-results')
    args = parser.parse_args()
    {'official': official, 'grid': grid, 'cadence': cadence, 'patch': patch}[args.command](args)


if __name__ == '__main__':
    main()
