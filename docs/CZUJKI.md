# Czujki

## Czujki źródeł zewnętrznych

O zmianach u źródła powiadamiają trzy workflow w `.github/workflows/`: dwa pierwsze opisują
zgłoszenia etykietą `wzory-mf`, trzeci etykietą `przepisy`:

- `czujka-wzory.yml`: w poniedziałki (04:37 UTC) i na żądanie. Porównuje każdy plik `*.xsd` z katalogów
  schematów programu (`core/schematy_xsd`, dopóki istnieje, i `moduly/*/schematy`; lista katalogów to `katalogi`
  w `src/scripts/sprawdz_wzory.py`), poza `xmldsig-core-schema.xsd` (lista `BEZ_ADRESU` w `src/scripts/sprawdz_wzory.py`),
  z oficjalnym adresem (adres wychodzi z `targetNamespace` albo z tablic źródeł w
  `src/scripts/sprawdz_wzory.py`) i czyta indeksy nowych wariantów: identyfikatory CRD rodziny
  JPK_V7M i JPK_V7K na stronie KAS „Struktury JPK”, załączniki XSD na stronie „Struktury JPK
  w podatkach dochodowych”, katalogi schematów FA i UPO w `CIRFMF/ksef-api` oraz wersje
  specyfikacji KEDU na BIP ZUS. Ten sam bieg sprawdza licencje czcionek w kole (patrz niżej).
- `czujka-ksef-openapi.yml`: codziennie (05:23 UTC) i na żądanie. Porównuje część strukturalną
  dokumentu OpenAPI obu środowisk KSeF (test i produkcyjne) ze skrótami zapisanymi w
  `src/scripts/ksef_openapi_skroty.json`; proza w pozycjach dokumentacyjnych (`description`,
  `summary`, `example`) i numer buildu nie wchodzą do skrótu. Te same napisy wewnątrz map
  `properties` są nazwami pól schematu (wiele schematów KSeF ma pole o nazwie `description`) i
  wchodzą do skrótu razem z `required`, `enum`, `pattern`, `nullable` i innymi ograniczeniami,
  więc zgłoszenie znaczy zmianę kontraktu: ścieżki, operacje, schematy i granice ich pól.
- `czujka-przepisy.yml`: dwa razy w tygodniu (poniedziałek i czwartek 04:52 UTC) i na żądanie. Czyta
  rejestr zmian i wyszukiwarkę ELI Sejmu (nowelizacje aktów bazowych, teksty jednolite, frazy
  tytułów z `FRAZY_TYTULOW` (m.in. kwota składki zdrowotnej, minimalne wynagrodzenie, odsetki za zwłokę i ich stawka,
  ustawa budżetowa i prowizorium, odsetki handlowe, przeciętne wynagrodzenie GUS, kwota ograniczenia
  podstawy składek, wpłaty na IKZE, zwolnienia z prowadzenia ksiąg programem, stawki VAT),
  kanały RSS GUS i ZUS oraz wydania API KSeF; wszystko zamknięte w oknie dziewięciu dni wstecz,
  a braki wartości w rejestrze reguł programu zgłasza z datą, od której brak trwa,
  a zmiany ELI czytane strona po stronie do końca. Osobno czujka zgłasza certyfikat MF do szyfrowania JPK od 60 dni przed końcem jego ważności (`DNI_ZAPASU_CERTYFIKATU_MF`). Listy aktów bazowych i fraz trzyma
  `src/scripts/sprawdz_przepisy.py`; po obejrzeniu nowego aktu dopisuje się identyfikator ELI do
  `znane` frazy w tym skrypcie, podobnie jak identyfikatory CRD wyżej. Wydania KSeF i pozycje RSS
  wychodzą z okna same, więc nie mają list w kodzie.
  Zgłoszenie aktu bazowego powstaje tylko z nowego odnośnika: aktu zmieniającego, tekstu jednolitego
  albo aktu wykonawczego (`Podstawa prawna`), którego nie ma w `src/scripts/przepisy_odnosniki.json`.
  Treść niesie akt z ELI, datę ogłoszenia i wejścia w życie tego aktu oraz klucze rejestru z podstawą
  w tym akcie; datę aktu bazowego zgłoszenie podpisuje jako datę tego aktu, nie zmiany. Zmiana samych
  metadanych aktu bazowego to wpis w logu. Plik odnośników zapisuje człowiek po obejrzeniu zgłoszeń:
  `python3 src/scripts/sprawdz_przepisy.py --zapisz-odnosniki ELI ...`, podając ELI obejrzanych zgłoszeń (np. `DU/2026/1713`),
  tak jak skróty brzmienia. Bez podanego ELI polecenie odmawia, gdy w odnośnikach są nowe, i plik zostaje bez zmian;
  odnośnik zapisany bez obejrzenia wyciszyłby zgłoszenie na zawsze. Akt bazowy, którego jeszcze nie ma
  w pliku, dostaje wpis ze wszystkimi swoimi odnośnikami bez podawania ich, o ile plik się wczytał;
  brakujący albo zepsuty plik nie daje takiej inicjacji.

Zgłoszenie znaczy zmianę wzoru albo API po stronie MF lub ZUS, nie błąd programu. Czujka niczego
sama nie pobiera do repozytorium i nie zmienia programu; błąd sieci to ostrzeżenie w logu biegu,
nie zgłoszenie. Ostrzeżenie podnosi kod wyjścia skryptu do 1, więc bieg z ostrzeżeniem jest
czerwony: zielony bieg znaczy, że wszystkie źródła zostały sprawdzone. Dlatego bieg, w którym
któreś źródło jest chwilowo niedostępne, jest czerwony i tak ma być: ślepa czujka nie może
wyglądać na sprawdzoną. Zgłoszenia zmian utworzone przed ostrzeżeniem zostają, a po ustąpieniu
usterki następny bieg jest zielony bez ponawiania niczego.

Co zrobić po zgłoszeniu:

1. Pobrać plik ze źródła podanego w treści zgłoszenia i porównać z kopią wskazaną w zgłoszeniu
   (linia „Plik do zmiany”, ścieżka od korzenia repozytorium).
2. Zmienić kopię schematu i generator, jeśli zmiana dotyczy pól, które program wypełnia, i
   uruchomić testy walidacji XSD (`src/tests/test_core_xsd_realne.py`,
   `src/tests/test_core_xsd_offline.py`) oraz testy zmienionych modułów.
3. Dla zgłoszenia OpenAPI: po dostosowaniu programu zapisać nowe skróty
   (`python3 src/scripts/sprawdz_ksef_openapi.py --zapisz-skroty`) i zacommitować je razem ze
   zmianą programu; dopiero zamknięcie zgłoszenia ucisza czujkę, bo do tego czasu nie zakłada ona
   duplikatu.
4. Dopisać nowy identyfikator albo nazwę załącznika do tablic znanych w
   `src/scripts/sprawdz_wzory.py` (`ZNANE_ID_CRD_JPK_VAT`, `ZNANE_XSD_JPK_PD`,
   `ZNANE_SCHEMATY_FA`, `ZNANE_SCHEMATY_UPO`, `ZNANA_WERSJA_KEDU`).

## Licencje czcionek

Czujka wzorów sprawdza każdy katalog pod `src/eliczydlo`, w którym leży plik `.ttf`, `.otf` albo `.woff2`.
Taki katalog musi mieć plik `LICENSE*` z tekstem „SIL OPEN FONT LICENSE Version 1.1”. Czcionka i ten plik
muszą pasować do wzorca w `[tool.setuptools.package-data]` w `src/pyproject.toml`, bo tylko wtedy trafiają do koła.
Brak licencji albo wzorca to ostrzeżenie w logu biegu, więc bieg jest czerwony do czasu poprawy.
