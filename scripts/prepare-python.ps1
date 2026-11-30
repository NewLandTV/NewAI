param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$probe = 'import struct,sys; sys.exit(0 if sys.version_info[:2]==(3,11) and struct.calcsize(chr(80))==8 else 1)'

function Find-CompatiblePython {
    $ErrorActionPreference = 'Continue'
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $chosen = & $launcher.Source -3.11 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $chosen -and (Test-Path -LiteralPath $chosen)) {
            & $chosen -c $probe
            if ($LASTEXITCODE -eq 0) { return $chosen }
        }
    }
    $paths = @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'))
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python -and $python.Source -notmatch '\\WindowsApps\\') { $paths += $python.Source }
    foreach ($candidate in $paths) {
        if (Test-Path -LiteralPath $candidate) {
            & $candidate -c $probe
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
    }
    return $null
}

$selected = Find-CompatiblePython
if (!$selected -and $CheckOnly) { exit 1 }
if (!$selected) {
    Add-Type -AssemblyName System.Windows.Forms
    $choice = [Windows.Forms.MessageBox]::Show(
        "NewAI에는 Python 3.11 64비트가 필요해요.`n`n[예] 현재 Windows 사용자용 설치 시작`n[아니요] 이미 설치한 python.exe 선택`n[취소] 나가기",
        'NewAI | 실행 환경 준비', 'YesNoCancel', 'Question', 'Button3')
    if ($choice -eq 'Yes') {
        $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
        if ($winget) {
            & $winget.Source install --id Python.Python.3.11 --exact --scope user --architecture x64 --source winget --accept-source-agreements
            $selected = Find-CompatiblePython
        }
        if (!$selected) {
            [void][Windows.Forms.MessageBox]::Show('자동 설치를 마치지 못했어요. 공식 안내에서 사용자용 64비트를 설치한 뒤 이 창을 다시 열어 주세요.', 'NewAI')
            Start-Process 'https://www.python.org/downloads/windows/'
        }
    } elseif ($choice -eq 'No') {
        $dialog = New-Object Windows.Forms.OpenFileDialog
        $dialog.Title = 'Python 3.11 64비트 실행 파일 선택'
        $dialog.Filter = 'Python (python.exe)|python.exe'
        if ($dialog.ShowDialog() -eq 'OK') {
            & $dialog.FileName -c $probe
            if ($LASTEXITCODE -eq 0) { $selected = $dialog.FileName }
            else { [void][Windows.Forms.MessageBox]::Show('이 파일은 Python 3.11 64비트가 아니에요.', 'NewAI') }
        }
    }
}
if (!$selected) { exit 1 }
& $selected -m venv (Join-Path $root '.venv')
exit $LASTEXITCODE
