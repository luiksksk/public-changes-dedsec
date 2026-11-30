param(
    [Parameter(Mandatory = $true)]
    [string]$Root
)

$ErrorActionPreference = "SilentlyContinue"

$cmd = Join-Path $Root "Iniciar-Victory-Deck.cmd"
$ico = Join-Path $Root "assets\victory-deck.ico"
if (-not (Test-Path $cmd) -or -not (Test-Path $ico)) { exit 0 }

# O atalho vai para a Area de Trabalho (funciona tambem com Desktop redirecionado para OneDrive).
$desktop = [Environment]::GetFolderPath("Desktop")
if (-not $desktop) { $desktop = [Environment]::GetFolderPath("DesktopDirectory") }
if (-not $desktop) { exit 0 }

$lnkPath = Join-Path $desktop "VIctory Engine Deck.lnk"
$cmdExe = Join-Path $env:SystemRoot "System32\cmd.exe"
$expectedArgs = "/c `"`"$cmd`"`""
$expectedIcon = "$ico,0"

# Remove o atalho antigo que ficava dentro da pasta do projeto.
$legacyLnk = Join-Path $Root "VIctory Engine Deck.lnk"
if (Test-Path $legacyLnk) { Remove-Item $legacyLnk -Force }

$wsh = New-Object -ComObject WScript.Shell
$needsUpdate = $true
if (Test-Path $lnkPath) {
    $current = $wsh.CreateShortcut($lnkPath)
    $needsUpdate = (
        ($current.TargetPath -ne $cmdExe) -or
        ($current.Arguments -ne $expectedArgs) -or
        ($current.WorkingDirectory -ne $Root) -or
        ($current.IconLocation -ne $expectedIcon)
    )
}

if ($needsUpdate) {
    $shortcut = $wsh.CreateShortcut($lnkPath)
    $shortcut.TargetPath = $cmdExe
    $shortcut.Arguments = $expectedArgs
    $shortcut.WorkingDirectory = $Root
    $shortcut.IconLocation = $expectedIcon
    $shortcut.Description = "Abrir o VIctory Engine Deck (NVIDIA / AMD / RX 580)"
    $shortcut.Save()
}
