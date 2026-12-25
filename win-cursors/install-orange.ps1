# Apply Orange Cat animated cursors to Windows (instant, no reboot required)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pack = Join-Path $root "orange"
$backupFile = Join-Path $root "backup_cursors.json"
$regPath = "HKCU:\Control Panel\Cursors"

$map = @{
    "Arrow" = "Normal.ani"
    "Hand" = "Link.ani"
    "AppStarting" = "Working.ani"
    "Wait" = "Busy.ani"
    "IBeam" = "Text.ani"
    "Crosshair" = "Precision.ani"
    "SizeAll" = "Move.ani"
    "No" = "Unavailable.ani"
    "Help" = "Help.ani"
    "NWPen" = "Handwriting.ani"
    "UpArrow" = "Alternate.ani"
}

# Backup original cursors once (never overwrite an existing backup)
if (-not (Test-Path $backupFile)) {
    $orig = @{}
    $props = Get-ItemProperty -Path $regPath
    foreach ($k in $map.Keys) {
        $val = $props.$k
        $orig[$k] = if ($null -eq $val) { "" } else { [string]$val }
    }
    $orig["__scheme__"] = [string]$props."(default)"
    $orig | ConvertTo-Json | Set-Content -Path $backupFile -Encoding UTF8
    Write-Host "Backed up original cursors to $backupFile" -ForegroundColor Cyan
}

foreach ($k in $map.Keys) {
    $file = Join-Path $pack $map[$k]
    if (Test-Path $file) {
        Set-ItemProperty -Path $regPath -Name $k -Value $file
    }
}
Set-ItemProperty -Path $regPath -Name "(default)" -Value "Cat Cursor (orange)"

# Notify Windows to reload cursors immediately
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class CursorReload {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
}
"@
[CursorReload]::SystemParametersInfo(0x0057, 0, [IntPtr]::Zero, 0x03) | Out-Null
Write-Host "Applied Cat Cursor (orange) successfully!" -ForegroundColor Green
Write-Host "Run restore.ps1 anytime to revert back to your original Windows cursors." -ForegroundColor Gray
