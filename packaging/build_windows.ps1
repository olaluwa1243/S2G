# Build S2G for Windows: a folder with its own Python + S2G + PySide6, as a portable zip and an installer.
#
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#   $env:PYTHON_VERSION = "3.13"   # optional
#
# Output (in dist\):
#   S2G-<version>-windows-x64.zip          unzip anywhere, double-click "Start S2G.vbs"
#   S2G-<version>-windows-x64-setup.exe    installer (Start Menu entry, no admin needed), if Inno Setup is available
$ErrorActionPreference = "Stop"
$Root = (Resolve-Path "$PSScriptRoot\..").Path
$PyV = if ($env:PYTHON_VERSION) { $env:PYTHON_VERSION } else { "3.13" }
$Version = (Select-String -Path "$Root\pyproject.toml" -Pattern '^version = "(.*)"').Matches[0].Groups[1].Value
$Work = Join-Path ([IO.Path]::GetTempPath()) ("s2g-build-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$App = Join-Path $Root "dist\S2G"
Write-Host "Building S2G $Version for Windows (Python $PyV)"
New-Item -ItemType Directory -Force $Work | Out-Null

try {
    # 1. build tools in a throwaway venv
    python -m venv "$Work\tools"
    & "$Work\tools\Scripts\python.exe" -m pip install -q --upgrade pip build uv
    if ($LASTEXITCODE -ne 0) { throw "installing build tools failed" }
    $UV = "$Work\tools\Scripts\uv.exe"

    # 2. a portable Python (uv downloads python-build-standalone, which can be moved around)
    Write-Host "Getting a portable Python $PyV"
    & $UV python install $PyV --install-dir "$Work\py" --no-bin
    if ($LASTEXITCODE -ne 0) { throw "couldn't download Python" }
    $PySrc = Get-ChildItem "$Work\py" -Directory | Where-Object { $_.Name -like "cpython-$PyV*windows*" } | Select-Object -First 1
    if (-not $PySrc) { throw "portable Python not found" }
    if (Test-Path $App) { Remove-Item -Recurse -Force $App }
    New-Item -ItemType Directory -Force $App | Out-Null
    Copy-Item -Recurse $PySrc.FullName "$App\python"
    $Py = "$App\python\python.exe"

    # 3. S2G and the GUI library into that Python
    Write-Host "Installing S2G and PySide6"
    & "$Work\tools\Scripts\python.exe" -m build --wheel --outdir "$Work\wheel" $Root | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "building the wheel failed" }
    $Wheel = (Get-ChildItem "$Work\wheel\s2gui-*.whl" | Select-Object -First 1).FullName
    & $UV pip install --quiet --python $Py --break-system-packages --no-cache $Wheel "PySide6-Essentials>=6.8"
    if ($LASTEXITCODE -ne 0) { throw "installing S2G failed" }
    Get-ChildItem "$App\python" -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force "$App\python\Lib\test", "$App\python\Lib\idlelib" -ErrorAction SilentlyContinue

    # 4. furniture: marker (so S2G knows how it was installed), icon, a double-click launcher
    Set-Content -Path "$App\python\S2G_BUNDLE" -Value $Version
    Copy-Item "$Root\s2gui\assets\s2g.ico" "$App\S2G.ico"
    Copy-Item "$Root\LICENSE" "$App\LICENSE.txt"
    Copy-Item "$Root\packaging\windows\Start S2G.vbs" "$App\Start S2G.vbs"

    # 5. a quick self-test of the bundle: imports, and it can read a script
    $env:QT_QPA_PLATFORM = "offscreen"
    $env:PYTHONUTF8 = "1"
    & $Py -c "import s2gui, PySide6; from s2gui.gui import window; print('imports ok', s2gui.__version__)"
    if ($LASTEXITCODE -ne 0) { throw "the bundled S2G doesn't start" }
    Set-Content -Path "$Work\t.py" -Value "import argparse`np = argparse.ArgumentParser()`np.add_argument('--n', type=int)`np.parse_args()"
    & $Py -m s2gui analyze "$Work\t.py" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "the bundled S2G can't analyze a script" }

    # 6. zip
    $Zip = "$Root\dist\S2G-$Version-windows-x64.zip"
    if (Test-Path $Zip) { Remove-Item $Zip }
    Compress-Archive -Path $App -DestinationPath $Zip -CompressionLevel Optimal
    Write-Host "OK $Zip"

    # 7. installer (Inno Setup), if present
    $Iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
    if (-not $Iscc) { foreach ($p in "C:\Program Files (x86)\Inno Setup 6\ISCC.exe", "C:\Program Files\Inno Setup 6\ISCC.exe") { if (Test-Path $p) { $Iscc = $p } } }
    if ($Iscc) {
        & $Iscc "/DAppVersion=$Version" "/DSourceDir=$App" "/DOutDir=$Root\dist" "$Root\packaging\windows\s2g.iss"
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
        Write-Host "OK $Root\dist\S2G-$Version-windows-x64-setup.exe"
    } else {
        Write-Host "Inno Setup not found: skipped the installer (the zip is done). Install it with: choco install innosetup"
    }
} finally {
    Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
}
