param([string]$Setup, [string]$Samples, [string]$Out, [string]$Older = "", [int]$Together = 4)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Out | Out-Null
$app = "$env:LOCALAPPDATA\Programs\Alidade\Alidade.exe"
$data = "$env:APPDATA\Alidade"
$report = [ordered]@{}

function Write-Step($name, $value) {
    $report[$name] = $value
    Write-Output "$name = $value"
    $report | ConvertTo-Json -Depth 5 | Out-File -Encoding utf8 "$Out\report.json"
}

function Wait-Only($program, $arguments, $seconds = 300) {
    $p = Start-Process $program $arguments -PassThru
    $null = $p.Handle
    if (-not $p.WaitForExit($seconds * 1000)) { $p.Kill(); return "took too long" }
    return $p.ExitCode
}

function Install-Copy($file) {
    Wait-Only $file "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER /LOG=`"$Out\install-$((Get-Item $file).BaseName).log`""
}

function Save-Screen($name) {
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $picture = New-Object System.Drawing.Bitmap $b.Width, $b.Height
        $g = [System.Drawing.Graphics]::FromImage($picture)
        $g.CopyFromScreen(0, 0, 0, 0, $picture.Size)
        $picture.Save("$Out\$name.png")
    } catch { Write-Output "no picture: $_" }
}

function Read-Version { (Get-Item $app).VersionInfo.ProductVersion }

$os = Get-CimInstance Win32_OperatingSystem
Write-Step "windows" "$($os.Caption) $($os.BuildNumber)"
Write-Step "tar" ((& "$env:SystemRoot\System32\tar.exe" --version) -join " ")
Write-Step "edge" (Test-Path "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe")
Write-Step "mfc" (Test-Path "$env:SystemRoot\System32\mfc140u.dll")

if ($Older) {
    Write-Step "older installed" (Install-Copy $Older)
    Write-Step "older version" (Read-Version)
    Start-Sleep 8
    Write-Step "older alive" (@(Get-Process Alidade -ErrorAction SilentlyContinue).Count)
}
Write-Step "installed" (Install-Copy $Setup)
Write-Step "version" (Read-Version)
Start-Sleep 10
Write-Step "alive in the background" (@(Get-Process Alidade -ErrorAction SilentlyContinue).Count)
Start-Process $app
Start-Sleep 10
Save-Screen "window"
Write-Step "window" ((Get-Process Alidade -ErrorAction SilentlyContinue | Where-Object MainWindowTitle | ForEach-Object MainWindowTitle) -join ", ")
if (Test-Path "$data\last_problem.txt") { Copy-Item "$data\last_problem.txt" $Out }

$work = "$env:TEMP\alidade-try"
Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue
$jobs = @()
foreach ($sample in Get-ChildItem $Samples -File) {
    $asked = "$Out\options-$($sample.Name).txt"
    $p = Start-Process $app "--convert `"$($sample.FullName)`" nonsense" -PassThru -RedirectStandardError $asked
    if (-not $p.WaitForExit(120000)) { $p.Kill() }
    $text = Get-Content $asked -Raw -Encoding utf8
    if ($text -notmatch "Options: (.*)") { $jobs += [pscustomobject]@{File = $sample.Name; Option = "?"; Code = 1; Said = "$text".Trim(); Made = 0; Process = $null }; continue }
    foreach ($option in $Matches[1].Trim() -split ", ") {
        if ($option -in "phone", "shelf", "binder", "details") { continue }
        $folder = "$work\$($sample.BaseName)-$($sample.Extension.Trim('.'))-$option"
        New-Item -ItemType Directory -Force $folder | Out-Null
        Copy-Item $sample.FullName $folder
        while (@($jobs | Where-Object { $_.Process -and -not $_.Process.HasExited }).Count -ge $Together) { Start-Sleep -Milliseconds 60 }
        $p = Start-Process $app "--convert `"$folder\$($sample.Name)`" $option" -PassThru -RedirectStandardError "$folder.err" -RedirectStandardOutput "$folder.out"
        $null = $p.Handle
        $jobs += [pscustomobject]@{File = $sample.Name; Option = $option; Code = $null; Said = ""; Made = 0; Folder = $folder; Process = $p }
    }
}
foreach ($job in $jobs | Where-Object Process) {
    if (-not $job.Process.WaitForExit(180000)) { $job.Process.Kill(); $job.Said = "took too long" }
    $job.Code = $job.Process.ExitCode
    if (-not $job.Said) { $job.Said = "$(Get-Content "$($job.Folder).err" -Raw -Encoding utf8)".Trim() }
    $made = @(Get-Content "$($job.Folder).out" -Encoding utf8 | Where-Object { $_ -and (Test-Path -LiteralPath $_) })
    $job.Made = ($made | ForEach-Object { Get-ChildItem -LiteralPath $_ -Recurse -File } | Measure-Object Length -Sum).Sum
}
$jobs | Select-Object File, Option, Code, Made, Said | Export-Csv -NoTypeInformation -Encoding utf8 "$Out\conversions.csv"
Write-Step "conversions" $jobs.Count
Write-Step "conversions done" @($jobs | Where-Object { $_.Code -eq 0 -and $_.Made -gt 0 }).Count
$fine = "is missing\. Install it", "has its own window", "^No (invoice|text|QR)", "can already be searched"
$wrong = @($jobs | Where-Object { $said = $_.Said; $_.Code -ne 0 -and -not ($fine | Where-Object { $said -match $_ }) })
Write-Step "unexpected" @($wrong | ForEach-Object { "$($_.File) > $($_.Option): $($_.Said)" })
if (Test-Path "$data\diary.txt") { Copy-Item "$data\diary.txt" $Out }

$remover = "$env:LOCALAPPDATA\Programs\Alidade\unins000.exe"
Write-Step "uninstalled" (Wait-Only $remover "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART")
Start-Sleep 12
Write-Step "left after uninstalling" (@(Get-ChildItem "$env:LOCALAPPDATA\Programs\Alidade" -Recurse -File -ErrorAction SilentlyContinue).Count)
Write-Step "still running" (@(Get-Process Alidade -ErrorAction SilentlyContinue).Count)
Write-Step "startup entry left" ([bool](Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue).Alidade)
Write-Step "finished" $true
$healthy = $report["installed"] -eq 0 -and $report["alive in the background"] -eq 1 -and $report["window"] -and $report["uninstalled"] -eq 0 `
    -and $report["left after uninstalling"] -eq 0 -and $report["still running"] -eq 0 -and -not $report["startup entry left"]
if ($wrong -or -not $healthy) { Write-Output "Something failed: see the report."; exit 1 }
