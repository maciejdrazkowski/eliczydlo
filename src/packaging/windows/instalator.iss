; Instalator Inno Setup: instalacja dla jednego użytkownika, bez uprawnień
; administratora (PrivilegesRequired=lowest), program w
; %LOCALAPPDATA%\Programs\<NazwaAplikacji>.
;
; Wszystkie nazwy przychodzą z zewnątrz jako /D wiersza poleceń iscc, więc
; ten sam skrypt buduje instalator każdej wersji programu, a różne AppId
; pozwalają dwóm wersjom stać obok siebie:
;   NazwaAplikacji   nazwa pokazywana w menu Start, na pulpicie i w programach
;   AppId            GUID bez nawiasów klamrowych; ten sam w każdej wersji,
;                    dzięki czemu nowy instalator nadpisuje stary
;   Wydawca          nazwa wydawcy w programach zainstalowanych
;   Wersja           wersja programu (AppVersion)
;   NazwaPliku       początek nazwy pliku instalatora (bez polskich liter)
;   PlikOkna         nazwa pliku wykonywalnego okna z rozszerzeniem
;   KatalogDist      katalog wyjściowy PyInstallera (zawartość trafia do {app})
;   KatalogWyjscia   gdzie zapisać instalator
;   ZmiennaConfig    nazwa zmiennej środowiskowej ze ścieżką configu; workflow
;                    bierze ją z `core.config.ZMIENNA_SRODOWISKOWA_CONFIG`, więc
;                    kod i instalator mają jedno źródło nazwy
;   Kompresja        opcjonalnie; domyślnie lzma2/max
;
; Odinstalowanie usuwa tylko {app}. Config, dane i kopie leżą poza nim i nie
; mają wpisów w [UninstallDelete].
;
; Zmienna użytkownika (HKCU) wskazuje config w
; %LOCALAPPDATA%\<NazwaAplikacji>\config.toml. Instalator ustawia ją tylko
; wtedy, gdy zmiennej nie ma (createvalueifdoesntexist): wartość użytkownika
; zostaje przy instalacji i aktualizacji. Odinstalowanie jej nie usuwa, bo
; config i dane, na które wskazuje, też zostają.

#ifndef NazwaAplikacji
  #error Brak /DNazwaAplikacji=...
#endif
#ifndef AppId
  #error Brak /DAppId=... (GUID bez nawiasów klamrowych)
#endif
#ifndef Wydawca
  #error Brak /DWydawca=...
#endif
#ifndef Wersja
  #error Brak /DWersja=...
#endif
#ifndef NazwaPliku
  #error Brak /DNazwaPliku=...
#endif
#ifndef PlikOkna
  #error Brak /DPlikOkna=...
#endif
#ifndef KatalogDist
  #error Brak /DKatalogDist=...
#endif
#ifndef KatalogWyjscia
  #error Brak /DKatalogWyjscia=...
#endif
#ifndef ZmiennaConfig
  #error Brak /DZmiennaConfig=... (nazwa zmiennej ze ścieżką configu)
#endif
#ifndef Kompresja
  #define Kompresja "lzma2/max"
#endif

[Setup]
AppId={{{#AppId}}
AppName={#NazwaAplikacji}
AppVersion={#Wersja}
AppPublisher={#Wydawca}
DefaultDirName={autopf}\{#NazwaAplikacji}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Compression={#Kompresja}
SolidCompression=yes
OutputDir={#KatalogWyjscia}
OutputBaseFilename={#NazwaPliku}-{#Wersja}-instalator
UninstallDisplayIcon={app}\{#PlikOkna}
WizardStyle=modern
; Strona z licencją programu (MIT) przed instalacją; plik z BOM UTF-8, bo
; Inno Setup bez BOM czyta tekst jako ANSI.
LicenseFile={#SourcePath}licencje\LICENSE.txt
; Działające okno programu jest zamykane przez Restart Manager przed
; podmianą plików; po aktualizacji nie jest uruchamiane ponownie.
CloseApplications=yes
RestartApplications=no
; Zmiana zmiennej środowiskowej w HKCU jest rozgłaszana do działających procesów.
ChangesEnvironment=yes

[Languages]
Name: "polish"; MessagesFile: "compiler:Languages\Polish.isl"

[Files]
Source: "{#KatalogDist}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

; Licencja programu i tekst licencji wskazanej w metadanych PySide6/Qt obok
; licencji zależności zebranych przy budowie (`licencje\zaleznosci.txt` leży
; w katalogu dist, więc dochodzi z wiersza wyżej).
Source: "{#SourcePath}licencje\*"; DestDir: "{app}\licencje"; Flags: ignoreversion recursesubdirs createallsubdirs

; Przykład configu obok programu, nie w katalogu danych: katalog nowego
; podmiotu musi być pusty. Nie jest wczytywany przez program.
Source: "{#SourcePath}config.przyklad.toml"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; Instalacja na wierzch poprzedniej albo nowszej wersji nie może zostawić w {app}\_internal
; plików tej, którą zastępuje. Zostawione migracje SQL (eliczydlo\core\migrations) zmieniają
; wynik sprawdzenia `zapewnij_baze_nie_wyprzedzila_programu`: starszy program uznałby bazę za
; znaną i zapisał do schematu, którego nie rozumie. Dane, config i kopie leżą poza {app},
; więc ten krok nie dotyka danych użytkownika.
Type: filesandordirs; Name: "{app}\_internal"

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: string; ValueName: "{#ZmiennaConfig}"; ValueData: "{localappdata}\{#NazwaAplikacji}\config.toml"; Flags: createvalueifdoesntexist

[Icons]
Name: "{autoprograms}\{#NazwaAplikacji}"; Filename: "{app}\{#PlikOkna}"
Name: "{autodesktop}\{#NazwaAplikacji}"; Filename: "{app}\{#PlikOkna}"
