param(
  [Parameter(Mandatory=$true)][string]$Out,
  [string]$TitleMatch = "toxlib",
  # b-1234: only capture windows owned by toxlib's own process (not browsers/editors
  # that merely have "toxlib" in their title).
  [string]$AllowedProcesses = "python,pythonw,python3,toxlib"
)

$ErrorActionPreference = 'Stop'
$progressPreference = 'SilentlyContinue'

function Emit-Result($obj) {
  $obj | ConvertTo-Json -Compress -Depth 4
}

try {
  Add-Type -AssemblyName System.Drawing
  Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class ToxlibShotNative {
  public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder text, int count);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextLengthW(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint nFlags);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
  [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out RECT pvAttribute, int cbAttribute);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
  public static void TryDpi() { try { SetProcessDPIAware(); } catch {} }
  public static string ReadTitle(IntPtr hWnd) {
    int len = GetWindowTextLengthW(hWnd);
    if (len <= 0) return "";
    StringBuilder sb = new StringBuilder(len + 2);
    GetWindowTextW(hWnd, sb, sb.Capacity);
    return sb.ToString();
  }
}
"@ -ErrorAction Stop
} catch {
  Emit-Result @{ ok = $false; code = "E_SCREENSHOT_FAILED"; message = ("cannot load capture runtime: " + $_.Exception.Message) }
  exit 0
}

try {
  [ToxlibShotNative]::TryDpi()
  $needle = $TitleMatch.ToLowerInvariant()
  $allowed = @()
  foreach ($name in $AllowedProcesses.Split(',')) {
    $trimmed = $name.Trim().ToLowerInvariant()
    if ($trimmed) { $allowed += $trimmed }
  }
  $procNames = @{}
  $foreground = [ToxlibShotNative]::GetForegroundWindow()
  $found = New-Object System.Collections.ArrayList
  $callback = [ToxlibShotNative+EnumWindowsProc]{
    param($hWnd, $lParam)
    try {
      if (-not [ToxlibShotNative]::IsWindowVisible($hWnd)) { return $true }
      if ([ToxlibShotNative]::IsIconic($hWnd)) { return $true }
      $title = [ToxlibShotNative]::ReadTitle($hWnd)
      if (-not $title) { return $true }
      $lower = $title.ToLowerInvariant()
      if (-not $lower.Contains($needle)) { return $true }
      [uint32]$winPid = 0
      [void][ToxlibShotNative]::GetWindowThreadProcessId($hWnd, [ref]$winPid)
      if ($winPid -eq 0) { return $true }
      $pname = $procNames[[int]$winPid]
      if ($null -eq $pname) {
        $proc = Get-Process -Id ([int]$winPid) -ErrorAction SilentlyContinue
        $pname = if ($proc) { $proc.ProcessName.ToLowerInvariant() } else { "" }
        $procNames[[int]$winPid] = $pname
      }
      if ($allowed -notcontains $pname) { return $true }
      $rect = New-Object ToxlibShotNative+RECT
      if ([ToxlibShotNative]::GetWindowRect($hWnd, [ref]$rect)) {
        $w = $rect.Right - $rect.Left
        $h = $rect.Bottom - $rect.Top
        if ($w -gt 0 -and $h -gt 0) {
          [void]$found.Add([pscustomobject]@{
            hwnd = $hWnd.ToInt64(); title = $title; left = $rect.Left; top = $rect.Top;
            right = $rect.Right; bottom = $rect.Bottom; width = $w; height = $h;
            foreground = ($hWnd -eq $foreground); exact = ($lower -eq $needle)
          })
        }
      }
    } catch {}
    return $true
  }
  [void][ToxlibShotNative]::EnumWindows($callback, [IntPtr]::Zero)

  if ($found.Count -eq 0) {
    Emit-Result @{ ok = $false; code = "E_WINDOW_NOT_FOUND"; message = ("no visible toxlib process window title matching '" + $TitleMatch + "' (allowed processes: " + ($allowed -join ",") + "; may be minimized or not running)") }
    exit 0
  }
  $chosen = $found | Sort-Object @{ Expression = { if ($_.exact) { 1 } else { 0 } }; Descending = $true }, @{ Expression = { if ($_.foreground) { 1 } else { 0 } }; Descending = $true }, @{ Expression = { $_.width * $_.height }; Descending = $true } | Select-Object -First 1

  $hwnd = [IntPtr]$chosen.hwnd
  $left = $chosen.left
  $top = $chosen.top
  $width = $chosen.width
  $height = $chosen.height
  try {
    $dwm = New-Object ToxlibShotNative+RECT
    $hr = [ToxlibShotNative]::DwmGetWindowAttribute($hwnd, 9, [ref]$dwm, [System.Runtime.InteropServices.Marshal]::SizeOf($dwm))
    if ($hr -eq 0) {
      $dw = $dwm.Right - $dwm.Left
      $dh = $dwm.Bottom - $dwm.Top
      if ($dw -gt 0 -and $dh -gt 0) {
        $left = $dwm.Left; $top = $dwm.Top; $width = $dw; $height = $dh
      }
    }
  } catch {}

  $mode = "printwindow"
  $bmp = $null
  $g = $null
  try {
    $bmp = New-Object System.Drawing.Bitmap($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $hdc = $g.GetHdc()
    $ok = $false
    try { $ok = [ToxlibShotNative]::PrintWindow($hwnd, $hdc, 2) } finally { $g.ReleaseHdc($hdc) }
    if (-not $ok) {
      $mode = "screen"
      $g.Dispose(); $g = $null
      $bmp.Dispose(); $bmp = $null
      $bmp = New-Object System.Drawing.Bitmap($width, $height, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
      $g = [System.Drawing.Graphics]::FromImage($bmp)
      $g.CopyFromScreen($left, $top, 0, 0, (New-Object System.Drawing.Size($width, $height)))
    }
    $bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
  } finally {
    if ($g) { $g.Dispose() }
    if ($bmp) { $bmp.Dispose() }
  }
  Emit-Result @{ ok = $true; hwnd = $chosen.hwnd; title = $chosen.title; width = $width; height = $height; mode = $mode; left = $left; top = $top }
  exit 0
} catch [System.ComponentModel.Win32Exception] {
  Emit-Result @{ ok = $false; code = "E_CAPTURE_DENIED"; message = ("cannot access interactive desktop or capture denied: " + $_.Exception.Message) }
  exit 0
} catch {
  Emit-Result @{ ok = $false; code = "E_SCREENSHOT_FAILED"; message = ("window capture failed: " + $_.Exception.Message) }
  exit 0
}
