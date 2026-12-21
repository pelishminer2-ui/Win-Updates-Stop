import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import subprocess
import sys
import os
import ctypes
import winreg
import threading
import json
import tempfile
import time

# ---------------------------------------------------------------------------
# Elevation helpers
# ---------------------------------------------------------------------------
DOWNLOAD_DIR = r"F:\Testing Updates"

def resource_path(filename):
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, filename)

def apply_window_icon(root):
    """Use the app icon in the title bar and on the taskbar."""
    path = resource_path("UpdateController.ico")
    if not os.path.isfile(path):
        return
    try:
        root.iconbitmap(default=path)
    except Exception:
        try:
            root.iconbitmap(path)
        except Exception:
            pass
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        user32 = ctypes.windll.user32
        image_icon = 1
        load_from_file = 0x0010
        big = user32.LoadImageW(None, path, image_icon, 32, 32, load_from_file)
        small = user32.LoadImageW(None, path, image_icon, 16, 16, load_from_file)
        if big:
            user32.SendMessageW(hwnd, 0x0080, 1, big)
        if small:
            user32.SendMessageW(hwnd, 0x0080, 0, small)
    except Exception:
        pass

def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def run_elevated():
    """Ask to relaunch with administrator rights. Stay open if the user declines."""
    if is_admin():
        return True
    if getattr(sys, "frozen", False):
        executable = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
    else:
        executable = sys.executable
        params = subprocess.list2cmdline(sys.argv)
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", executable, params or None, None, 1
    )
    if result <= 32:
        return False
    sys.exit(0)

# ---------------------------------------------------------------------------
# Update control logic
# ---------------------------------------------------------------------------
SERVICES = ["wuauserv", "UsoSvc", "WaaSMedicSvc"]

SEARCH_SCRIPT = r"""
param([string]$OutFile)
$ErrorActionPreference = 'Stop'
try {
    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    $result = $searcher.Search("IsInstalled=0 and IsHidden=0")
    $items = @()
    foreach ($update in $result.Updates) {
        $kbs = @()
        foreach ($kb in $update.KBArticleIDs) { $kbs += [string]$kb }
        $categories = @()
        foreach ($category in $update.Categories) { $categories += [string]$category.Name }
        $items += [pscustomobject]@{
            UpdateID = [string]$update.Identity.UpdateID
            Revision = [int]$update.Identity.RevisionNumber
            Title = [string]$update.Title
            KB = ($kbs -join ', ')
            Size = [int64]$update.MaxDownloadSize
            Downloaded = [bool]$update.IsDownloaded
            Severity = [string]$update.MsrcSeverity
            Categories = ($categories -join ', ')
            Description = [string]$update.Description
        }
    }
    $payload = @{ ok = $true; updates = @($items) }
    $payload | ConvertTo-Json -Depth 6 | Set-Content -Path $OutFile -Encoding UTF8
} catch {
    $payload = @{ ok = $false; error = [string]$_.Exception.Message; updates = @() }
    $payload | ConvertTo-Json -Depth 4 | Set-Content -Path $OutFile -Encoding UTF8
    exit 1
}
"""

DOWNLOAD_SCRIPT = r"""
param(
    [string]$SelectedFile,
    [string]$DestRoot,
    [string]$OutFile,
    [string]$ProgressFile
)
$ErrorActionPreference = 'Stop'

function Write-ProgressLine([string]$Text) {
    Add-Content -Path $ProgressFile -Value $Text -Encoding UTF8
}

function Get-SafeName([string]$Text) {
    $clean = [regex]::Replace($Text, '[<>:"/\\|?*]', ' ')
    $clean = [regex]::Replace($clean, '\s+', ' ').Trim()
    if ($clean.Length -gt 80) { $clean = $clean.Substring(0, 80).Trim() }
    if ([string]::IsNullOrWhiteSpace($clean)) { $clean = 'Update' }
    return $clean
}

function Get-DownloadUrls($Update) {
    $urls = New-Object System.Collections.Generic.List[string]
    if ($Update.DownloadContents) {
        foreach ($content in $Update.DownloadContents) {
            if ($content.DownloadUrl) { [void]$urls.Add([string]$content.DownloadUrl) }
        }
    }
    if ($Update.BundledUpdates) {
        foreach ($bundled in $Update.BundledUpdates) {
            foreach ($url in (Get-DownloadUrls $bundled)) { [void]$urls.Add($url) }
        }
    }
    return $urls
}

function Save-Url([string]$Url, [string]$Folder) {
    $name = [IO.Path]::GetFileName(([Uri]$Url).AbsolutePath)
    if ([string]::IsNullOrWhiteSpace($name)) { $name = 'update.bin' }
    $name = Get-SafeName $name
    $dest = Join-Path $Folder $name
    if ((Test-Path $dest) -and ((Get-Item $dest).Length -gt 0)) {
        return @{ path = $dest; skipped = $true }
    }
    try {
        Start-BitsTransfer -Source $Url -Destination $dest -ErrorAction Stop
    } catch {
        Invoke-WebRequest -Uri $Url -OutFile $dest -UseBasicParsing -UserAgent 'Windows-Update-Agent'
    }
    return @{ path = $dest; skipped = $false }
}

try {
    if (-not (Test-Path $DestRoot)) {
        New-Item -ItemType Directory -Path $DestRoot -Force | Out-Null
    }
    $selected = Get-Content -Path $SelectedFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $wanted = @{}
    foreach ($item in @($selected)) { $wanted[[string]$item.UpdateID] = $item }

    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    Write-ProgressLine 'Looking up the selected updates...'
    $found = $searcher.Search("IsInstalled=0")
    $collection = New-Object -ComObject Microsoft.Update.UpdateColl
    $matched = @()
    foreach ($update in $found.Updates) {
        if ($wanted.ContainsKey([string]$update.Identity.UpdateID)) {
            if (-not $update.EulaAccepted) { $update.AcceptEula() }
            [void]$collection.Add($update)
            $matched += $update
        }
    }
    if ($collection.Count -eq 0) { throw 'None of the selected updates are still available.' }

    $saved = @()
    $index = 0
    foreach ($update in $matched) {
        $index++
        $kb = @()
        foreach ($id in $update.KBArticleIDs) { $kb += [string]$id }
        $label = if ($kb.Count -gt 0) { 'KB' + ($kb -join '-') } else { [string]$update.Identity.UpdateID }
        $folder = Join-Path $DestRoot (Get-SafeName ($label + ' - ' + $update.Title))
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
        Write-ProgressLine ("Saving " + $index + " of " + $matched.Count + ": " + $update.Title)
        $files = @()
        $urls = @(Get-DownloadUrls $update | Select-Object -Unique)
        foreach ($url in $urls) {
            $result = Save-Url $url $folder
            $files += [string]$result.path
        }
        $manifest = [pscustomobject]@{
            Title = [string]$update.Title
            UpdateID = [string]$update.Identity.UpdateID
            Revision = [int]$update.Identity.RevisionNumber
            KB = @($kb)
            SavedAt = (Get-Date).ToString('s')
            Files = @($files)
            Urls = @($urls)
        }
        $manifest | ConvertTo-Json -Depth 5 | Set-Content -Path (Join-Path $folder 'manifest.json') -Encoding UTF8
        $saved += [pscustomobject]@{
            Title = [string]$update.Title
            Folder = $folder
            Files = @($files)
            UrlCount = $urls.Count
        }
    }

    Write-ProgressLine 'Downloading the selected updates into the Windows Update cache...'
    $downloader = $session.CreateUpdateDownloader()
    $downloader.Updates = $collection
    $downloadResult = $downloader.Download()

    $payload = @{
        ok = ($downloadResult.ResultCode -eq 2 -or $downloadResult.ResultCode -eq 3)
        resultCode = [int]$downloadResult.ResultCode
        saved = @($saved)
        dest = $DestRoot
    }
    $payload | ConvertTo-Json -Depth 6 | Set-Content -Path $OutFile -Encoding UTF8
    if (-not $payload.ok) { exit 1 }
} catch {
    $payload = @{ ok = $false; error = [string]$_.Exception.Message; saved = @() }
    $payload | ConvertTo-Json -Depth 4 | Set-Content -Path $OutFile -Encoding UTF8
    exit 1
}
"""

INSTALL_SCRIPT = r"""
param(
    [string]$SelectedFile,
    [string]$OutFile,
    [string]$ProgressFile
)
$ErrorActionPreference = 'Stop'

function Write-ProgressLine([string]$Text) {
    Add-Content -Path $ProgressFile -Value $Text -Encoding UTF8
}

try {
    $selected = Get-Content -Path $SelectedFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $wanted = @{}
    foreach ($item in @($selected)) { $wanted[[string]$item.UpdateID] = $item }

    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    Write-ProgressLine 'Looking up the selected updates...'
    $found = $searcher.Search("IsInstalled=0")
    $collection = New-Object -ComObject Microsoft.Update.UpdateColl
    foreach ($update in $found.Updates) {
        if ($wanted.ContainsKey([string]$update.Identity.UpdateID)) {
            if (-not $update.EulaAccepted) { $update.AcceptEula() }
            [void]$collection.Add($update)
        }
    }
    if ($collection.Count -eq 0) { throw 'None of the selected updates are still available.' }

    $needDownload = $false
    foreach ($update in $collection) {
        if (-not $update.IsDownloaded) { $needDownload = $true }
    }
    if ($needDownload) {
        Write-ProgressLine 'Downloading updates that are not on this PC yet...'
        $downloader = $session.CreateUpdateDownloader()
        $downloader.Updates = $collection
        $downloadResult = $downloader.Download()
        if ($downloadResult.ResultCode -ne 2 -and $downloadResult.ResultCode -ne 3) {
            throw ('Download before install failed. Result code ' + $downloadResult.ResultCode)
        }
    }

    Write-ProgressLine 'Installing the selected updates...'
    $installer = $session.CreateUpdateInstaller()
    $installer.Updates = $collection
    $installResult = $installer.Install()
    $items = @()
    for ($i = 0; $i -lt $collection.Count; $i++) {
        $one = $installResult.GetUpdateResult($i)
        $items += [pscustomobject]@{
            Title = [string]$collection.Item($i).Title
            ResultCode = [int]$one.ResultCode
            HResult = [int]$one.HResult
        }
    }
    $payload = @{
        ok = ($installResult.ResultCode -eq 2 -or $installResult.ResultCode -eq 3)
        resultCode = [int]$installResult.ResultCode
        rebootRequired = [bool]$installResult.RebootRequired
        updates = @($items)
    }
    $payload | ConvertTo-Json -Depth 6 | Set-Content -Path $OutFile -Encoding UTF8
    if (-not $payload.ok) { exit 1 }
} catch {
    $payload = @{ ok = $false; error = [string]$_.Exception.Message; updates = @() }
    $payload | ConvertTo-Json -Depth 4 | Set-Content -Path $OutFile -Encoding UTF8
    exit 1
}
"""

def run_ps(cmd, timeout=30):
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return result.returncode == 0, result.stdout + result.stderr
    except Exception as e:
        return False, str(e)

def run_ps_file(script, args, timeout, progress_file=None, on_progress=None):
    script_path = None
    try:
        handle, script_path = tempfile.mkstemp(suffix=".ps1", prefix="wuc_")
        os.close(handle)
        with open(script_path, "w", encoding="utf-8-sig") as fh:
            fh.write(script)
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script_path]
        command.extend(args)
        proc = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        seen = 0
        start = time.time()
        while proc.poll() is None:
            if progress_file and on_progress and os.path.isfile(progress_file):
                with open(progress_file, "r", encoding="utf-8-sig", errors="replace") as fh:
                    lines = [line.strip() for line in fh.readlines() if line.strip()]
                for line in lines[seen:]:
                    on_progress(line)
                seen = len(lines)
            if time.time() - start > timeout:
                proc.kill()
                return False, "The update operation timed out."
            time.sleep(0.4)
        stdout, stderr = proc.communicate()
        if progress_file and on_progress and os.path.isfile(progress_file):
            with open(progress_file, "r", encoding="utf-8-sig", errors="replace") as fh:
                lines = [line.strip() for line in fh.readlines() if line.strip()]
            for line in lines[seen:]:
                on_progress(line)
        output = (stdout or "") + (stderr or "")
        return proc.returncode == 0, output.strip()
    except Exception as e:
        return False, str(e)
    finally:
        if script_path and os.path.isfile(script_path):
            try:
                os.remove(script_path)
            except OSError:
                pass

def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)

def format_size(num):
    try:
        value = float(num)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    units = ["B", "KB", "MB", "GB"]
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    if index == 0:
        return f"{int(value)} {units[index]}"
    return f"{value:.1f} {units[index]}"

def prepare_update_access():
    """Turn the update service on just long enough to search, download, or install."""
    log = []
    for svc in ("wuauserv", "UsoSvc"):
        ok, out = run_ps(
            f"Set-Service -Name {svc} -StartupType Manual -ErrorAction SilentlyContinue; "
            f"Start-Service -Name {svc} -ErrorAction SilentlyContinue"
        )
        log.append(f"{svc}: {'ready' if ok else out.strip() or 'failed'}")
    try:
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
            0,
            winreg.KEY_SET_VALUE
        )
        try:
            winreg.DeleteValue(key, "NoAutoUpdate")
            log.append("Automatic-update block cleared for this session")
        except FileNotFoundError:
            log.append("Automatic-update block was already clear")
        winreg.CloseKey(key)
    except FileNotFoundError:
        log.append("No update policy key was present")
    except Exception as e:
        log.append(f"Policy error: {e}")
    return log

def disable_updates():
    if not is_admin():
        return False, "Administrator rights are required to disable updates."

    log = []
    # Stop & disable services
    for svc in SERVICES:
        ok, out = run_ps(f"Stop-Service -Name {svc} -Force -ErrorAction SilentlyContinue; Set-Service -Name {svc} -StartupType Disabled -ErrorAction SilentlyContinue")
        log.append(f"{svc}: {'OK' if ok else 'failed'}")

    # Registry policy
    try:
        key = winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU")
        winreg.SetValueEx(key, "NoAutoUpdate", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "AUOptions", 0, winreg.REG_DWORD, 1)
        winreg.CloseKey(key)
        log.append("Registry policy set")
    except Exception as e:
        log.append(f"Registry error: {e}")

    return True, "\n".join(log)

def get_status():
    lines = []
    try:
        svc = subprocess.check_output(
            ["sc", "query", "wuauserv"], text=True, creationflags=subprocess.CREATE_NO_WINDOW
        )
        if "RUNNING" in svc:
            lines.append("Service: RUNNING")
        elif "STOPPED" in svc:
            lines.append("Service: STOPPED")
        else:
            lines.append("Service: unknown")
    except:
        lines.append("Service: cannot query")

    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU")
        val, _ = winreg.QueryValueEx(key, "NoAutoUpdate")
        winreg.CloseKey(key)
        lines.append(f"NoAutoUpdate policy: {val} (1 = disabled)")
    except:
        lines.append("NoAutoUpdate policy: not set")

    lines.append(f"Running as admin: {is_admin()}")
    lines.append(f"Download folder: {DOWNLOAD_DIR}")
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
class UpdateControllerApp:
    def __init__(self, root):
        self.root = root
        self.updates = []
        self.checked = set()
        self.busy = False
        root.title("Windows Update Controller")
        root.geometry("860x760")
        root.minsize(760, 680)
        apply_window_icon(root)

        # Style
        style = ttk.Style()
        style.theme_use("vista")

        ttk.Label(root, text="Windows Update Controller", font=("Segoe UI", 16, "bold")).pack(pady=(12, 2))
        ttk.Label(root, text="Updates stay off unless you explicitly request them",
                  font=("Segoe UI", 9)).pack(pady=(0, 8))

        # Status frame
        status_frame = ttk.LabelFrame(root, text=" Current Status ", padding=8)
        status_frame.pack(fill="x", padx=16, pady=4)
        self.status_text = tk.Text(status_frame, height=4, width=90, font=("Consolas", 9),
                                    state="disabled", bg="#f4f4f4")
        self.status_text.pack(fill="x")

        # Buttons
        btn_frame = ttk.Frame(root)
        btn_frame.pack(pady=8)

        self.btn_disable = ttk.Button(btn_frame, text="Disable Updates Now", width=24,
                                       command=self.on_disable)
        self.btn_disable.grid(row=0, column=0, padx=4, pady=3)

        self.btn_check = ttk.Button(btn_frame, text="Check for Updates", width=24,
                                     command=self.on_check)
        self.btn_check.grid(row=0, column=1, padx=4, pady=3)

        self.btn_refresh = ttk.Button(btn_frame, text="Refresh Status", width=24,
                                       command=self.refresh_status)
        self.btn_refresh.grid(row=0, column=2, padx=4, pady=3)

        self.btn_admin = ttk.Button(btn_frame, text="Run as Administrator", width=24,
                                     command=self.on_elevate)
        self.btn_admin.grid(row=1, column=0, padx=4, pady=3)

        self.btn_download = ttk.Button(btn_frame, text="Download Selected", width=24,
                                        command=self.on_download, state="disabled")
        self.btn_download.grid(row=1, column=1, padx=4, pady=3)

        self.btn_install = ttk.Button(btn_frame, text="Install Selected", width=24,
                                       command=self.on_install, state="disabled")
        self.btn_install.grid(row=1, column=2, padx=4, pady=3)

        if is_admin():
            self.btn_admin.config(text="Running as administrator", state="disabled")

        # Update list
        list_frame = ttk.LabelFrame(root, text=" Available updates ", padding=6)
        list_frame.pack(fill="both", expand=True, padx=16, pady=4)

        pick_bar = ttk.Frame(list_frame)
        pick_bar.pack(fill="x", pady=(0, 4))
        ttk.Button(pick_bar, text="Select all", width=12, command=self.select_all).pack(side="left", padx=(0, 4))
        ttk.Button(pick_bar, text="Select none", width=12, command=self.select_none).pack(side="left")
        ttk.Button(pick_bar, text="Open download folder", command=self.open_download_folder).pack(side="right")
        ttk.Label(pick_bar, text="Click a row to pick or clear it").pack(side="right", padx=8)

        columns = ("pick", "title", "kb", "size", "state")
        self.tree = ttk.Treeview(list_frame, columns=columns, show="headings", height=9, selectmode="browse")
        self.tree.heading("pick", text="Pick")
        self.tree.heading("title", text="Update")
        self.tree.heading("kb", text="KB")
        self.tree.heading("size", text="Size")
        self.tree.heading("state", text="Status")
        self.tree.column("pick", width=48, anchor="center", stretch=False)
        self.tree.column("title", width=460, anchor="w")
        self.tree.column("kb", width=90, anchor="w", stretch=False)
        self.tree.column("size", width=80, anchor="e", stretch=False)
        self.tree.column("state", width=100, anchor="w", stretch=False)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.on_tree_click)
        self.tree.bind("<<TreeviewSelect>>", self.on_tree_select)

        self.detail = ttk.Label(root, text="Check for updates, then pick the ones you want.",
                                font=("Segoe UI", 9), wraplength=820)
        self.detail.pack(fill="x", padx=18, pady=(2, 0))

        # Log
        log_frame = ttk.LabelFrame(root, text=" Log ", padding=5)
        log_frame.pack(fill="both", expand=False, padx=16, pady=(4, 12))
        self.log = scrolledtext.ScrolledText(log_frame, height=7, font=("Consolas", 8),
                                              state="disabled")
        self.log.pack(fill="both", expand=True)

        self.refresh_status()
        self.log_msg(f"Selected updates are saved in {DOWNLOAD_DIR}.")
        if not is_admin():
            self.log_msg("Running without administrator rights.\n"
                         "Use \"Run as Administrator\" if you want to change update settings.\n"
                         "You can keep using the app without them.")

    def log_msg(self, msg):
        self.log.config(state="normal")
        self.log.insert("end", msg + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def refresh_status(self):
        self.status_text.config(state="normal")
        self.status_text.delete("1.0", "end")
        self.status_text.insert("end", get_status())
        self.status_text.config(state="disabled")

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.btn_disable, self.btn_check, self.btn_refresh, self.btn_download, self.btn_install):
            button.config(state=state)
        if not busy and not self.updates:
            self.btn_download.config(state="disabled")
            self.btn_install.config(state="disabled")
        if is_admin():
            self.btn_admin.config(state="disabled")
        elif not busy:
            self.btn_admin.config(state="normal")

    def require_admin(self, action):
        if is_admin():
            return True
        if messagebox.askyesno(
            "Elevation Required",
            f"{action} requires administrator rights.\n\n"
            "Restart the application as administrator?"
        ):
            if not run_elevated():
                self.log_msg("Administrator rights were not granted.")
        else:
            self.log_msg(f"{action} was cancelled.")
        return False

    def on_elevate(self):
        if is_admin():
            return
        if not messagebox.askyesno(
            "Administrator rights",
            "Restart with administrator rights?\n\n"
            "This is optional. Without them you can still view status, "
            "but changing Windows Update settings will not work."
        ):
            self.log_msg("Staying without administrator rights.")
            return
        if not run_elevated():
            self.log_msg("Administrator rights were not granted.")

    def on_disable(self):
        if self.busy:
            return
        if not self.require_admin("Disabling updates"):
            return

        self.log_msg("Disabling updates...")
        self.set_busy(True)
        threading.Thread(target=self._do_disable, daemon=True).start()

    def _do_disable(self):
        ok, msg = disable_updates()
        self.root.after(0, lambda: self.log_msg(msg))
        self.root.after(0, self.refresh_status)
        self.root.after(0, lambda: self.set_busy(False))
        if ok:
            self.root.after(0, lambda: messagebox.showinfo("Done", "Windows Updates have been disabled."))

    def on_check(self):
        if self.busy:
            return
        if not self.require_admin("Checking for updates"):
            return
        if not messagebox.askyesno(
            "Check for updates",
            "This temporarily turns the update service on and lists the updates\n"
            "available for this PC. Nothing is downloaded or installed until you pick them.\n\n"
            "Continue?"
        ):
            self.log_msg("Update check was cancelled.")
            return

        self.log_msg("Checking for available updates...")
        self.set_busy(True)
        threading.Thread(target=self._do_check, daemon=True).start()

    def _do_check(self):
        for line in prepare_update_access():
            self.root.after(0, lambda text=line: self.log_msg(text))
        out_file = os.path.join(tempfile.gettempdir(), "wuc_updates.json")
        ok, output = run_ps_file(SEARCH_SCRIPT, ["-OutFile", out_file], timeout=600)
        payload = None
        if os.path.isfile(out_file):
            try:
                payload = read_json(out_file)
            except Exception as e:
                output = str(e)
        self.root.after(0, lambda: self._show_search_result(ok, payload, output))

    def _show_search_result(self, ok, payload, output):
        self.set_busy(False)
        self.refresh_status()
        if not payload or not payload.get("ok"):
            error = ""
            if payload:
                error = payload.get("error") or ""
            self.log_msg("Update check failed.\n" + (error or output or "No details."))
            messagebox.showerror("Check failed", error or output or "Windows Update did not return a list.")
            return

        self.updates = payload.get("updates") or []
        if isinstance(self.updates, dict):
            self.updates = [self.updates]
        self.checked = set()
        self._fill_tree()
        count = len(self.updates)
        self.log_msg(f"Found {count} update(s). Pick the ones you want, then download or install.")
        self.log_msg("The update service is temporarily on. Use Disable Updates Now when you are finished.")
        if count == 0:
            self.detail.config(text="No updates are waiting for this PC.")
        else:
            self.detail.config(text="Click a row to pick it. Download saves files for later testing. Install applies the picked updates.")

    def _fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        for index, update in enumerate(self.updates):
            picked = "☑" if index in self.checked else "☐"
            state = "Downloaded" if update.get("Downloaded") else "Available"
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    picked,
                    update.get("Title") or "",
                    update.get("KB") or "",
                    format_size(update.get("Size")),
                    state
                )
            )
        has_items = bool(self.updates)
        self.btn_download.config(state="normal" if has_items and not self.busy else "disabled")
        self.btn_install.config(state="normal" if has_items and not self.busy else "disabled")

    def on_tree_click(self, event):
        if self.busy:
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        index = int(row)
        if index in self.checked:
            self.checked.remove(index)
        else:
            self.checked.add(index)
        self._fill_tree()
        self.tree.selection_set(row)
        self.tree.focus(row)
        return "break"

    def on_tree_select(self, _event):
        selected = self.tree.selection()
        if not selected:
            return
        update = self.updates[int(selected[0])]
        description = (update.get("Description") or "").strip()
        categories = update.get("Categories") or ""
        text = update.get("Title") or ""
        if categories:
            text += "  |  " + categories
        if description:
            text += "\n" + description[:280]
        self.detail.config(text=text)

    def select_all(self):
        if self.busy:
            return
        self.checked = set(range(len(self.updates)))
        self._fill_tree()

    def select_none(self):
        if self.busy:
            return
        self.checked = set()
        self._fill_tree()

    def selected_updates(self):
        return [self.updates[index] for index in sorted(self.checked)]

    def open_download_folder(self):
        try:
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)
            os.startfile(DOWNLOAD_DIR)
        except Exception as e:
            messagebox.showerror("Download folder", str(e))

    def on_download(self):
        if self.busy:
            return
        chosen = self.selected_updates()
        if not chosen:
            messagebox.showinfo("Download", "Pick at least one update first.")
            return
        if not self.require_admin("Downloading updates"):
            return
        if not os.path.isdir("F:\\"):
            messagebox.showerror("Download folder", "F:\\ is not available. Connect that drive and try again.")
            return
        if not messagebox.askyesno(
            "Download selected",
            f"Download {len(chosen)} update(s) to:\n{DOWNLOAD_DIR}\n\n"
            "This saves the files for later testing. It does not install them."
        ):
            return
        self.log_msg(f"Downloading {len(chosen)} update(s) to {DOWNLOAD_DIR}...")
        self.set_busy(True)
        threading.Thread(target=self._do_download, args=(chosen,), daemon=True).start()

    def _write_selection(self, chosen):
        path = os.path.join(tempfile.gettempdir(), "wuc_selected.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(chosen, fh)
        return path

    def _progress(self, line):
        self.root.after(0, lambda text=line: self.log_msg(text))

    def _do_download(self, chosen):
        for line in prepare_update_access():
            self.root.after(0, lambda text=line: self.log_msg(text))
        try:
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)
        except Exception as e:
            self.root.after(0, lambda: self._finish_action(False, f"Could not create {DOWNLOAD_DIR}: {e}"))
            return
        selected_file = self._write_selection(chosen)
        out_file = os.path.join(tempfile.gettempdir(), "wuc_download.json")
        progress_file = os.path.join(tempfile.gettempdir(), "wuc_download_progress.txt")
        if os.path.isfile(progress_file):
            os.remove(progress_file)
        ok, output = run_ps_file(
            DOWNLOAD_SCRIPT,
            ["-SelectedFile", selected_file, "-DestRoot", DOWNLOAD_DIR, "-OutFile", out_file, "-ProgressFile", progress_file],
            timeout=3600,
            progress_file=progress_file,
            on_progress=self._progress
        )
        payload = None
        if os.path.isfile(out_file):
            try:
                payload = read_json(out_file)
            except Exception as e:
                output = str(e)
        self.root.after(0, lambda: self._finish_download(ok, payload, output))

    def _finish_download(self, ok, payload, output):
        self.set_busy(False)
        self.refresh_status()
        if not payload or not payload.get("ok"):
            error = (payload or {}).get("error") or output or "Download failed."
            self.log_msg(error)
            messagebox.showerror("Download failed", error)
            return
        saved = payload.get("saved") or []
        if isinstance(saved, dict):
            saved = [saved]
        for item in saved:
            files = item.get("Files") or []
            self.log_msg(f"Saved {item.get('Title')}\n  {item.get('Folder')} ({len(files)} file(s))")
        self.log_msg(f"Download finished. Files are in {DOWNLOAD_DIR}.")
        messagebox.showinfo("Download finished", f"The selected updates were saved in:\n{DOWNLOAD_DIR}")

    def on_install(self):
        if self.busy:
            return
        chosen = self.selected_updates()
        if not chosen:
            messagebox.showinfo("Install", "Pick at least one update first.")
            return
        if not self.require_admin("Installing updates"):
            return
        titles = "\n".join("- " + (item.get("Title") or "Update") for item in chosen[:8])
        if len(chosen) > 8:
            titles += f"\n- and {len(chosen) - 8} more"
        if not messagebox.askyesno(
            "Install selected",
            f"Install these {len(chosen)} update(s) on this PC?\n\n{titles}\n\n"
            f"Copies are also saved in {DOWNLOAD_DIR} when you use Download Selected.\n"
            "Windows may ask you to restart afterward."
        ):
            return
        self.log_msg(f"Installing {len(chosen)} update(s)...")
        self.set_busy(True)
        threading.Thread(target=self._do_install, args=(chosen,), daemon=True).start()

    def _do_install(self, chosen):
        for line in prepare_update_access():
            self.root.after(0, lambda text=line: self.log_msg(text))
        try:
            os.makedirs(DOWNLOAD_DIR, exist_ok=True)
            selected_for_save = self._write_selection(chosen)
            save_out = os.path.join(tempfile.gettempdir(), "wuc_download.json")
            save_progress = os.path.join(tempfile.gettempdir(), "wuc_download_progress.txt")
            if os.path.isfile(save_progress):
                os.remove(save_progress)
            self.root.after(0, lambda: self.log_msg(f"Saving copies to {DOWNLOAD_DIR} before install..."))
            save_ok, save_output = run_ps_file(
                DOWNLOAD_SCRIPT,
                ["-SelectedFile", selected_for_save, "-DestRoot", DOWNLOAD_DIR, "-OutFile", save_out, "-ProgressFile", save_progress],
                timeout=3600,
                progress_file=save_progress,
                on_progress=self._progress
            )
            if save_ok:
                self.root.after(0, lambda: self.log_msg(f"Copies saved in {DOWNLOAD_DIR}."))
            else:
                detail = save_output
                if os.path.isfile(save_out):
                    try:
                        detail = read_json(save_out).get("error") or detail
                    except Exception:
                        pass
                self.root.after(0, lambda text=detail: self.log_msg("Could not save copies: " + text))
        except Exception as e:
            self.root.after(0, lambda text=str(e): self.log_msg("Could not save copies: " + text))
        selected_file = self._write_selection(chosen)
        out_file = os.path.join(tempfile.gettempdir(), "wuc_install.json")
        progress_file = os.path.join(tempfile.gettempdir(), "wuc_install_progress.txt")
        if os.path.isfile(progress_file):
            os.remove(progress_file)
        ok, output = run_ps_file(
            INSTALL_SCRIPT,
            ["-SelectedFile", selected_file, "-OutFile", out_file, "-ProgressFile", progress_file],
            timeout=3600,
            progress_file=progress_file,
            on_progress=self._progress
        )
        payload = None
        if os.path.isfile(out_file):
            try:
                payload = read_json(out_file)
            except Exception as e:
                output = str(e)
        self.root.after(0, lambda: self._finish_install(ok, payload, output))

    def _finish_install(self, ok, payload, output):
        self.set_busy(False)
        self.refresh_status()
        if not payload or not payload.get("ok"):
            error = (payload or {}).get("error") or output or "Install failed."
            self.log_msg(error)
            messagebox.showerror("Install failed", error)
            return
        updates = payload.get("updates") or []
        if isinstance(updates, dict):
            updates = [updates]
        for item in updates:
            code = item.get("ResultCode")
            label = "installed" if code in (2, 3) else f"result {code}"
            self.log_msg(f"{item.get('Title')}: {label}")
        if payload.get("rebootRequired"):
            self.log_msg("A restart is required to finish installing.")
            messagebox.showinfo(
                "Install finished",
                "The selected updates were installed.\n\nRestart Windows when you are ready to finish."
            )
        else:
            self.log_msg("Install finished.")
            messagebox.showinfo("Install finished", "The selected updates were installed.")
        self.log_msg("Use Disable Updates Now when you are finished testing.")

    def _finish_action(self, ok, message):
        self.set_busy(False)
        self.log_msg(message)
        if not ok:
            messagebox.showerror("Update action", message)

# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # If launched with --elevated flag we already know we are admin
    root = tk.Tk()
    app = UpdateControllerApp(root)
    root.mainloop()
