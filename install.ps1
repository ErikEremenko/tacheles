# tacheles installer for Windows. Per user: no administrator rights, nothing outside your profile.
#
#   irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
#
# It downloads the latest release's Windows build (self-contained: no Python needed) into
# %LOCALAPPDATA%\Programs\Tacheles, adds that folder to your PATH, creates a Start-menu entry and a
# shortcut in your Startup folder so tacheles runs at login, then runs `tacheles setup`, which asks
# for your OpenAI API key once and starts it. Run it again to update; your settings are kept.
#
# tacheles.exe is NOT code-signed, so Windows will warn about it the first time it runs:
# "Windows protected your PC". That warning is correct and this installer does not remove it —
# choose "More info", then "Run anyway" if you are happy to. On a managed or work machine, the
# right answer to that prompt is often not to; see the install notes in the README for a route
# that ships no binary at all.
#
# To install a build you already have (from a pull request), point TACHELES_ZIP at its zip:
#
#   $env:TACHELES_ZIP = "$HOME\Downloads\tacheles-windows.zip"; irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex

& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads 10x slower in PowerShell 5.1

    $repo = 'ErikEremenko/tacheles'
    $dir = Join-Path $env:LOCALAPPDATA 'Programs\Tacheles'
    $exe = Join-Path $dir 'tacheles.exe'

    Write-Host 'Installing tacheles' -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $dir | Out-Null

    # A running copy keeps the file open; stop it so it can be replaced. Setup starts it again.
    Get-Process -Name tacheles -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500

    $zip = Join-Path $env:TEMP 'tacheles-windows.zip'
    if ($env:TACHELES_ZIP) {
        Copy-Item -LiteralPath $env:TACHELES_ZIP -Destination $zip -Force
        Write-Host "  using $env:TACHELES_ZIP"
    } else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $url = "https://github.com/$repo/releases/latest/download/tacheles-windows.zip"
        try {
            Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        } catch {
            throw "Could not download $url ($($_.Exception.Message)). If no release carries tacheles-windows.zip yet, download one from a build and set TACHELES_ZIP, see the top of this script."
        }
    }

    # Expanded, not unpacked at every launch: the build is a folder with the interpreter beside
    # the exe rather than a single file that extracts itself into %TEMP% each time it starts.
    #
    # The "came from the internet" mark is deliberately left in place. Clearing it is what makes
    # Windows stop asking, and on a managed machine stripping that mark is itself the kind of
    # thing security software is watching for. Answer the prompt yourself.
    $staging = Join-Path $env:TEMP 'tacheles-install'
    Remove-Item -Recurse -Force $staging -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $zip -DestinationPath $staging -Force
    Remove-Item -Force $zip -ErrorAction SilentlyContinue
    Get-ChildItem -Path $staging | ForEach-Object {
        Copy-Item -Recurse -Force -LiteralPath $_.FullName -Destination $dir
    }
    Remove-Item -Recurse -Force $staging -ErrorAction SilentlyContinue
    if (-not (Test-Path $exe)) { throw "the download did not contain tacheles.exe" }
    Write-Host "  installed $exe"

    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (-not (($userPath -split ';') -contains $dir)) {
        $parts = @($userPath, $dir) | Where-Object { $_ }
        [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
        Write-Host "  added $dir to your PATH (for new terminals)"
    }
    if (-not (($env:Path -split ';') -contains $dir)) { $env:Path = "$env:Path;$dir" }

    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Startup'))) {
        $link = $shell.CreateShortcut((Join-Path $folder 'Tacheles.lnk'))
        $link.TargetPath = $exe
        $link.Arguments = 'run'
        $link.WorkingDirectory = $dir
        $link.Description = 'tacheles: push-to-talk dictation'
        $link.WindowStyle = 7  # minimised, in case a console shows for a moment
        $link.Save()
    }
    Write-Host '  added tacheles to the Start menu, and to Startup so it runs at login'

    Write-Host ''
    & $exe setup
    if ($LASTEXITCODE -ne 0) {
        Write-Host ''
        Write-Host 'Setup did not finish. Run it again any time with: tacheles setup' -ForegroundColor Yellow
    }
}
