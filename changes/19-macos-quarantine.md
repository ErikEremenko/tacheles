- **Fixed: the macOS instructions described a prompt most people will never see.** The README said
  the installer "clears the quarantine flag the download carries"; the installer deliberately
  leaves it in place, and the same README said so correctly sixty lines further down. Whether
  macOS blocks the binary depends on how it arrived, so the installer now checks and says which
  case you are in:
  - Installed with the `curl` line: **no prompt**. The quarantine flag is attached by the
    application that downloads a file, and the Unix networking tools are not among them, so there
    is nothing to allow. An Apple silicon binary still needs at least an ad-hoc signature to run
    at all, and PyInstaller applies one at build time.
  - Downloaded in a browser and expanded by double-clicking: quarantined, **and so is every file
    in the folder**. *Open Anyway* covers the file you launched, and you may be asked again as the
    bundled libraries load. The installer names the one command that clears the folder, states
    plainly what it gives up, and still will not run it for you.
- The installer now says **`tacheles setup`** as the next step whenever macOS blocked the binary,
  because setup has already failed inside the installer by that point.
