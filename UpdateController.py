import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
import subprocess
import sys
import os
import ctypes
import winreg
import threading

# ---------------------------------------------------------------------------
# Elevation helpers
# ---------------------------------------------------------------------------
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

def run_ps(cmd):
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return result.returncode == 0, result.stdout + result.stderr
    except Exception as e:
        return False, str(e)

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

def enable_and_scan():
    if not is_admin():
        return False, "Administrator rights are required."

    log = []
    # Temporarily enable service
    ok, out = run_ps("Set-Service -Name wuauserv -StartupType Manual; Start-Service -Name wuauserv")
    log.append(f"Service start: {'OK' if ok else out}")

    # Remove the blocking policy temporarily
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
                             0, winreg.KEY_SET_VALUE)
        winreg.DeleteValue(key, "NoAutoUpdate")
        winreg.CloseKey(key)
        log.append("Policy temporarily cleared")
    except:
        log.append("Policy clear skipped (not present)")

    # Trigger scan
    run_ps("Start-Process usoclient.exe -ArgumentList StartScan -Wait")
    log.append("Scan triggered")

    # Open Settings
    os.startfile("ms-settings:windowsupdate")
    log.append("Windows Update settings opened")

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
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------
class UpdateControllerApp:
    def __init__(self, root):
        self.root = root
        root.title("Windows Update Controller")
        root.geometry("520x470")
        root.resizable(False, False)
        apply_window_icon(root)

        # Style
        style = ttk.Style()
        style.theme_use("vista")

        ttk.Label(root, text="Windows Update Controller", font=("Segoe UI", 16, "bold")).pack(pady=(15, 5))
        ttk.Label(root, text="Updates stay off unless you explicitly request them",
                  font=("Segoe UI", 9)).pack(pady=(0, 15))

        # Status frame
        status_frame = ttk.LabelFrame(root, text=" Current Status ", padding=10)
        status_frame.pack(fill="x", padx=20, pady=5)
        self.status_text = tk.Text(status_frame, height=5, width=60, font=("Consolas", 9),
                                    state="disabled", bg="#f4f4f4")
        self.status_text.pack()

        # Buttons
        btn_frame = ttk.Frame(root)
        btn_frame.pack(pady=15)

        self.btn_disable = ttk.Button(btn_frame, text="Disable Updates Now", width=25,
                                       command=self.on_disable)
        self.btn_disable.grid(row=0, column=0, padx=5, pady=5)

        self.btn_check = ttk.Button(btn_frame, text="Check for Updates", width=25,
                                     command=self.on_check)
        self.btn_check.grid(row=0, column=1, padx=5, pady=5)

        self.btn_admin = ttk.Button(btn_frame, text="Run as Administrator", width=52,
                                     command=self.on_elevate)
        self.btn_admin.grid(row=1, column=0, columnspan=2, padx=5, pady=5)

        self.btn_refresh = ttk.Button(btn_frame, text="Refresh Status", width=52,
                                       command=self.refresh_status)
        self.btn_refresh.grid(row=2, column=0, columnspan=2, pady=5)

        if is_admin():
            self.btn_admin.config(text="Running as administrator", state="disabled")

        # Log
        log_frame = ttk.LabelFrame(root, text=" Log ", padding=5)
        log_frame.pack(fill="both", expand=True, padx=20, pady=(5, 15))
        self.log = scrolledtext.ScrolledText(log_frame, height=6, font=("Consolas", 8),
                                              state="disabled")
        self.log.pack(fill="both", expand=True)

        self.refresh_status()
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
        if not is_admin():
            if messagebox.askyesno("Elevation Required",
                                   "Disabling updates requires administrator rights.\n\n"
                                   "Restart the application as administrator?"):
                if not run_elevated():
                    self.log_msg("Administrator rights were not granted.")
            else:
                self.log_msg("Disabling updates was cancelled.")
            return

        self.log_msg("Disabling updates...")
        threading.Thread(target=self._do_disable, daemon=True).start()

    def _do_disable(self):
        ok, msg = disable_updates()
        self.root.after(0, lambda: self.log_msg(msg))
        self.root.after(0, self.refresh_status)
        if ok:
            self.root.after(0, lambda: messagebox.showinfo("Done", "Windows Updates have been disabled."))

    def on_check(self):
        if not is_admin():
            if messagebox.askyesno("Elevation Required",
                                   "Checking for updates requires administrator rights.\n\n"
                                   "Restart the application as administrator?"):
                if not run_elevated():
                    self.log_msg("Administrator rights were not granted.")
            else:
                self.log_msg("Update check was cancelled.")
            return

        if not messagebox.askyesno("Confirm",
                                   "This will temporarily enable the update service,\n"
                                   "start a scan, and open Windows Update settings.\n\n"
                                   "Continue?"):
            return

        self.log_msg("Temporarily enabling updates and starting scan...")
        threading.Thread(target=self._do_check, daemon=True).start()

    def _do_check(self):
        ok, msg = enable_and_scan()
        self.root.after(0, lambda: self.log_msg(msg))
        self.root.after(0, self.refresh_status)

        # After a delay, offer to re-disable
        self.root.after(8000, self._offer_redisable)

    def _offer_redisable(self):
        if messagebox.askyesno("Re-disable?",
                               "Update settings window is open.\n\n"
                               "When you are finished, click Yes to disable updates again."):
            self.on_disable()

# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # If launched with --elevated flag we already know we are admin
    root = tk.Tk()
    app = UpdateControllerApp(root)
    root.mainloop()
