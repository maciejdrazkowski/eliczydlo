# Test instalatora na czystym runnerze Windows w czterech krokach (każdy to
# osobny krok workflow, żeby awaria wskazywała, co zawiodło):
#   instaluj    instalacja cicha jako zwykły użytkownik, pliki i skróty,
#               zmienna użytkownika ze ścieżką configu
#   dymny       CLI --help, okno bez configu (log w katalogu ze zmiennej),
#               założenie podmiotu w tym katalogu, okno na tym configu
#   nawierzch   instalacja nowszej wersji na wierzch, config i dane zostają,
#               zmienna ustawiona przez użytkownika nie jest nadpisana
#   odinstaluj  odinstalowanie: katalog programu znika, dane i zmienna zostają
# Config i dane testowe leżą w %LOCALAPPDATA%\<NazwaAplikacji>, tam gdzie
# wskazuje zmienna z instalatora, poza katalogiem programu, jak u użytkownika.

[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('instaluj', 'dymny', 'nawierzch', 'odinstaluj')][string]$Krok,
    [Parameter(Mandatory)][string]$NazwaAplikacji,
    [Parameter(Mandatory)][string]$AppId,
    [Parameter(Mandatory)][string]$ZmiennaConfig,
    [string]$Instalator,
    [string]$Wersja,
    [string]$NazwaCli = 'eliczydlo',
    [string]$NazwaOkna = 'eliczydlo-okno',
    [int]$SekundyOkna = 12
)

$ErrorActionPreference = 'Stop'

$katalogProgramu = Join-Path $env:LOCALAPPDATA "Programs\$NazwaAplikacji"
$katalogDanych = Join-Path $env:LOCALAPPDATA $NazwaAplikacji
# Podmiot testowy zamieszkuje w katalogu danych, bo tam wskazuje zmienna
# ustawiona przez instalator (config.toml w katalogu danych).
$katalogFirmy = $katalogDanych
$plikConfig = Join-Path $katalogFirmy 'config.toml'
$katalogLogow = Join-Path $katalogDanych 'dane\logi'
$katalogDziennikow = Join-Path $env:RUNNER_TEMP 'dzienniki'
$kluczOdinstalowania = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{$AppId}_is1"
$skrotPulpit = Join-Path ([Environment]::GetFolderPath('Desktop')) "$NazwaAplikacji.lnk"
$skrotStart = Join-Path ([Environment]::GetFolderPath('Programs')) "$NazwaAplikacji.lnk"
# NIP fikcyjny z poprawną sumą kontrolną.
$nipTestowy = '1234563218'
$wartoscZmiennejPrzedInstalacja = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')

New-Item -ItemType Directory -Force -Path $katalogDziennikow | Out-Null

function Wymagaj([bool]$warunek, [string]$opis) {
    if (-not $warunek) { throw "NIE SPEŁNIONE: $opis" }
    Write-Host "OK: $opis"
}

function Uruchom-Instalator([string]$plik, [string]$nazwaDziennika) {
    $dziennik = Join-Path $katalogDziennikow $nazwaDziennika
    $proces = Start-Process -FilePath $plik -Wait -PassThru -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CURRENTUSER', "/LOG=`"$dziennik`""
    )
    Wymagaj ($proces.ExitCode -eq 0) "instalator $(Split-Path $plik -Leaf) zakończył się kodem 0 (jest $($proces.ExitCode))"
}

function Zrzut-Ekranu([string]$nazwa) {
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        $ekran = [System.Windows.Forms.SystemInformation]::VirtualScreen
        $bmp = New-Object System.Drawing.Bitmap $ekran.Width, $ekran.Height
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.CopyFromScreen($ekran.Left, $ekran.Top, 0, 0, $bmp.Size)
        $bmp.Save((Join-Path $katalogDziennikow $nazwa))
        $g.Dispose(); $bmp.Dispose()
    }
    catch { Write-Host "Zrzut ekranu się nie udał: $_" }
}

function Uruchom-Okno([string]$config, [string]$platforma, [string]$temp, [string]$katalogLogu) {
    # Okno nie ma konsoli: żywotność mierzymy procesem, a diagnostykę logiem.
    $stare = @{
        ELICZYDLO_CONFIG = $env:ELICZYDLO_CONFIG
        QT_QPA_PLATFORM  = $env:QT_QPA_PLATFORM
        TEMP             = $env:TEMP
        TMP              = $env:TMP
    }
    try {
        $env:ELICZYDLO_CONFIG = $config
        if ($platforma) { $env:QT_QPA_PLATFORM = $platforma } else { Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue }
        if ($temp) {
            New-Item -ItemType Directory -Force -Path $temp | Out-Null
            $env:TEMP = $temp
            $env:TMP = $temp
        }
        $proces = Start-Process -FilePath (Join-Path $katalogProgramu "$NazwaOkna.exe") -PassThru
        # Zimny start (pierwsze wczytanie PySide6 z dysku, skanowanie
        # antywirusowe) bywa długi, więc czekamy do 90 s na pojawienie się
        # gui.log, a dopiero potem $SekundyOkna s na ewentualny upadek.
        $limit = (Get-Date).AddSeconds(90)
        while (-not $proces.HasExited -and (Get-Date) -lt $limit -and
               -not (Get-ChildItem -Path $katalogLogu -Recurse -Filter 'gui.log' -ErrorAction SilentlyContinue)) {
            Start-Sleep -Seconds 1
        }
        Start-Sleep -Seconds $SekundyOkna
        $zyje = -not $proces.HasExited
        $kod = if ($zyje) { $null } else { $proces.ExitCode }
        $tytul = $null
        if ($zyje) {
            $proces.Refresh()
            $tytul = $proces.MainWindowTitle
            Write-Host "Okno: tytuł głównego okna procesu: '$tytul'"
            Zrzut-Ekranu ("okno-" + [guid]::NewGuid().ToString('N') + ".png")
            Stop-Process -Id $proces.Id -Force
            # Stop-Process wraca przed końcem procesu; gui.log jest otwarty do zapisu, dopóki proces żyje.
            $proces.WaitForExit(30000) | Out-Null
        }
        return [pscustomobject]@{ Zyje = $zyje; KodWyjscia = $kod; Tytul = $tytul }
    }
    finally {
        foreach ($nazwa in $stare.Keys) {
            if ($null -eq $stare[$nazwa]) { Remove-Item "Env:$nazwa" -ErrorAction SilentlyContinue }
            else { Set-Item "Env:$nazwa" $stare[$nazwa] }
        }
    }
}

function Odczytaj-Dziennik([string]$katalog) {
    $plik = Get-ChildItem -Path $katalog -Recurse -Filter 'gui.log' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $plik) { return $null }
    Copy-Item $plik.FullName (Join-Path $katalogDziennikow ("gui-" + [guid]::NewGuid().ToString('N') + ".log"))
    return [pscustomobject]@{ Tresc = [System.IO.File]::ReadAllText($plik.FullName) }
}

function Sprawdz-Pliki {
    Wymagaj (Test-Path (Join-Path $katalogProgramu "$NazwaCli.exe")) "jest $NazwaCli.exe w katalogu programu"
    Wymagaj (Test-Path (Join-Path $katalogProgramu "$NazwaOkna.exe")) "jest $NazwaOkna.exe w katalogu programu"
    Wymagaj (Test-Path (Join-Path $katalogProgramu '_internal')) "jest katalog _internal"
    Wymagaj (Test-Path (Join-Path $katalogProgramu 'config.przyklad.toml')) "jest config.przyklad.toml w katalogu programu"
    $katalogLicencji = Join-Path $katalogProgramu 'licencje'
    $licencjaProgramu = Join-Path $katalogLicencji 'LICENSE.txt'
    Wymagaj (Test-Path $licencjaProgramu) "jest licencje\LICENSE.txt w katalogu programu"
    $tekstLicencji = [System.IO.File]::ReadAllText($licencjaProgramu, [System.Text.Encoding]::UTF8)
    Wymagaj (($tekstLicencji -match 'MIT License') -and ($tekstLicencji -match 'Copyright \(c\) 2026 autorzy eLiczydła')) "licencja programu to MIT z linią Copyright (c) 2026 autorzy eLiczydła"
    Wymagaj (Test-Path (Join-Path $katalogLicencji 'LGPL-3.0-only.txt')) "jest licencje\LGPL-3.0-only.txt (licencja wskazana w metadanych PySide6/Qt)"
    $listaZaleznosci = Join-Path $katalogLicencji 'zaleznosci.txt'
    Wymagaj (Test-Path $listaZaleznosci) "jest licencje\zaleznosci.txt zebrane przy budowie"
    $tekstZaleznosci = [System.IO.File]::ReadAllText($listaZaleznosci, [System.Text.Encoding]::UTF8)
    foreach ($nazwa in 'PySide6[-_]Essentials', 'shiboken6', 'cryptography', 'lxml', 'reportlab') {
        Wymagaj ($tekstZaleznosci -match "(?im)^$nazwa\s*`$") "licencje\zaleznosci.txt opisuje $nazwa"
    }
    foreach ($nazwa in 'pyinstaller', 'pytest', 'mypy') {
        Wymagaj (-not ($tekstZaleznosci -match "(?im)^$nazwa\s*`$")) "licencje\zaleznosci.txt nie opisuje $nazwa (nie ma go w programie)"
    }
    Wymagaj (-not (Test-Path (Join-Path $katalogDanych 'config.przyklad.toml'))) "config.przyklad.toml nie leży w katalogu danych (katalog nowego podmiotu ma być pusty)"
    Wymagaj (Test-Path $skrotPulpit) "jest skrót na pulpicie"
    Wymagaj (Test-Path $skrotStart) "jest skrót w menu Start"
    Wymagaj (Test-Path $kluczOdinstalowania) "jest wpis odinstalowania w HKCU"
}

switch ($Krok) {
    'instaluj' {
        Wymagaj (-not (Test-Path $katalogProgramu)) "katalog programu nie istnieje przed instalacją"
        Wymagaj ($null -eq $wartoscZmiennejPrzedInstalacja) "zmiennej $ZmiennaConfig nie ma w HKCU przed instalacją"
        Uruchom-Instalator $Instalator 'instalacja.log'
        Sprawdz-Pliki
        $wartoscZmiennej = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')
        Wymagaj ($wartoscZmiennej -eq $plikConfig) "instalator ustawił $ZmiennaConfig w HKCU na '$plikConfig' (jest '$wartoscZmiennej')"
    }

    'dymny' {
        $cli = Join-Path $katalogProgramu "$NazwaCli.exe"

        $pomoc = & $cli --help 2>&1 | Out-String
        Wymagaj ($LASTEXITCODE -eq 0) "$NazwaCli.exe --help kończy się kodem 0 (jest $LASTEXITCODE)"
        Wymagaj ($pomoc -match 'usage: eliczydlo') "pomoc CLI zaczyna się od 'usage: eliczydlo'"

        # Start bez configu: zmienna z instalatora wskazuje config.toml, którego
        # jeszcze nie ma. Log ma powstać obok tego miejsca (w katalogu ze
        # zmiennej), nie w katalogu tymczasowym, i zawierać KonfiguracjaError.
        $wartoscZmiennej = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')
        Wymagaj ($wartoscZmiennej -eq $plikConfig) "zmienna $ZmiennaConfig z instalatora wskazuje '$plikConfig' (jest '$wartoscZmiennej')"
        Wymagaj (-not (Test-Path $plikConfig)) "pod ścieżką ze zmiennej nie ma jeszcze configu"
        $tempBezConfigu = Join-Path $env:RUNNER_TEMP 'bez-configu-temp'
        Remove-Item -Recurse -Force $tempBezConfigu -ErrorAction SilentlyContinue
        $wynik = Uruchom-Okno $wartoscZmiennej 'offscreen' $tempBezConfigu $katalogLogow
        Wymagaj $wynik.Zyje "okno bez configu (ekran awaryjny) żyje po $SekundyOkna s (kod wyjścia: $($wynik.KodWyjscia))"
        $dziennik = Odczytaj-Dziennik $katalogLogow
        Wymagaj ($null -ne $dziennik) "gui.log powstał w katalogu wyznaczonym zmienną ($katalogLogow)"
        Wymagaj ($dziennik.Tresc -match 'KonfiguracjaError') "gui.log ma rozpoznany KonfiguracjaError"
        $wTemp = Get-ChildItem -Path $tempBezConfigu -Recurse -Filter 'gui.log' -ErrorAction SilentlyContinue
        Wymagaj ($null -eq $wTemp) "w katalogu tymczasowym nie ma gui.log"
        Wymagaj (Test-Path (Join-Path $katalogDanych 'dane\logi\gui.log')) "gui.log leży w dane\logi obok miejsca configu"

        # Podmiot testowy tą samą drogą co u użytkownika (`podmiot zaloz`) w
        # katalogu ze zmiennej: dane\logi po starcie bez configu nie blokują
        # założenia. To też dowodzi, że migracje SQL i szablon configu są w
        # programie spakowanym. Rejestr podmiotów poza katalogiem danych (katalog nowego
        # podmiotu musi być pusty).
        $env:ELICZYDLO_REJESTR = Join-Path $env:RUNNER_TEMP 'podmioty.toml'
        $zalozenie = & $cli podmiot zaloz --katalog $katalogFirmy --nip $nipTestowy `
            --nazwa 'Firma Testowa' --data-rozpoczecia 2026-01-01 --forma jdg 2>&1 | Out-String
        Write-Host $zalozenie
        Wymagaj ($LASTEXITCODE -eq 0) "podmiot zaloz kończy się kodem 0 (jest $LASTEXITCODE)"
        Wymagaj (Test-Path $plikConfig) "powstał config.toml pod ścieżką ze zmiennej"
        Wymagaj (Test-Path (Join-Path $katalogFirmy 'dane\eliczydlo.db')) "powstała baza testowego podmiotu"
        Remove-Item Env:ELICZYDLO_REJESTR

        # Okno na tym configu, wtyczka offscreen: żyje co najmniej $SekundyOkna
        # sekund, a w nowym gui.log jest wpis o pokazaniu okna i nie ma CRITICAL (log ze startu bez
        # configu, skopiowany do dzienników, usunięty, żeby go nie mieszać).
        Get-ChildItem -Path $katalogLogow -Filter 'gui.log*' | Remove-Item -Force
        $wynik = Uruchom-Okno $wartoscZmiennej 'offscreen' $null $katalogLogow
        Wymagaj $wynik.Zyje "okno (offscreen) na configu ze zmiennej żyje po $SekundyOkna s (kod wyjścia: $($wynik.KodWyjscia))"
        $dziennik = Odczytaj-Dziennik $katalogLogow
        Wymagaj ($null -ne $dziennik) "okno założyło gui.log obok configu"
        Wymagaj ($dziennik.Tresc -notmatch 'CRITICAL') "gui.log nie ma wpisu CRITICAL"
        Wymagaj ($dziennik.Tresc -match 'Okno główne pokazane') "gui.log ma wpis, że okno główne się pokazało (sam żywy proces to za mało)"
    }

    'nawierzch' {
        $stanPrzed = @{
            config = (Get-FileHash $plikConfig).Hash
            baza   = (Get-FileHash (Join-Path $katalogFirmy 'dane\eliczydlo.db')).Hash
        }
        Set-Content -Path (Join-Path $katalogFirmy 'znacznik.txt') -Value 'dane uzytkownika'
        $wersjaPrzed = (Get-ItemProperty $kluczOdinstalowania).DisplayVersion

        # Zmienna ustawiona przez użytkownika (inna ścieżka) nie może być
        # nadpisana przez instalator; po próbie wraca wartość z instalatora.
        $wartoscInstalatora = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')
        $wartoscUzytkownika = Join-Path $env:RUNNER_TEMP 'config-uzytkownika\config.toml'
        [Environment]::SetEnvironmentVariable($ZmiennaConfig, $wartoscUzytkownika, 'User')

        # Obca migracja w katalogu programu znika po instalacji na wierzch ([InstallDelete] w
        # instalator.iss). Zostawiona pozwalałaby starszemu programowi otworzyć nowszą bazę.
        $obcaMigracja = Join-Path $katalogProgramu '_internal\eliczydlo\core\migrations\9999_obca.sql'
        New-Item -ItemType Directory -Force -Path (Split-Path $obcaMigracja) | Out-Null
        Set-Content -Path $obcaMigracja -Value '-- obca migracja'

        Uruchom-Instalator $Instalator 'nawierzch.log'
        Wymagaj (-not (Test-Path $obcaMigracja)) "obca migracja zostaje po instalacji na wierzch: $obcaMigracja"

        Sprawdz-Pliki
        $wartoscPo = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')
        Wymagaj ($wartoscPo -eq $wartoscUzytkownika) "zmienna $ZmiennaConfig ustawiona przez użytkownika nie jest nadpisana (jest '$wartoscPo')"
        [Environment]::SetEnvironmentVariable($ZmiennaConfig, $wartoscInstalatora, 'User')
        $wersjaPo = (Get-ItemProperty $kluczOdinstalowania).DisplayVersion
        Wymagaj ($wersjaPo -eq $Wersja -and $wersjaPo -ne $wersjaPrzed) "wersja w programach zmieniła się z '$wersjaPrzed' na '$Wersja' (jest '$wersjaPo')"
        Wymagaj ((Get-FileHash $plikConfig).Hash -eq $stanPrzed.config) "config.toml bez zmian po instalacji na wierzch"
        Wymagaj ((Get-FileHash (Join-Path $katalogFirmy 'dane\eliczydlo.db')).Hash -eq $stanPrzed.baza) "baza bez zmian po instalacji na wierzch"
        Wymagaj (Test-Path (Join-Path $katalogFirmy 'znacznik.txt')) "plik użytkownika zostaje po instalacji na wierzch"

        $pomoc = & (Join-Path $katalogProgramu "$NazwaCli.exe") --help 2>&1 | Out-String
        Wymagaj ($LASTEXITCODE -eq 0) "po instalacji na wierzch $NazwaCli.exe --help kończy się kodem 0"
    }

    'odinstaluj' {
        $deinstalator = Join-Path $katalogProgramu 'unins000.exe'
        Wymagaj (Test-Path $deinstalator) "jest unins000.exe"
        $proces = Start-Process -FilePath $deinstalator -Wait -PassThru -ArgumentList @(
            '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$(Join-Path $katalogDziennikow 'odinstalowanie.log')`""
        )
        Wymagaj ($proces.ExitCode -eq 0) "odinstalowanie kończy się kodem 0 (jest $($proces.ExitCode))"
        # Deinstalator uruchamia kopię z katalogu tymczasowego i kończy się
        # wcześniej, więc na zniknięcie katalogu trzeba poczekać.
        $koniec = (Get-Date).AddSeconds(90)
        while ((Test-Path $katalogProgramu) -and (Get-Date) -lt $koniec) { Start-Sleep -Seconds 2 }
        Wymagaj (-not (Test-Path $katalogProgramu)) "katalogu programu nie ma po odinstalowaniu"
        Wymagaj (-not (Test-Path $kluczOdinstalowania)) "wpisu odinstalowania w HKCU nie ma"
        Wymagaj (-not (Test-Path $skrotPulpit)) "skrótu na pulpicie nie ma"
        Wymagaj (-not (Test-Path $skrotStart)) "skrótu w menu Start nie ma"
        Wymagaj (Test-Path $katalogDanych) "katalog danych istnieje po odinstalowaniu"
        Wymagaj (Test-Path $plikConfig) "config.toml zostaje po odinstalowaniu"
        # Wybór: zmienna zostaje, bo config i dane, na które wskazuje, też
        # zostają; ponowna instalacja zastaje je i działa dalej.
        $wartoscZmiennej = [Environment]::GetEnvironmentVariable($ZmiennaConfig, 'User')
        Wymagaj ($wartoscZmiennej -eq $plikConfig) "zmienna $ZmiennaConfig zostaje po odinstalowaniu (jest '$wartoscZmiennej')"
        [Environment]::SetEnvironmentVariable($ZmiennaConfig, $null, 'User')
        Wymagaj (Test-Path (Join-Path $katalogFirmy 'dane\eliczydlo.db')) "baza zostaje po odinstalowaniu"
    }
}
