# tacheles installer for Windows. Per user: no administrator rights, nothing outside your profile.
#
#   irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex
#
# It downloads the latest release's tacheles.exe (self-contained: no Python needed) into
# %LOCALAPPDATA%\Programs\Tacheles, adds that folder to your PATH, creates a Start-menu entry and a
# shortcut in your Startup folder so tacheles runs at login, then runs `tacheles setup`, which asks
# for your OpenAI API key once and starts it. Run it again to update; your settings are kept.
#
# To install a tacheles.exe you already have (a build from a pull request), point TACHELES_EXE at
# it first:
#
#   $env:TACHELES_EXE = "$HOME\Downloads\tacheles.exe"; irm https://raw.githubusercontent.com/ErikEremenko/tacheles/main/install.ps1 | iex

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

    $new = "$exe.new"
    if ($env:TACHELES_EXE) {
        Copy-Item -LiteralPath $env:TACHELES_EXE -Destination $new -Force
        Write-Host "  using $env:TACHELES_EXE"
    } else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        $url = "https://github.com/$repo/releases/latest/download/tacheles.exe"
        try {
            Invoke-WebRequest -Uri $url -OutFile $new -UseBasicParsing
        } catch {
            throw "Could not download $url ($($_.Exception.Message)). If no release has a tacheles.exe yet, download one from a build and set TACHELES_EXE, see the top of this script."
        }
    }
    # Downloaded files carry a "came from the internet" mark that makes SmartScreen ask; this one
    # was fetched on purpose. The exe is not code-signed, so this is the only check skipped.
    Unblock-File -LiteralPath $new
    Move-Item -LiteralPath $new -Destination $exe -Force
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
