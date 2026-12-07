# 用 PrintWindow(PW_RENDERFULLCONTENT=2) 抓取指定 HWND 的完整窗口位图。
# GDI CopyFromScreen 抓不到 mmui 的 DirectComposition 渲染面（黑屏），
# PrintWindow flag2 可让 DComp 内容回放到位图（4.2.1.9 实测有效）。
param(
  [Parameter(Mandatory=$true)][int]$Hwnd,
  [Parameter(Mandatory=$true)][string]$OutPng
)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Drawing
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WkCapture {
  [DllImport("user32.dll")]
  public static extern bool PrintWindow(IntPtr hwnd, IntPtr hdcBlt, uint nFlags);
  [DllImport("user32.dll")]
  public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
  public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
}
"@
$r = New-Object WkCapture+RECT
[WkCapture]::GetWindowRect([IntPtr]$Hwnd, [ref]$r) | Out-Null
$w = $r.Right - $r.Left
$h = $r.Bottom - $r.Top
if ($w -le 0 -or $h -le 0) { throw "invalid window rect for hwnd $Hwnd" }
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
try {
  $ok = [WkCapture]::PrintWindow([IntPtr]$Hwnd, $hdc, 2)
  if (-not $ok) { throw "PrintWindow failed for hwnd $Hwnd" }
}
finally {
  $g.ReleaseHdc($hdc)
  $g.Dispose()
}
$full = if ([System.IO.Path]::IsPathRooted($OutPng)) { $OutPng } else { Join-Path (Get-Location) $OutPng }
$bmp.Save($full, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
# 输出位图原点与尺寸，供调用方做坐标换算
Write-Output ("{0}`t{1}`t{2}`t{3}" -f $r.Left, $r.Top, $w, $h)
