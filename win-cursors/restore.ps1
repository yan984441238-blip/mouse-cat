# Restore original Windows cursors from backup_cursors.json
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backupFile = Join-Path $root "backup_cursors.json"
$regPath = "HKCU:\Control Panel\Cursors"

if (Test-Path $backupFile) {
    $orig = Get-Content -Path $backupFile -Raw | ConvertFrom-Json
    foreach ($prop in $orig.PSObject.Properties) {
        if ($prop.Name -eq "__scheme__") {
            Set-ItemProperty -Path $regPath -Name "(default)" -Value ([string]$prop.Value)
        } else {
            Set-ItemProperty -Path $regPath -Name $prop.Name -Value ([string]$prop.Value)
        }
    }
} else {
    # Fallback: clear custom paths so Windows uses default cursors
    $names = @("Arrow","Hand","AppStarting","Wait","IBeam","Crosshair","SizeAll","No","Help","NWPen","UpArrow")
    foreach ($n in $names) { Set-ItemProperty -Path $regPath -Name $n -Value "" }
    Set-ItemProperty -Path $regPath -Name "(default)" -Value ""
}

Add-Type @"
using System;
using System.Runtime.InteropServices;
public class CursorRestore {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
}
"@
[CursorRestore]::SystemParametersInfo(0x0057, 0, [IntPtr]::Zero, 0x03) | Out-Null
Write-Host "Restored original Windows cursors!" -ForegroundColor Green
