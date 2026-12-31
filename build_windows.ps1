param([switch]$UseExistingEnvironment)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$python='.build\venv\Scripts\python.exe'
if (-not $UseExistingEnvironment) {
    py -3.12 -m venv .build\venv
    if ($LASTEXITCODE) { throw 'Python 3.12 x64 is required for packaging.' }
    & $python -m pip install --only-binary=:all: pyinstaller==6.22.3 -r requirements.txt
    if ($LASTEXITCODE) { throw 'Could not install build dependencies.' }
    # Without their own dependencies: RapidOCR would otherwise add a second, full OpenCV.
    & $python -m pip install --only-binary=:all: --no-deps -r requirements-ai.txt
    if ($LASTEXITCODE) { throw 'Could not install the AI packages.' }
}
& $python -m PyInstaller --noconfirm --windowed --onedir --noupx --name TapeCut --distpath dist --workpath .build\work --specpath .build --collect-all imageio_ffmpeg --collect-all av --add-data "$PSScriptRoot\TapeCut-guide.png;." --add-data "$PSScriptRoot\models;models" --add-data "$PSScriptRoot\requirements-ai.txt;." --add-data "$PSScriptRoot\LICENSE.md;." --add-data "$PSScriptRoot\THIRD-PARTY.md;." --collect-all onnxruntime --collect-all cv2 --collect-all rapidocr_onnxruntime --collect-all tokenizers --hidden-import metadata_ai --hidden-import look --hidden-import mobileclip --hidden-import ai_setup --paths "$PSScriptRoot\src" "$PSScriptRoot\src\event_first.py"
if ($LASTEXITCODE) { throw 'Application build failed.' }
$test=Start-Process -FilePath "$PSScriptRoot\dist\TapeCut\TapeCut.exe" -ArgumentList '--self-test' -WorkingDirectory "$PSScriptRoot\.build" -PassThru -Wait -WindowStyle Hidden
if ($test.ExitCode) { throw 'See .build\TapeCut-self-test.txt for failed application checks.' }
& $python packaging\build_msi.py
if ($LASTEXITCODE) { throw 'MSI creation failed.' }
