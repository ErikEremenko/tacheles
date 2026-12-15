# tacheles installer for Windows. Per user: no administrator rights, nothing outside your profile.
#
#   irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
#
# It installs tacheles, checks that the build actually works on this machine, and runs
# `tacheles setup`, which asks for your OpenAI API key once, makes `tacheles` a command in every
# terminal, sets it to start at login, and starts it. Run it again to update; settings are kept.
#
# Two ways to install, and it chooses for you:
#
#   the build    a self-contained tacheles.exe, no Python needed. Tried first.
#   Python       `py -m pip install --user` from the newest release. Used when the build will not
#                run on this machine -- a blocked executable, or a DLL it cannot load -- or when
#                you ask for it with $env:TACHELES_MODE = 'python'.
#
# The build is not code-signed, so Windows warns the first time it runs: "Windows protected your
# PC" -> More info -> Run anyway. This installer deliberately does not clear that warning. On a
# managed machine the right answer to it is often not to; Python mode installs no new executable
# of ours at all.
#
# Everything this script decides, it decides here; everything it *does* is a tacheles subcommand,
# so the same logic is tested and so `tacheles uninstall` removes exactly what was created.

& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads 10x slower in PS 5.1

    $repo = 'ErikEremenko/tacheles'
    $dir = Join-Path $env:LOCALAPPDATA 'Programs\Tacheles'
    $exe = Join-Path $dir 'tacheles.exe'
    $mode = if ($env:TACHELES_MODE) { $env:TACHELES_MODE.ToLower() } else { 'auto' }

    function Find-Python {
        foreach ($candidate in @('py', 'python')) {
            $found = Get-Command $candidate -ErrorAction SilentlyContinue
            if (-not $found) { continue }
            # 3.11 is the floor; an older interpreter fails later and less clearly.
            & $candidate -c 'import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
        return $null
    }

    function Install-Build {
        Write-Host 'Installing the self-contained build'
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        Get-Process -Name tacheles -ErrorAction SilentlyContinue |
            Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500

        [Net.ServicePointManager]::SecurityProtocol =
            [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $zip = Join-Path $env:TEMP 'tacheles-windows.zip'
        $base = "https://github.com/$repo/releases/latest/download"
        try {
            Invoke-WebRequest -Uri "$base/tacheles-windows.zip" -OutFile $zip -UseBasicParsing
        } catch {
            # Releases before 0.3.2 carried a single exe. This script is fetched from main, so it
            # has to cope with whatever release is current rather than the one it shipped beside.
            Invoke-WebRequest -Uri "$base/tacheles.exe" -OutFile $exe -UseBasicParsing
            Write-Host '  that release predates the folder layout; installed its single exe'
            return
        }
        $staging = Join-Path $env:TEMP 'tacheles-install'
        Remove-Item -Recurse -Force $staging -ErrorAction SilentlyContinue
        Expand-Archive -LiteralPath $zip -DestinationPath $staging -Force
        Remove-Item -Force $zip -ErrorAction SilentlyContinue
        Get-ChildItem -Path $staging | ForEach-Object {
            Copy-Item -Recurse -Force -LiteralPath $_.FullName -Destination $dir
        }
        Remove-Item -Recurse -Force $staging -ErrorAction SilentlyContinue
        if (-not (Test-Path $exe)) { throw 'the download did not contain tacheles.exe' }
        Write-Host "  unpacked into $dir"
    }

    function Install-Python([string]$py) {
        Write-Host "Installing with $py (no new executable of ours)"
        & $py -m pip install --user --upgrade --quiet `
            "git+https://github.com/$repo" 2>&1 | Write-Host
        if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }
    }

    # ---------------------------------------------------------------- choose and install
    $tacheles = $null
    if ($mode -ne 'python') {
        try {
            Install-Build
            # Does it work on THIS machine? An exe that installs and then cannot load its audio
            # library looks perfectly healthy until the first dictation, which is how an evening
            # went missing. selftest answers that and nothing else.
            & $exe selftest --quiet 2>$null
            if ($LASTEXITCODE -eq 0) {
                $tacheles = @($exe)
            } else {
                Write-Host ''
                Write-Host 'That build does not work on this machine. What it found:'
                & $exe selftest 2>&1 | Write-Host
                Write-Host ''
            }
        } catch {
            Write-Host "  the build could not be installed: $($_.Exception.Message)"
        }
    }

    if (-not $tacheles) {
        $py = Find-Python
        if (-not $py) {
            throw @'
Could not install tacheles.
  The self-contained build does not run here, and no Python 3.11+ was found to fall back to.
  Install Python from https://www.python.org/downloads/ (tick "Add python.exe to PATH"),
  then run this again.
'@
        }
        if ($mode -ne 'python') { Write-Host 'Falling back to a Python install.' }
        Install-Python $py
        $tacheles = @($py, '-m', 'tacheles')
    }

    # ---------------------------------------------------------------- hand over to tacheles
    Write-Host ''
    & $tacheles[0] @($tacheles[1..($tacheles.Length - 1)] + @('setup'))
    if ($LASTEXITCODE -ne 0) {
        Write-Host ''
        Write-Host 'Setup did not finish. Run it again any time with: tacheles setup' -ForegroundColor Yellow
    }
}
