# Win Updates Stop

Win Updates Stop is a Windows desktop app that keeps Windows Update turned off until you explicitly ask for a scan. The installed program is named **Windows Update Controller**.

## About

Automatic Windows updates download and install on their own. Win Updates Stop holds that process until you decide to look for updates.

**Disable Updates Now** does two things:

- It stops these services and sets them so they do not start with Windows:
  - Windows Update (`wuauserv`)
  - Update Orchestrator Service (`UsoSvc`)
  - Windows Update Medic Service (`WaaSMedicSvc`)
- It sets the policy `NoAutoUpdate` to `1` and `AUOptions` to `1` under `HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU`.

While that policy and those services stay off, Windows does not automatically download or install updates. Security fixes stay waiting until you turn scanning back on.

**Check for Updates** temporarily starts the Windows Update service, clears the `NoAutoUpdate` value, starts a scan, and opens Windows Update in Settings. After the settings window opens, the app asks whether you want updates disabled again.

The status panel shows whether the Windows Update service is running, whether the `NoAutoUpdate` policy is set, and whether the app is running as administrator.

Administrator rights are optional. You can open the app and read status without them. Changing update settings requires administrator rights, and the app asks before it restarts itself elevated. If you decline, it stays open.

The blue pause icon is used for the desktop shortcut, the Start menu entry, and the taskbar button while the app is open.

While updates are disabled, Windows will not install security updates on its own. Scan when you want those fixes. Windows can also re-enable an update service later. Use **Refresh Status**, then **Disable Updates Now** again if you still want updates off.

## Install

The setup file in this repository is `WindowsUpdateController-Setup.exe`. The full install steps, the screen-by-screen choices, and the same explanation of what the app changes are in [Win Updates Stop - Install Guide.pdf](Win%20Updates%20Stop%20-%20Install%20Guide.pdf).

1. Close any older setup window, then run `WindowsUpdateController-Setup.exe`.
2. Choose **install for all users** (asks for administrator approval and uses `C:\Program Files\Windows Update Controller`) or **install for me only**.
3. Leave **Create a desktop shortcut** checked to put the blue pause icon on the desktop.
4. Finish setup. You can launch Windows Update Controller from the last page, the desktop icon, or the Start menu.

## Uninstall

Open **Settings > Apps**, select **Windows Update Controller**, and uninstall it. That removes the program and its shortcuts. Uninstalling does not turn the update services back on. Use **Check for Updates** first if you want Windows Update working again.
