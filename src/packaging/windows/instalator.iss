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
;   PlikOkna         nazwa pliku wykonywalnego wyboru programu z rozszerzeniem
;   PlikCli          nazwa pliku wykonywalnego CLI z rozszerzeniem (`strona-lokalna`
;                    zamyka działającą stronę przed aktualizacją)
;   KatalogDist      katalog wyjściowy PyInstallera (zawartość trafia do {app})
;   KatalogSprawdz   katalog z jednoplikowym sprawdz-firmy.exe (wypakowuje się do {tmp} w PrepareToInstall)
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
;
; WebView2 i .NET: instalator dociąga WebView2 bootstrapperem dołączonym do
; instalatora (`webview2\MicrosoftEdgeWebview2Setup.exe`, podpis sprawdza
; workflow). Brak WebView2 albo .NET, także bez sieci, nie przerywa instalacji:
; wtedy w %APPDATA%\eliczydlo\okno.toml zapisuje się tryb przeglądarki.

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
#ifndef PlikCli
  #error Brak /DPlikCli=...
#endif
#ifndef KatalogDist
  #error Brak /DKatalogDist=...
#endif
#ifndef KatalogSprawdz
  #error Brak /DKatalogSprawdz=... (katalog z sprawdz-firmy.exe)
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

; Bootstrapper WebView2 z podpisem Microsoft Corporation; uruchamiany tylko przy braku WebView2.
Source: "{#SourcePath}webview2\MicrosoftEdgeWebview2Setup.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall

; Sprawdzenie firm przed instalacją: exe nie trafia do {app}, tylko do {tmp} przez ExtractTemporaryFile w SprawdzFirmy.
Source: "{#KatalogSprawdz}\sprawdz-firmy.exe"; DestDir: "{tmp}"; Flags: dontcopy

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
; „eLiczydło” bez zmian: wybór programu, który dla starej firmy otwiera dotychczasowe okno.
Name: "{autoprograms}\{#NazwaAplikacji}"; Filename: "{app}\{#PlikOkna}"
Name: "{autodesktop}\{#NazwaAplikacji}"; Filename: "{app}\{#PlikOkna}"
; Nowe księgi i tryb przeglądarki: nazwa skrótu bez dwukropka, bo Windows nie dopuszcza go w nazwie pliku.
Name: "{autoprograms}\{#NazwaAplikacji} - nowe księgi"; Filename: "{app}\{#PlikOkna}"; Parameters: "--nowe-ksiegi"
Name: "{autoprograms}\{#NazwaAplikacji} w przeglądarce"; Filename: "{app}\{#PlikOkna}"; Parameters: "--przegladarka"

[Code]
const
  KluczWebView2 = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WymaganeDotNet = 394802;
  NieWersja = '0.0.0.0';

function WebView2Jest(): Boolean;
var
  Wersja: String;
begin
  Result := False;
  if RegQueryStringValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\' + KluczWebView2, 'pv', Wersja) then
    Result := (Wersja <> '') and (Wersja <> NieWersja);
  if (not Result) and RegQueryStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\EdgeUpdate\Clients\' + KluczWebView2, 'pv', Wersja) then
    Result := (Wersja <> '') and (Wersja <> NieWersja);
end;

function DotNetJest(): Boolean;
var
  Wydanie: Cardinal;
begin
  Result := RegQueryDWordValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full', 'Release', Wydanie) and (Wydanie >= WymaganeDotNet);
end;

procedure ZapiszTrybPrzegladarki();
var
  Katalog, Plik: String;
begin
  // Plik istniejący zostaje: użytkownik mógł już wybrać widok sam.
  Katalog := ExpandConstant('{userappdata}\eliczydlo');
  Plik := Katalog + '\okno.toml';
  if not FileExists(Plik) then
  begin
    ForceDirectories(Katalog);
    SaveStringToFile(Plik, '[okno]' + #13#10 + 'tryb = "lokalny"' + #13#10 + 'widok = "przegladarka"' + #13#10, False);
  end;
end;

function SprawdzFirmy(): String;
// Odmowa przy starym pliku: firma, która nadal prowadzi się w starym programie, zatrzymuje instalację przed czymkolwiek.
// Sprawdzenie tylko czyta pliki, więc przy odmowie nic nie zostaje zmienione.
var
  Exe, Raport, Parametry: String;
  Tresc: AnsiString;
  Kod: Integer;
begin
  Result := '';
  ExtractTemporaryFile('sprawdz-firmy.exe');
  Exe := ExpandConstant('{tmp}\sprawdz-firmy.exe');
  Raport := ExpandConstant('{tmp}\sprawdz-firmy.txt');
  Parametry := '--rejestr "' + ExpandConstant('{userappdata}\eliczydlo\podmioty.toml') + '" --okno "' + ExpandConstant('{userappdata}\eliczydlo\okno.toml') + '" --raport "' + Raport + '"';
  Kod := 0;
  if not Exec(Exe, Parametry, '', SW_HIDE, ewWaitUntilTerminated, Kod) then
    Result := 'Nie udało się sprawdzić firm eLiczydła. Nic nie zostało zmienione.'
  else if Kod <> 0 then
  begin
    // Raport jest w kodowaniu ANSI (cp1250), bo LoadStringFromFile czyta bajty bez dekodowania.
    if not LoadStringFromFile(Raport, Tresc) then
      Tresc := 'Sprawdzenie firm zakończyło się kodem ' + IntToStr(Kod) + '. Nic nie zostało zmienione.';
    // Dziennik instalacji ma powód odmowy także wtedy, gdy nikt nie czyta okna.
    Log('sprawdz-firmy kod ' + IntToStr(Kod) + ': ' + Tresc);
    // Tryb cichy nie pokazuje okna, więc instalator kończy się kodem sprawdzenia, różnym od 0.
    if WizardSilent() then
      ExitProcess(Kod);
    Result := Tresc;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Kod: Integer;
begin
  Result := SprawdzFirmy();
  if Result <> '' then
    Exit;
  // Działająca strona lokalna trzyma pliki bazy; bez jej zamknięcia podmiana plików byłaby niebezpieczna.
  if FileExists(ExpandConstant('{localappdata}\eliczydlo-okno\strona.json')) then
  begin
    Kod := 0;
    if not Exec(ExpandConstant('{app}\{#PlikCli}'), 'strona-lokalna --zakoncz-dzialajaca --czekaj 120', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Kod) then
      Result := 'Nie udało się zamknąć działającej strony eLiczydła. Zamknij program i uruchom instalator ponownie. Nic nie zostało zmienione.'
    else if Kod <> 0 then
      Result := 'Działającej strony eLiczydła nie udało się zamknąć (kod ' + IntToStr(Kod) + '). Zamknij program i uruchom instalator ponownie. Nic nie zostało zmienione.';
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Kod: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    // Brak WebView2 albo .NET nie przerywa instalacji: bez sieci zostaje tryb przeglądarki.
    if not WebView2Jest() then
    begin
      Kod := 0;
      Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, Kod);
    end;
    if (not WebView2Jest()) or (not DotNetJest()) then
      ZapiszTrybPrzegladarki();
  end;
end;
