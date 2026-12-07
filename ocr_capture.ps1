# 对屏幕指定矩形做 Windows 内置 OCR，输出 TSV：left	top	width	height	text
# 纯系统组件（System.Drawing + WinRT Windows.Media.Ocr），无第三方依赖。
param(
  [Parameter(Mandatory=$true)][int]$X,
  [Parameter(Mandatory=$true)][int]$Y,
  [Parameter(Mandatory=$true)][int]$W,
  [Parameter(Mandatory=$true)][int]$H,
  [string]$Lang = "zh-Hans-CN",
  [string]$OutPng = "",
  [int]$Scale = 2
)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Runtime.WindowsRuntime

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await-Operation($op, $resultType) {
  $m = $asTaskGeneric.MakeGenericMethod($resultType)
  $t = $m.Invoke($null, @($op))
  $t.Wait() | Out-Null
  $t.Result
}

# 1. 截屏裁剪
$bmp = New-Object System.Drawing.Bitmap $W, $H
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($X, $Y, 0, 0, (New-Object System.Drawing.Size $W, $H))
$g.Dispose()
if ($OutPng -ne "") { $bmp.Save($OutPng, [System.Drawing.Imaging.ImageFormat]::Png) }
# 放大后再 OCR：小字号中文识别率显著提升；坐标输出时按 Scale 等比缩回
if ($Scale -gt 1) {
  $big = New-Object System.Drawing.Bitmap ($W * $Scale), ($H * $Scale)
  $g2 = [System.Drawing.Graphics]::FromImage($big)
  $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
  $g2.DrawImage($bmp, 0, 0, $W * $Scale, $H * $Scale)
  $g2.Dispose()
  $bmp.Dispose()
  $bmp = $big
}
$tmp = Join-Path $env:TEMP ("wkk_ocr_" + [guid]::NewGuid().ToString("N") + ".png")
$bmp.Save($tmp, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()

try {
  # 2. 载入 WinRT 位图
  [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
  [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime] | Out-Null
  [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
  [Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null

  $file = Await-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
  $stream = Await-Operation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder = Await-Operation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $software = Await-Operation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])

  $language = New-Object Windows.Globalization.Language $Lang
  $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
  if ($null -eq $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
  $result = Await-Operation ($engine.RecognizeAsync($software)) ([Windows.Media.Ocr.OcrResult])

  # 3. 词级坐标输出（坐标加上矩形原点，换算为全屏坐标）
  foreach ($line in $result.Lines) {
    foreach ($word in $line.Words) {
      $r = $word.BoundingRect
      $text = ($word.Text -replace "[`t`r`n]", " ").Trim()
      if ($text) {
        # 放大坐标缩回原图尺度，再换算屏幕绝对坐标
        Write-Output ("{0}`t{1}`t{2}`t{3}`t{4}" -f ([int]($r.X / $Scale + $X)), ([int]($r.Y / $Scale + $Y)), ([int]($r.Width / $Scale)), ([int]($r.Height / $Scale)), $text)
      }
    }
  }
}
finally {
  Remove-Item $tmp -ErrorAction SilentlyContinue
}
