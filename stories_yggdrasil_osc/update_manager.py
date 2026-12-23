from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .tls_runtime import get_ssl_context


@dataclass(frozen=True)
class UpdateEvent:
    kind: str
    ok: bool
    message: str
    data: dict[str, Any]


def _version_tuple(value: str) -> tuple[int, ...]:
    """Order stable releases after their matching pre-builds.

    Examples:
      0.8.21-prebuild.4 < 0.8.21 < 0.8.22-prebuild.1
    """
    text = str(value or "").strip().lstrip("vV")
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-prebuild\.(\d+))?", text, flags=re.I)
    if match:
        major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
        prebuild = match.group(4)
        return (major, minor, patch, 0 if prebuild is not None else 1, int(prebuild or 0))
    parts = [int(x) for x in re.findall(r"\d+", text)[:4]]
    return tuple(parts + [0] * (5 - len(parts)))


def _release_version(release: dict[str, Any]) -> str:
    return str(release.get("tag_name") or release.get("name") or "").lstrip("vV")


def _select_release(releases: list[dict[str, Any]], channel: str) -> dict[str, Any] | None:
    normalized = str(channel or "stable").strip().lower()
    allow_test = normalized in {"test", "test-builds", "test builds", "pre-build", "prebuild"}
    eligible = [
        release for release in releases
        if isinstance(release, dict)
        and not bool(release.get("draft"))
        and (allow_test or not bool(release.get("prerelease")))
        and _release_version(release)
    ]
    if not eligible:
        return None
    return max(eligible, key=lambda release: _version_tuple(_release_version(release)))


def validate_update_archive(archive: Path, expected_version: str) -> None:
    """Reject ambiguous Windows paths and invalid packages before closing the app."""
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        if not entries or len(entries) > 12000:
            raise ValueError("Release contains an invalid number of entries.")
        if sum(e.file_size for e in entries) > 2147483648:
            raise ValueError("Release exceeds unpacked size limit.")
        paths: dict[str, bool] = {}
        spelling: dict[str, str] = {}
        files: dict[str, zipfile.ZipInfo] = {}
        for entry in entries:
            name = entry.filename.replace("\\", "/")
            directory = name.endswith("/")
            parts = name.removesuffix("/").split("/")
            for part in parts:
                if (not part or part in {".", ".."} or part.endswith((" ", "."))
                        or re.search(r'[<>:"|?*\x00-\x1f]', part)
                        or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])",
                                        part.split(".")[0].rstrip(" "))):
                    raise ValueError(f"Invalid Windows archive path: {name!r}")
            if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Unsupported symbolic link: {name!r}")
            key = "/".join(parts).casefold()
            if key in paths:
                raise ValueError(f"Duplicate Windows archive path: {name!r}")
            paths[key] = directory
            if not directory:
                files[key] = entry
            for index in range(1, len(parts) + 1):
                prefix = "/".join(parts[:index])
                previous = spelling.setdefault(prefix.casefold(), prefix)
                if previous != prefix:
                    raise ValueError(f"Case-conflicting archive path: {name!r}")
        for key in paths:
            parent = key
            while "/" in parent:
                parent = parent.rsplit("/", 1)[0]
                if parent in files:
                    raise ValueError(f"File/directory archive conflict: {parent!r}")
        exe = "stories of yggdrasil osc.exe"
        roots = [prefix for prefix in ("", "stories of yggdrasil osc/") if prefix + exe in files]
        if len(roots) != 1:
            raise ValueError("Release does not contain exactly one application root.")
        prefix = roots[0]
        if prefix and any(not (k.startswith(prefix) or k == prefix.rstrip("/")) for k in paths):
            raise ValueError("Release contains files outside its application root.")
        if prefix + "version.json" not in files or not files[prefix + exe].file_size:
            raise ValueError("Release executable or version metadata is missing.")
        metadata = files[prefix + "version.json"]
        if metadata.file_size > 65536:
            raise ValueError("Release version metadata is too large.")
        if json.loads(package.read(metadata).decode("utf-8-sig")).get("version") != expected_version:
            raise ValueError("Release version metadata does not match the requested version.")
        bad = package.testzip()
        if bad is not None:
            raise ValueError(f"ZIP integrity check failed: {bad}")


class UpdateManager:
    """GitHub Releases updater with visible download/install progress."""

    def __init__(self, event_queue: queue.Queue[UpdateEvent], current_version: str) -> None:
        self.events = event_queue
        self.current_version = current_version
        self._busy = False
        self._lock = threading.RLock()

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy

    def _set_busy(self, value: bool) -> bool:
        with self._lock:
            if value and self._busy:
                return False
            self._busy = value
            return True

    def check(self, repo: str, asset_pattern: str = "", channel: str = "stable") -> None:
        if os.getenv("SOY_NPC_DEV_TEST") == "1":
            self._emit("update_error", False, "Updates are disabled in the isolated NPC development artifact.")
            return
        if not self._set_busy(True):
            return
        threading.Thread(
            target=self._check_worker,
            args=(str(repo).strip(), str(asset_pattern).strip(), str(channel or "stable").strip()),
            daemon=True,
            name="StoriesUpdateCheck",
        ).start()

    def download_and_install(self, release: dict[str, Any]) -> None:
        if os.getenv("SOY_NPC_DEV_TEST") == "1":
            self._emit("update_error", False, "Updates are disabled in the isolated NPC development artifact.")
            return
        if not self._set_busy(True):
            return
        threading.Thread(
            target=self._install_worker,
            args=(dict(release),),
            daemon=True,
            name="StoriesUpdateInstall",
        ).start()

    def _emit(self, kind: str, ok: bool, message: str, data: dict[str, Any] | None = None) -> None:
        self.events.put(UpdateEvent(kind, ok, message, data or {}))

    def _progress(self, percent: float, message: str, phase: str) -> None:
        self._emit(
            "update_progress",
            True,
            message,
            {
                "percent": max(0.0, min(100.0, float(percent))),
                "phase": str(phase),
            },
        )

    def _check_worker(self, repo: str, asset_pattern: str, channel: str) -> None:
        try:
            normalized_channel = str(channel or "stable").strip().lower()
            use_test_channel = normalized_channel in {"test", "test-builds", "test builds", "pre-build", "prebuild"}
            channel_label = "Test Builds" if use_test_channel else "Stable"
            self._progress(5, f"Checking GitHub {channel_label} channel for updates…", "check")
            if not repo or "/" not in repo:
                raise RuntimeError("GitHub repository is not configured. Enter owner/repository in Settings.")

            if use_test_channel:
                url = f"https://api.github.com/repos/{repo}/releases?per_page=30"
            else:
                url = f"https://api.github.com/repos/{repo}/releases/latest"

            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "StoriesOfYggdrasilOSC",
                },
            )
            with urllib.request.urlopen(req, timeout=12, context=get_ssl_context()) as response:
                raw = json.loads(response.read().decode("utf-8", errors="replace"))

            if use_test_channel:
                releases = raw if isinstance(raw, list) else []
                release = _select_release(releases, "test")
                if release is None:
                    raise RuntimeError("No Stable or Test Build GitHub release is available.")
            else:
                if not isinstance(raw, dict):
                    raise RuntimeError("GitHub returned an invalid Stable release response.")
                release = raw

            self._progress(70, f"Reading the latest {channel_label} release…", "check")
            latest = _release_version(release)
            assets = release.get("assets") if isinstance(release.get("assets"), list) else []
            chosen = None
            for item in assets:
                name = str(item.get("name") or "")
                if not name.lower().endswith(".zip"):
                    continue
                if asset_pattern and asset_pattern.lower() not in name.lower():
                    continue
                chosen = item
                break
            if chosen is None:
                for item in assets:
                    if str(item.get("name") or "").lower().endswith(".zip"):
                        chosen = item
                        break
            checksum_asset = None
            if chosen is not None:
                chosen_name = str(chosen.get("name") or "")
                checksum_names = {
                    chosen_name + ".sha256",
                    re.sub(r"\.zip$", ".sha256", chosen_name, flags=re.I),
                }
                checksum_asset = next(
                    (item for item in assets if str(item.get("name") or "") in checksum_names),
                    None,
                )
            payload = {
                "available": bool(latest and _version_tuple(latest) > _version_tuple(self.current_version)),
                "current_version": self.current_version,
                "latest_version": latest or self.current_version,
                "release_name": str(release.get("name") or release.get("tag_name") or latest),
                "release_notes": str(release.get("body") or ""),
                "published_at": release.get("published_at"),
                "prerelease": bool(release.get("prerelease")),
                "channel": "test" if use_test_channel else "stable",
                "channel_label": channel_label,
                "asset_name": str((chosen or {}).get("name") or ""),
                "asset_url": str((chosen or {}).get("browser_download_url") or ""),
                "checksum_url": str((checksum_asset or {}).get("browser_download_url") or ""),
                "html_url": str(release.get("html_url") or ""),
            }
            self._progress(100, "Update check complete.", "check")
            if payload["available"]:
                self._emit("update_available", True, f"Version {payload['latest_version']} is available on {channel_label}.", payload)
            else:
                self._emit("update_current", True, f"You are running the latest version for {channel_label}.", payload)
        except Exception as exc:
            self._emit("update_error", False, str(exc), {})
        finally:
            self._set_busy(False)

    def _install_worker(self, release: dict[str, Any]) -> None:
        temp_dir = None
        handed_off = False
        try:
            asset_url = str(release.get("asset_url") or "")
            asset_name = str(release.get("asset_name") or "Stories_OSC_Update.zip")
            expected_version = str(release.get("latest_version") or "").strip()
            if not asset_url:
                raise RuntimeError("The GitHub release has no downloadable Windows ZIP asset.")

            if Path(asset_name).name != asset_name or any(c in asset_name for c in "\\/:"):
                raise ValueError("Invalid update asset filename.")
            temp_dir = Path(tempfile.mkdtemp(prefix="stories_osc_update_"))
            archive = temp_dir / asset_name
            self._progress(1, "Connecting to the release download…", "download")
            req = urllib.request.Request(asset_url, headers={"User-Agent": "StoriesOfYggdrasilOSC"})
            with urllib.request.urlopen(req, timeout=90, context=get_ssl_context()) as response, archive.open("wb") as handle:
                try:
                    total = int(response.headers.get("Content-Length") or 0)
                except Exception:
                    total = 0
                received = 0
                last_percent = -1
                while True:
                    chunk = response.read(1024 * 512)
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    if total > 0:
                        fraction = min(1.0, received / total)
                        percent = int(5 + fraction * 70)
                    else:
                        percent = min(75, 5 + int(received / (1024 * 1024)))
                    if percent != last_percent:
                        last_percent = percent
                        size_text = f"{received / (1024 * 1024):.1f} MB"
                        self._progress(percent, f"Downloading update… {size_text}", "download")

            if not zipfile.is_zipfile(archive):
                raise RuntimeError("Downloaded update is not a valid ZIP archive.")

            self._progress(79, "Verifying the downloaded update…", "verify")
            checksum_url = str(release.get("checksum_url") or "")
            if checksum_url:
                checksum_req = urllib.request.Request(checksum_url, headers={"User-Agent": "StoriesOfYggdrasilOSC"})
                with urllib.request.urlopen(checksum_req, timeout=25, context=get_ssl_context()) as response:
                    checksum_text = response.read().decode("utf-8", errors="replace")
                match = re.search(r"\b([a-fA-F0-9]{64})\b", checksum_text)
                if not match:
                    raise RuntimeError("The release checksum file is invalid.")
                expected = match.group(1).lower()
                actual = hashlib.sha256(archive.read_bytes()).hexdigest().lower()
                if actual != expected:
                    raise RuntimeError("The downloaded update failed checksum verification.")

            self._progress(84, "Validating archive paths and contents…", "verify")
            validate_update_archive(archive, expected_version)
            self._progress(88, "Preparing the updater…", "prepare")
            install_dir = (
                Path(sys.executable).resolve().parent
                if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[1]
            )
            app_data = Path(os.getenv("APPDATA", tempfile.gettempdir())) / "StoriesOfYggdrasil" / "OSCContactSystem"
            app_data.mkdir(parents=True, exist_ok=True)
            log_path = app_data / "update_install.log"
            result_path = app_data / "update_result.json"
            install_key = hashlib.sha256(str(install_dir).casefold().encode("utf-8")).hexdigest()[:16]
            recovery_root = app_data / "update_recovery" / install_key
            recovery_root.mkdir(parents=True, exist_ok=True)
            ps1 = temp_dir / "install_update.ps1"

            def ps_quote(value: Path | str) -> str:
                return str(value).replace("'", "''")

            script = r'''$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$pidToWait = __PID__
$archive = '__ARCHIVE__'
$install = '__INSTALL__'
$expectedVersion = '__VERSION__'
$logPath = '__LOG__'
$resultPath = '__RESULT__'
$attemptRoot = Split-Path -Parent $archive
$recoveryRoot = '__RECOVERY__'
$attemptId = [guid]::NewGuid().ToString("N")
$backupRoot = Join-Path $recoveryRoot $attemptId
$journal = Join-Path $backupRoot "pending.json"
$worker = $null
$launched = $null
$committed = $false
$anotherInstance = $false
$phaseName = "prepare"

$form = New-Object System.Windows.Forms.Form
$form.Text = "Stories Of Yggdrasil OSC Update"
$form.Size = New-Object System.Drawing.Size(520,155)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.TopMost = $true
$label = New-Object System.Windows.Forms.Label
$label.Location = New-Object System.Drawing.Point(20,18)
$label.Size = New-Object System.Drawing.Size(470,28)
$label.Text = "Waiting for Stories Of Yggdrasil OSC to close…"
$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Location = New-Object System.Drawing.Point(20,58)
$bar.Size = New-Object System.Drawing.Size(470,26)
$bar.Minimum = 0
$bar.Maximum = 100
$bar.Value = 5
$form.Controls.Add($label)
$form.Controls.Add($bar)
$form.Show()
[System.Windows.Forms.Application]::DoEvents()
$installerLock = [System.Threading.Mutex]::new($false, "Local\StoriesOSC_Updater")
$lockAcquired = $false

function Set-UpdateProgress([int]$value, [string]$text) {
    $bar.Value = [Math]::Max(0, [Math]::Min(100, $value))
    $label.Text = $text
    $form.Refresh()
    [System.Windows.Forms.Application]::DoEvents()
}

function Write-UpdateLog([string]$text) {
    $line = "$(Get-Date -Format o) $text"
    try { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 } catch {}
    try { Add-Content -LiteralPath (Join-Path $recoveryRoot "installer.log") -Value $line -Encoding UTF8 } catch {}
}

function Restore-Update([string]$manifest, [string]$backup) {
    function Get-UpdateHash([string]$path) {
        $stream = [System.IO.File]::OpenRead($path)
        try {
            $sha256 = [System.Security.Cryptography.SHA256]::Create()
            try { return [System.BitConverter]::ToString($sha256.ComputeHash($stream)).Replace("-", "") }
            finally { $sha256.Dispose() }
        } finally { $stream.Dispose() }
    }
    # Windows PowerShell 5.1 emits a JSON array as a single pipeline object.
    # Assign directly: @(... | ConvertFrom-Json) can create a nested array.
    $plan = Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json
    if ($null -eq $plan) { throw "Empty rollback journal: $manifest" }
    # Validate the entire journal before touching installed files.
    foreach ($item in $plan) {
        if ($null -eq $item -or $item.path -isnot [string] -or
            [string]::IsNullOrWhiteSpace($item.path) -or $item.existed -isnot [bool]) {
            throw "Invalid rollback journal entry: $manifest"
        }
        if ([System.IO.Path]::IsPathRooted($item.path) -or $item.path.Contains(':') -or
            ($item.path -split '[\\/]') -contains '..') {
            throw "Unsafe rollback journal path: $($item.path)"
        }
        if ($item.existed -and $item.oldHash -notmatch '^[A-Fa-f0-9]{64}$') {
            throw "Invalid rollback checksum: $($item.path)"
        }
    }
    foreach ($item in $plan) {
        $target = Join-Path $install $item.path
        if ($item.existed) {
            $saved = Join-Path (Join-Path $backup "files") $item.path
            if (!(Test-Path -LiteralPath $saved -PathType Leaf)) { throw "Missing rollback file: $saved" }
            for ($retry = 0; $retry -lt 5; $retry++) {
                try { [System.IO.File]::Copy($saved, $target, $true); break }
                catch { if ($retry -eq 4) { throw }; Start-Sleep -Milliseconds (200 * ($retry + 1)) }
            }
            if ((Get-UpdateHash $target) -ne $item.oldHash) {
                throw "Rollback verification failed: $target"
            }
        } elseif (Test-Path -LiteralPath $target -PathType Leaf) {
            Remove-Item -LiteralPath $target -Force -ErrorAction Stop
        }
    }
    Remove-Item -LiteralPath $manifest -Force -ErrorAction Stop
}
try {
    try {
        $lockAcquired = $installerLock.WaitOne(0)
    } catch [System.Threading.AbandonedMutexException] {
        $lockAcquired = $true
    }
    if (-not $lockAcquired) {
        $form.Close()
        exit 3
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $logPath -Parent) | Out-Null
    Write-UpdateLog "Installer started. Target=$install Expected=$expectedVersion Attempt=$attemptId"
    if ($install -match "(?i)\\OneDrive[^\\]*\\") { Write-UpdateLog "Warning: installation is in a OneDrive-synced path." }
    $waitCount = 0
    while (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue) {
        Start-Sleep -Milliseconds 250
        [System.Windows.Forms.Application]::DoEvents()
        $waitCount++
        if ($waitCount -gt 240) { throw "Timed out waiting for the application to close." }
    }

    # Refuse to overwrite a second running instance from this installation.
    $targetExe = Join-Path $install "Stories Of Yggdrasil OSC.exe"
    foreach ($process in @(Get-Process -Name "Stories Of Yggdrasil OSC" -ErrorAction SilentlyContinue)) {
        try { $processPath = $process.Path } catch { $processPath = $null }
        if ($processPath -and [string]::Equals($processPath, $targetExe, [StringComparison]::OrdinalIgnoreCase)) {
            $anotherInstance = $true
            throw "Another instance of this installation is running. Close it before updating."
        }
    }
    # Recover an interrupted transaction before starting another one.
    foreach ($previous in @(Get-ChildItem -LiteralPath $recoveryRoot -Directory)) {
        $pending = Join-Path $previous.FullName "pending.json"
        if (Test-Path -LiteralPath $pending) {
            Write-UpdateLog "Recovering interrupted transaction: $pending"
            Restore-Update $pending $previous.FullName
        }
    }
    $phasePath = Join-Path $attemptRoot "update_phase.json"
    $workerResult = Join-Path (Split-Path $logPath -Parent) ("update_worker_result_" + $attemptId + ".json")
    $workerScript = Join-Path $attemptRoot "worker.ps1"
    # This must run before the worker, or an old 92% phase can be shown.
    Remove-Item -LiteralPath $phasePath, $workerResult, $resultPath -Force -ErrorAction SilentlyContinue
    $workerCode = @'
$ErrorActionPreference = "Stop"
$archive = '__ARCHIVE__'
$install = '__INSTALL__'
$expected = '__VERSION__'
$stageDir = Join-Path (Split-Path -Parent $archive) ("StoriesOSC_Staging_" + [guid]::NewGuid().ToString("N"))
$backupRoot = '__BACKUP__'
$journal = Join-Path $backupRoot "pending.json"
$operation = "prepare"
$currentEntry = ""
function Get-UpdateHash([string]$path) {
    $stream = [System.IO.File]::OpenRead($path)
    try {
        $sha256 = [System.Security.Cryptography.SHA256]::Create()
        try { return [System.BitConverter]::ToString($sha256.ComputeHash($stream)).Replace("-", "") }
        finally { $sha256.Dispose() }
    } finally { $stream.Dispose() }
}
function Retry-IO([scriptblock]$action) {
    for ($i = 0; $i -lt 5; $i++) {
        try { & $action; return }
        catch {
            $cause = $_.Exception
            while ($cause.InnerException) { $cause = $cause.InnerException }
            if ($i -eq 4 -or ($cause -isnot [System.IO.IOException] -and $cause -isnot [System.UnauthorizedAccessException])) { throw }
            Start-Sleep -Milliseconds (150 * ($i + 1))
        }
    }
}
function Assert-SafeDestination([string]$path) {
    $cursor = $path
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $item = Get-Item -LiteralPath $cursor -Force
            if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
                throw "Refusing to write through reparse point: $cursor"
            }
        }
        $cursor = [System.IO.Path]::GetDirectoryName($cursor)
    }
}
$phasePath = '__PHASEFILE__'
$outcomePath = '__OUTCOMEFILE__'
function Progress([string]$stage, [int]$percent, [int]$fileIndex = 0, [int]$fileTotal = 0, [long]$bytes = 0) {
    # A single worker owns this checkpoint file. Windows PowerShell Move-Item
    # -Force can fail with "file already exists" when the parent UI briefly
    # has the destination open for reading. Write in place instead: the UI
    # already tolerates a partially-written JSON checkpoint and retries.
    $statusJson = @{ phase = $stage; percent = $percent; file_index = $fileIndex;
       file_total = $fileTotal; bytes_extracted = $bytes;
       utc = (Get-Date).ToUniversalTime().ToString("o") } | ConvertTo-Json -Compress
    for ($attempt = 0; $attempt -lt 8; $attempt++) {
        try {
            [System.IO.File]::WriteAllText($phasePath, $statusJson, [System.Text.Encoding]::UTF8)
            return
        } catch {
            if ($attempt -eq 7) { return }
            Start-Sleep -Milliseconds 40
        }
    }
}
try {
    Progress "extract" 20
    # Expand-Archive can block without emitting progress on Windows PowerShell.
    # Instead stream each ZIP entry via .NET, with periodic checkpoint updates.
    Add-Type -AssemblyName System.IO.Compression -ErrorAction Stop
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
    [System.IO.Directory]::CreateDirectory($stageDir) | Out-Null
    $root = [System.IO.Path]::GetFullPath($stageDir).TrimEnd([char]'\') + '\'
    $zip = [System.IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entries = $zip.Entries
        if ($entries.Count -gt 12000) { throw "Release contains too many files." }
        [long]$totalSize = 0
        foreach ($entry in $entries) {
            $totalSize += [long]$entry.Length
            if ($totalSize -gt 2147483648) { throw "Release exceeds unpacked size limit." }
        }
        [long]$written = 0
        [int]$count = 0
        $lastCheckpoint = [DateTime]::UtcNow
        $buffer = New-Object byte[] (1024 * 1024)
        foreach ($entry in $entries) {
            $operation = "extract"
            $currentEntry = $entry.FullName
            $name = $entry.FullName.Replace([char]'/', [char]'\')
            if ([string]::IsNullOrWhiteSpace($name) -or $name.Contains(':') -or $name.StartsWith('\')) {
                throw "Release contains an invalid archive path."
            }
            # ZIP links must not escape the controlled staging tree.
            $unixType = ($entry.ExternalAttributes -shr 16) -band 61440
            if ($unixType -eq 40960) { throw "Release contains an unsupported symbolic link." }
            $target = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($root, $name))
            if (-not $target.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Release contains an out-of-root archive path."
            }
            $isDirectory = $name.EndsWith('\')
            if ($isDirectory) {
                Retry-IO { [System.IO.Directory]::CreateDirectory($target) | Out-Null }
            } else {
                Retry-IO { [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($target)) | Out-Null }
                $inputStream = $entry.Open()
                $outputStream = $null
                try {
                    for ($retry = 0; $retry -lt 5; $retry++) {
                        try {
                            $outputStream = [System.IO.File]::Open($target,
                                [System.IO.FileMode]::Create,
                                [System.IO.FileAccess]::Write,
                                [System.IO.FileShare]::None)
                            break
                        } catch {
                            $cause = $_.Exception
                            while ($cause.InnerException) { $cause = $cause.InnerException }
                            if ($retry -eq 4 -or ($cause -isnot [System.IO.IOException] -and $cause -isnot [System.UnauthorizedAccessException])) { throw }
                            Start-Sleep -Milliseconds (150 * ($retry + 1))
                        }
                    }
                } catch { $inputStream.Dispose(); throw }
                try {
                    while (($bytesRead = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                        $outputStream.Write($buffer, 0, $bytesRead)
                        $written += $bytesRead
                        if (([DateTime]::UtcNow - $lastCheckpoint).TotalSeconds -ge 1) {
                            $pct = 20 + [int][Math]::Floor(26 * $written / [Math]::Max(1.0, [double]$totalSize))
                            Progress "extract" ([Math]::Min(46, $pct)) ($count + 1) $entries.Count $written
                            $lastCheckpoint = [DateTime]::UtcNow
                        }
                    }
                } finally {
                    $outputStream.Dispose()
                    $inputStream.Dispose()
                }
            }
            $count += 1
            if (($count % 10 -eq 0) -or $count -eq $entries.Count) {
                $pct = 20 + [int][Math]::Floor(26 * $written / [Math]::Max(1.0, [double]$totalSize))
                Progress "extract" ([Math]::Min(46, $pct)) $count $entries.Count $written
                $lastCheckpoint = [DateTime]::UtcNow
            }
        }
    } finally {
        $zip.Dispose()
    }
    Progress "extract" 47 $count $entries.Count $written
    $children = @(Get-ChildItem -LiteralPath $stageDir)
    if ($children.Count -eq 1 -and $children[0].PSIsContainer) {
        $source = $children[0].FullName
    } else {
        $source = $stageDir
    }
    if (!(Test-Path -LiteralPath (Join-Path $source "Stories Of Yggdrasil OSC.exe"))) {
        throw "Release does not contain the application executable."
    }
    $operation = "preflight"
    $currentEntry = "version.json"
    $stagedVersion = (Get-Content -LiteralPath (Join-Path $source "version.json") -Raw | ConvertFrom-Json).version
    if ($stagedVersion -ne $expected) { throw "Staged version differs from expected release." }
    Progress "backup" 48
    $operation = "backup"
    $plan = @()
    $sourceRoot = $source.TrimEnd([char]'\') + '\'
    $allFiles = @(Get-ChildItem -LiteralPath $source -Recurse -File -Force)
    [System.IO.Directory]::CreateDirectory((Join-Path $backupRoot "files")) | Out-Null
    foreach ($file in $allFiles) {
        $relative = $file.FullName.Substring($sourceRoot.Length)
        $currentEntry = $relative
        $target = Join-Path $install $relative
        Assert-SafeDestination $target
        $exists = Test-Path -LiteralPath $target
        $oldHash = ""
        if ($exists) {
            if (!(Test-Path -LiteralPath $target -PathType Leaf)) { throw "Destination file/directory conflict: $target" }
            $saved = Join-Path (Join-Path $backupRoot "files") $relative
            [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($saved)) | Out-Null
            Retry-IO { [System.IO.File]::Copy($target, $saved, $true) }
            $oldHash = (Get-UpdateHash $target)
            if ((Get-UpdateHash $saved) -ne $oldHash) { throw "Backup verification failed: $target" }
        }
        $plan += @{ path = $relative; existed = [bool]$exists; oldHash = $oldHash; newHash = (Get-UpdateHash $file.FullName) }
        if (($plan.Count % 10) -eq 0) { Progress "backup" 49 $plan.Count $allFiles.Count }
    }
    # Publish the rollback journal before any installed file is changed.
    ConvertTo-Json -InputObject @($plan) -Depth 4 | Set-Content -LiteralPath ($journal + ".tmp") -Encoding UTF8
    [System.IO.File]::Move(($journal + ".tmp"), $journal)
    $operation = "copy"
    Progress "copy" 50
    $index = 0
    foreach ($item in $plan) {
        $currentEntry = $item.path
        $target = Join-Path $install $item.path
        $from = Join-Path $source $item.path
        Assert-SafeDestination $target
        Retry-IO { [System.IO.Directory]::CreateDirectory([System.IO.Path]::GetDirectoryName($target)) | Out-Null }
        Retry-IO { [System.IO.File]::Copy($from, $target, $true) }
        $index++
        if (($index % 10) -eq 0) { Progress "copy" (50 + [int](30 * $index / $plan.Count)) $index $plan.Count }
    }
    $operation = "verify"
    Progress "verify" 82
    $index = 0
    foreach ($item in $plan) {
        $currentEntry = $item.path
        if ((Get-UpdateHash (Join-Path $install $item.path)) -ne $item.newHash) {
            throw "Installed file checksum mismatch: $($item.path)"
        }
        $index++
        if (($index % 10) -eq 0) { Progress "verify" (82 + [int](9 * $index / $plan.Count)) $index $plan.Count }
    }
    $exe = Join-Path $install "Stories Of Yggdrasil OSC.exe"
    $metadata = Join-Path $install "version.json"
    if (!(Test-Path -LiteralPath $exe) -or !(Test-Path -LiteralPath $metadata)) {
        throw "Updated executable or metadata missing after copy."
    }
    $actual = (Get-Content -LiteralPath $metadata -Raw | ConvertFrom-Json).version
    if ($actual -ne $expected) { throw "Installed version differs from the expected release." }
    Progress "restart" 92
    @{ ok = $true; version = $actual } |
      ConvertTo-Json | Set-Content -LiteralPath $outcomePath -Encoding UTF8
    exit 0
} catch {
    @{ ok = $false; error = "$operation [$currentEntry]: $($_.Exception.Message)"; operation = $operation; entry = $currentEntry } |
      ConvertTo-Json | Set-Content -LiteralPath $outcomePath -Encoding UTF8
    exit 1
}
'@
    $workerCode = $workerCode.Replace("__PHASEFILE__", $phasePath.Replace("'", "''"))
    $workerCode = $workerCode.Replace("__OUTCOMEFILE__", $workerResult.Replace("'", "''"))
    $workerCode = $workerCode.Replace("__BACKUP__", $backupRoot.Replace("'", "''"))
    $workerCode | Set-Content -LiteralPath $workerScript -Encoding UTF8
    # An independent process avoids the Start-Job / Receive-Job completion
    # deadlock observed with the old PowerShell installer.
    $workerArgs = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $workerScript + '"'
    $worker = Start-Process -FilePath "powershell.exe" -ArgumentList $workerArgs -WindowStyle Hidden -PassThru
    Write-UpdateLog "Worker started. Pid=$($worker.Id)"
    $phaseName = "extract"
    $lastPhase = ""
    $lastCheckpointUtc = ""
    $phaseSince = Get-Date
    $totalSince = Get-Date
    $fileIndex = 0
    $fileTotal = 0
    $phaseLabels = @{ extract = "Extracting update"; backup = "Backing up installed files"; copy = "Copying updated files"; verify = "Verifying installation"; restart = "Preparing restart" }
    while ($true) {
        $worker.Refresh()
        if (Test-Path -LiteralPath $phasePath) {
            try {
                $status = Get-Content -LiteralPath $phasePath -Raw | ConvertFrom-Json
                if ($status.phase -in @("extract","backup","copy","verify","restart")) {
                    if ($status.phase -ne $lastPhase) {
                        $lastPhase = $status.phase
                        $phaseName = $lastPhase
                        Write-UpdateLog "Installer phase: $phaseName"
                    }
                    # Each atomic checkpoint proves forward progress, even if
                    # the extraction phase itself has not changed.
                    if ([string]$status.utc -ne $lastCheckpointUtc) {
                        $lastCheckpointUtc = [string]$status.utc
                        $phaseSince = Get-Date
                    }
                    $fileIndex = [int]$status.file_index
                    $fileTotal = [int]$status.file_total
                    $labelText = "$($phaseLabels[$phaseName])…"
                    if ($phaseName -eq "extract" -and $fileTotal -gt 0) {
                        $labelText = "Extracting update… file $fileIndex of $fileTotal"
                    }
                    Set-UpdateProgress ([int]$status.percent) $labelText
                }
            } catch { }
        }
        if ($worker.HasExited) { break }
        if (((Get-Date) - $phaseSince).TotalSeconds -ge 180 -or
            ((Get-Date) - $totalSince).TotalSeconds -ge 900) {
            try { $worker.Kill(); $worker.WaitForExit() } catch {}
            Write-UpdateLog "Worker timeout. Phase=$phaseName File=$fileIndex/$fileTotal"
            throw "Update worker stalled in phase $phaseName (file $fileIndex of $fileTotal)."
        }
        [System.Windows.Forms.Application]::DoEvents()
        Start-Sleep -Milliseconds 150
    }
    if (!(Test-Path -LiteralPath $workerResult)) {
        throw "Installer worker exited without status; exit code $($worker.ExitCode)."
    }
    $outcome = Get-Content -LiteralPath $workerResult -Raw | ConvertFrom-Json
    if ($worker.ExitCode -ne 0 -or !$outcome.ok) {
        throw "Installer worker failed during $phaseName. $($outcome.error)"
    }
    $installedExe = Join-Path $install "Stories Of Yggdrasil OSC.exe"
    $metadata = Join-Path $install "version.json"
    if (!(Test-Path -LiteralPath $installedExe) -or !(Test-Path -LiteralPath $metadata)) {
        throw "Installed application or version metadata is missing."
    }
    $installedVersion = (Get-Content -LiteralPath $metadata -Raw | ConvertFrom-Json).version
    if ($installedVersion -ne $expectedVersion -or $installedVersion -ne $outcome.version) {
        throw "Parent verification failed: installed version mismatch."
    }
    Write-UpdateLog "Verified new install. InstalledVersion=$installedVersion"

    Set-UpdateProgress 96 "Launching updated application…"
    $launched = Start-Process -FilePath $installedExe -WorkingDirectory $install -PassThru
    Start-Sleep -Milliseconds 900
    $launched.Refresh()
    if ($launched.HasExited) { throw "Updated application exited immediately after restart." }
    Move-Item -LiteralPath $journal -Destination (Join-Path $backupRoot "last_good.json") -ErrorAction Stop
    $committed = $true
    @{ ok = $true; version = $installedVersion; installed_at = (Get-Date).ToString("o") } |
        ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
    Write-UpdateLog "Install succeeded. InstalledVersion=$installedVersion RestartPid=$($launched.Id)"
    Set-UpdateProgress 100 "Update complete."
    $form.Close()
}
catch {
    $message = $_.Exception.Message
    if ($committed) {
        Write-UpdateLog "Installation committed; post-install reporting failed: $message"
        return
    }
    $rollbackOk = $true
    try {
        if ($worker -and !$worker.HasExited) { $worker.Kill(); $worker.WaitForExit() }
        if ($launched -and !$launched.HasExited) { $launched.Kill(); $launched.WaitForExit() }
        if (Test-Path -LiteralPath $journal) {
            Set-UpdateProgress $bar.Value "Restoring previous installation…"
            Restore-Update $journal $backupRoot
            Write-UpdateLog "Rollback succeeded. Backup=$backupRoot"
        }
        # Do not launch if recovery of any earlier interrupted transaction failed.
        if (@(Get-ChildItem -LiteralPath $recoveryRoot -Directory | Where-Object {
            Test-Path -LiteralPath (Join-Path $_.FullName "pending.json")
        }).Count -gt 0) { throw "An interrupted transaction still requires recovery." }
    } catch {
        $rollbackOk = $false
        $message += " Rollback incomplete: $($_.Exception.Message). Recovery: $recoveryRoot"
    }
    Write-UpdateLog "Install failed: $message"
    $safePhase = if ($phaseName -in @("extract","backup","copy","verify","restart")) { $phaseName } else { "unknown" }
    @{ ok = $false; error = $message; phase = $safePhase; version = $expectedVersion; failed_at = (Get-Date).ToString("o") } |
        ConvertTo-Json | Set-Content -Path $resultPath -Encoding UTF8
    Set-UpdateProgress $bar.Value "Update failed."
    [System.Windows.Forms.MessageBox]::Show(
        "The update could not be installed.`n`n$message`n`nLog: $logPath",
        "Stories OSC Update Failed",
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error
    ) | Out-Null
    $oldExe = Join-Path $install "Stories Of Yggdrasil OSC.exe"
    if ($rollbackOk -and !$anotherInstance -and (Test-Path -LiteralPath $oldExe)) { Start-Process -FilePath $oldExe -WorkingDirectory $install }
    $form.Close()
}
finally {
    # Close the visible dialog first. Only clean this attempt, never AppData settings.
    if (!$form.IsDisposed) { $form.Close() }
    if ($lockAcquired) {
        try {
            if (!$worker -or $worker.HasExited) {
                Remove-Item -LiteralPath $attemptRoot -Recurse -Force -ErrorAction Stop
            }
        } catch { Write-UpdateLog "Attempt cleanup deferred: $($_.Exception.Message)" }
        if ($committed) {
            foreach ($previous in @(Get-ChildItem -LiteralPath $recoveryRoot -Directory)) {
                if ($previous.FullName -ne $backupRoot -and !(Test-Path -LiteralPath (Join-Path $previous.FullName "pending.json"))) {
                    try { Remove-Item -LiteralPath $previous.FullName -Recurse -Force -ErrorAction Stop } catch {}
                }
            }
        }
        # Legacy staging names are narrowly matched and must be older than seven days.
        $legacyWorkerActive = $true
        try {
            $legacyWorkerActive = @(Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction Stop |
                Where-Object { $_.CommandLine -match 'StoriesOSC_worker_' }).Count -gt 0
        } catch {}
        foreach ($old in @(Get-ChildItem -LiteralPath $env:TEMP -Directory -Filter "StoriesOSC_Staging_*" -ErrorAction SilentlyContinue)) {
            if ($legacyWorkerActive) { break }
            if ($old.Name -match '^StoriesOSC_Staging_(?:[0-9]+|[a-fA-F0-9]{32})$' -and
                $old.LastWriteTimeUtc -lt [DateTime]::UtcNow.AddDays(-7) -and
                !($old.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
                try { Remove-Item -LiteralPath $old.FullName -Recurse -Force -ErrorAction Stop } catch {}
            }
        }
    }
    if ($lockAcquired) { try { $installerLock.ReleaseMutex() } catch {} }
    if ($installerLock) { $installerLock.Dispose() }
    if (!$form.IsDisposed) { $form.Close() }
}
'''
            script = (
                script.replace("__PID__", str(os.getpid()))
                .replace("__ARCHIVE__", ps_quote(archive))
                .replace("__INSTALL__", ps_quote(install_dir))
                .replace("__VERSION__", expected_version.replace("'", "''"))
                .replace("__LOG__", ps_quote(log_path))
                .replace("__RESULT__", ps_quote(result_path))
                .replace("__RECOVERY__", ps_quote(recovery_root))
            )
            ps1.write_text(script, encoding="utf-8-sig")
            handed_off = True
            self._progress(100, "Update downloaded and ready to install.", "ready")
            self._emit(
                "update_ready",
                True,
                "Update downloaded. The installer will show its own progress while files are replaced.",
                {
                    "script": str(ps1),
                    "version": expected_version,
                    "log_path": str(log_path),
                },
            )
        except Exception as exc:
            self._emit("update_error", False, str(exc), {})
        finally:
            if temp_dir is not None and not handed_off:
                shutil.rmtree(temp_dir, ignore_errors=True)
            self._set_busy(False)

    @staticmethod
    def launch_installer(script_path: str) -> None:
        if os.name != "nt":
            raise RuntimeError("Automatic installation is currently supported on Windows only.")
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                script_path,
            ],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
