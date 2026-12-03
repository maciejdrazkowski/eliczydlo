<#
.SYNOPSIS
    Tworzy skrót na Pulpicie uruchamiający aplikację okienkową.

.OPIS
    Skrót woła `pythonw.exe -m eliczydlo.gui` ze środowiska
    wirtualnego `src/.venv` tego repozytorium, BEZ okna konsoli
    (`pythonw`, nie `python`). Działa niezależnie od katalogu
    roboczego, z którego zostanie kliknięty — ścieżka do interpretera
    i katalog startowy są zapisane w skrócie jako bezwzględne, a pakiet
    `eliczydlo` jest zainstalowany w tym `.venv` w trybie edytowalnym
    (`pip install -e src`), więc `-m eliczydlo.gui` znajduje moduł
    niezależnie od cwd.

    Skrypt służy do pracy z drzewa źródeł (deweloper). Użytkownik
    instaluje program instalatorem `.exe` z `packaging/windows/`, który
    sam zakłada skrót „eLiczydło” na Pulpicie i w menu Start. Skrót ze
    źródeł ma w nazwie dopisek „(źródła)”, żeby nie nadpisywać skrótu
    z instalatora i odwrotnie.

    Warunek wstępny: log
    plikowy i `sys.excepthook` (`gui/logowanie.py`) muszą
    już działać — inaczej `pythonw` zamienia każdy błąd startu w ciszę.
    Ten skrypt tego NIE sprawdza w locie (to zależność czasu budowy,
    nie czasu tworzenia skrótu) — jest to zagwarantowane przez to, że
    ten skrypt powstał po logowaniu GUI.

.PRZYKŁAD
    src\.venv\Scripts\python.exe -m ... nie jest tu potrzebny — ten
    skrypt to zwykły PowerShell, uruchamiany raz, ręcznie:

        pwsh -File src\scripts\utworz_skrot_pulpit.ps1

    Uruchomienie powtórne nadpisuje istniejący skrót (idempotentne) —
    przydatne, gdyby repozytorium zostało przeniesione w inne miejsce
    na dysku i skrót trzeba przeliczyć na nową ścieżkę.
#>

[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

# Katalog główny repo = dwa poziomy nad tym skryptem (src/scripts/<ten
# plik> -> src/ -> katalog główny). Liczone od $PSScriptRoot, NIE od
# bieżącego katalogu roboczego — ten skrypt sam musi działać
# niezależnie od tego, skąd zostanie odpalony.
$katalogGlowny = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$pythonw = Join-Path $katalogGlowny "src\.venv\Scripts\pythonw.exe"

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "Nie znaleziono $pythonw — środowisko wirtualne src/.venv nie istnieje lub nie jest kompletne. Załóż je najpierw (patrz src/README.md)."
}

$pulpit = [Environment]::GetFolderPath("Desktop")
$sciezkaSkrotu = Join-Path $pulpit "eLiczydło (źródła).lnk"

$wshShell = New-Object -ComObject WScript.Shell
$skrot = $wshShell.CreateShortcut($sciezkaSkrotu)
$skrot.TargetPath = $pythonw
$skrot.Arguments = "-m eliczydlo.gui"
$skrot.WorkingDirectory = $katalogGlowny
# Ikona domyślna interpretera Pythona — zero dodatkowych zależności
# (ikona domyślna, bez dokładania zależności).
$skrot.IconLocation = "$pythonw,0"
$skrot.Description = "eLiczydło z drzewa źródeł — KSeF, KPIR, JPK, podatki"
$skrot.Save()

Write-Host "Skrót utworzony: $sciezkaSkrotu"
Write-Host "Cel: `"$pythonw`" -m eliczydlo.gui"
Write-Host "Katalog startowy: $katalogGlowny"
