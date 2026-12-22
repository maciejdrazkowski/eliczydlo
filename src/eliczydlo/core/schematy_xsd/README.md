# Schemy XSD — źródła i daty pobrania

 Pobranie i zapisanie aktualnych schem z datą i źródłem:
zmiana schem w trakcie roku. Sześć schematów z tej tabeli (FA(3), UPO, JPK_V7M, JPK_V7K, JPK_PKPiR i JPK_ST, te same co w teście) **skompilowały się bez błędu** przez
`xmlschema.XMLSchema(...)` w dniu pobrania (test: `src/tests/test_core_xsd_realne.py`,
uruchamiane ręcznie — patrz uwaga na końcu).

| Plik | Struktura / wariant | Obowiązuje od | Pobrano | Źródło |
|---|---|---|---|---|
| `schemat_FA(3)_v1-0E.xsd` | FA(3) v1-0E, faktura ustrukturyzowana KSeF 2.0 | 01.02.2026 | 25.08.2026 | [`CIRFMF/ksef-api`](https://github.com/CIRFMF/ksef-api/blob/main/faktury/schemy/FA/schemat_FA(3)_v1-0E.xsd) (raw.githubusercontent.com), zwierciadło oficjalnej publikacji z `ksef.podatki.gov.pl` |
| `upo-v4-3.xsd` | UPO KSeF v4-3 (Urzędowe Poświadczenie Odbioru faktury) | — | 25.08.2026 | [`CIRFMF/ksef-api`](https://github.com/CIRFMF/ksef-api/blob/main/faktury/upo/schemy/upo-v4-3.xsd) |
| `JPK_V7M(3)_schemat.xsd` | JPK_V7M(3), `kodSystemowy="JPK_V7M (3)"`, `wersjaSchemy="1-0E"` | 01.02.2026 (najwcześniejszy dopuszczalny okres: 2026-02) | 25.08.2026 | `crd.gov.pl/wzor/2025/12/19/14090/schemat.xsd` — Centralne Repozytorium Wzorów Dokumentów Elektronicznych (CRWDE), publikacja 19.12.2025; strona źródłowa: [podatki.gov.pl → JPK_VAT z deklaracją → pliki do pobrania](https://www.podatki.gov.pl/podatki-firmowe/jednolity-plik-kontrolny/jpk_vat-z-deklaracja/pliki-do-pobrania) |
| `JPK_V7K(3)_schemat.xsd` | JPK_V7K(3), `kodSystemowy="JPK_V7K (3)"`, `wersjaSchemy="1-0E"` (kwartalna deklaracja VAT) | 01.02.2026 (najwcześniejszy okres: 2026-02) | 07.12.2026 (dodany do repo) | `crd.gov.pl/wzor/2025/12/19/14089/schemat.xsd` — CRWDE, publikacja 19.12.2025; SHA-256 `3e7b70f30debf7ffe35127ac694b465004a45c0786b3267a92d91c7c29595d34`. Importy jak w V7M (graf zależności poniżej). |
| `JPK_PKPiR(3).xsd` | JPK_PKPiR(3) v1-0 | 01.01.2026 | 25.08.2026 | [gov.pl/attachment/70b78fa0-9183-400d-a967-eeacdcb87e57](https://www.gov.pl/attachment/70b78fa0-9183-400d-a967-eeacdcb87e57) — strona źródłowa: [gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych](https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych) |
| `Schemat_JPK_KR_PD_1_1.xsd` | JPK_KR_PD(1) v1-1, `kodSystemowy="JPK_KR_PD (1)"`, `wersjaSchemy="1-1"`; importuje `StrukturyDanych_v10-0E.xsd` i `KodyUrzedowSkarbowych_v8-0E.xsd` z tego katalogu | wg harmonogramu MF (strona kas, wersja 12.0 z 04.08.2026); broszura JPK_KR_PD(1) od 01.07.2026 | 07.12.2026 | [gov.pl/attachment/4ec8f106-032c-42f2-9fb5-15b5ec5ca670](https://www.gov.pl/attachment/4ec8f106-032c-42f2-9fb5-15b5ec5ca670) (sha256 `251bab822af09d638225068538dcd64c0b3b56c11a13a0c7cda0f709e0d5063a`) — strona źródłowa: [gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych](https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych) |
| `JPK_ST(1)_v1-2.xsd` | JPK_ST(1) v1-2, `kodSystemowy="JPK_ST (1)"`, `wersjaSchemy="1-2"` | 01.01.2026 | 27.08.2026 | [gov.pl/attachment/aa2ea22c-afdf-42bb-a607-8907afd321a6](https://www.gov.pl/attachment/aa2ea22c-afdf-42bb-a607-8907afd321a6) — strona źródłowa: [gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych](https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych) |
| `JPK_EWP(4)_schemat.xsd` | JPK_EWP(4) 1-0, `kodSystemowy="JPK_EWP (4)"`, `wersjaSchemy="1-0"`, `TCelZlozenia` 0/1/2 | 01.01.2026 | 07.12.2026 | [gov.pl/attachment/67b55c59-e05c-42f0-be4c-28afcca460b6](https://www.gov.pl/attachment/67b55c59-e05c-42f0-be4c-28afcca460b6) (SHA-256 `0061478a2af63894bf2ea6293eaf6ebd3da18a26ab43076899a20d3c3f32a79b`, zgodny z plikiem w repo) |
| `PIT_11(29)_Z_v4-0E.xsd` | PIT-11(29) wzór 29, `kodSystemowy="PIT-11 (29)"`, `wersjaSchemy="4-0E"`, `targetNamespace` `.../wzor/2024/10/15/13535/`; informacja płatnika o dochodach z zatrudnienia i zleceń (`Rok` od 2024) | `Rok` przyjmuje od 2024 (faseta `minInclusive`); zgodność z wzorem obowiązującym na konkretny rok NIEpotwierdzona (ELI zablokowane z netcup) | 09.12.2026 | [`crd.gov.pl/wzor/2024/10/15/13535/schemat.xsd`](http://crd.gov.pl/wzor/2024/10/15/13535/schemat.xsd) |
| `StrukturyDanych_v13-0E.xsd` | DefinicjeTypy, typy `etd:` (kwoty `TKwota2Nieujemna` i `TKwotaCNieujemna`, `TNrPESEL_Ex`, `TNrNIP_Ex`, adresy) | ta sama | 09.12.2026 | `crd.gov.pl/xml/schematy/dziedzinowe/mf/2024/07/08/eD/DefinicjeTypy/StrukturyDanych_v13-0E.xsd`; import z PIT-11(29) |
| `KodyKrajow_v13-0E.xsd` | KodyKrajow, `kk:TKodKraju` | ta sama | 09.12.2026 | `crd.gov.pl/xml/schematy/dziedzinowe/mf/2023/09/06/eD/KodyKrajow/KodyKrajow_v13-0E.xsd`; import z PIT-11(29) |
| `KodyUrzedowSkarbowychExWUS_v8-0E.xsd` | KodyUrzedowSkarbowychExWUS, `kusex:TKodUS1` (kod urzędu w nagłówku PIT-11) | ta sama | 09.12.2026 | `crd.gov.pl/xml/schematy/dziedzinowe/mf/2021/12/23/eD/KodyUrzedowSkarbowychExWUS/KodyUrzedowSkarbowychExWUS_v8-0E.xsd`; import z PIT-11(29) |
| `ORD-ZU(3)_v11-0E.xsd` | ORD-ZU(3), import wymagany przez schemat PIT-11(29) | ta sama | 09.12.2026 | `crd.gov.pl/xml/schematy/dziedzinowe/mf/2024/07/08/eD/ORDZU/ORD-ZU(3)_v11-0E.xsd`; import z PIT-11(29) |
| `PIT-R(22)_Z_v1-0E.xsd` | PIT-R(22), załącznik przestrzeni `zr:`, import wymagany przez schemat PIT-11(29) | ta sama | 09.12.2026 | `crd.gov.pl/xml/schematy/dziedzinowe/mf/2024/10/08/eD/PITR/PIT-R(22)_Z_v1-0E.xsd`; import z PIT-11(29) |

SHA-256 plików wzoru 29 (pobrane 09.12.2026 z adresów w tabeli; `KodyUrzedowSkarbowychExWUS_v8-0E.xsd` był w repo wcześniej i jest bajt w bajt zgodny z źródłem):
- `PIT_11(29)_Z_v4-0E.xsd` `b8c6b1da3fa9960aecdb0aed676472dd42144bef2641cdd61ebbdc193268166f`
- `StrukturyDanych_v13-0E.xsd` `7c77730f3974a8a6fb8f5cefbd0e40bfd25810aa823d06d4c58b536a45912ec0`
- `KodyKrajow_v13-0E.xsd` `447efc6e1a84de71d433666c60635856b8e01f090e5eedb3410b1afe545f8117`
- `ORD-ZU(3)_v11-0E.xsd` `2d01d579960e80e82fc5c59053f2ff03800340473acb98616efab95c0e983cca`
- `PIT-R(22)_Z_v1-0E.xsd` `05a237a20dd7371eb56f38233ae01d295d9c2953c9e09c5b9c583e67dbbd2d04`
- `KodyUrzedowSkarbowychExWUS_v8-0E.xsd` `07a3d257cf82611fe6ffca36d016f3f5b0cc6ddebbf2986c06e1fac72935f6d3`

## Czujki źródeł zewnętrznych

O zmianach u źródła powiadamiają trzy workflow w `.github/workflows/`: dwa pierwsze opisują
zgłoszenia etykietą `wzory-mf`, trzeci etykietą `przepisy`:

- `czujka-wzory.yml`: w poniedziałki (04:37 UTC) i na żądanie. Porównuje każdy plik `*.xsd` z tego
  katalogu, poza `xmldsig-core-schema.xsd` (lista `BEZ_ADRESU` w `src/scripts/sprawdz_wzory.py`), z oficjalnym adresem (adres wychodzi z `targetNamespace` albo z tablic źródeł w
  `src/scripts/sprawdz_wzory.py`) i czyta indeksy nowych wariantów: identyfikatory CRD rodziny
  JPK_V7M i JPK_V7K na stronie KAS „Struktury JPK”, załączniki XSD na stronie „Struktury JPK
  w podatkach dochodowych”, katalogi schematów FA i UPO w `CIRFMF/ksef-api` oraz wersje
  specyfikacji KEDU na BIP ZUS.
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

1. Pobrać plik ze źródła podanego w treści zgłoszenia i porównać z kopią w tym katalogu.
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

## Ustalenie wariantu — zamyka pytanie otwarte

Pytanie otwarte "Bieżący wariant schemy JPK_V7M na 2026 (...) oraz wariant JPK_PKPiR" —
**ustalone**:

- **JPK_V7M(3)** wchodzi 01.02.2026 i zastępuje JPK_V7M(2). Najwcześniejszy dopuszczalny okres w
  wariancie (3) to 2026-02 — więc **pierwszy realny JPK_V7M tego programu ( po rejestracji
  VAT) musi używać wariantu (3)**, nie (2).
- **JPK_PKPiR ma dwie różne rodziny, łatwo je pomylić:**
  - `JPK_PKPIR(2)` z 2017 r. — stara struktura "na żądanie" (kontrola/czynności sprawdzające),
    strona `gov.pl/web/kas/struktury-jpk`. **Nie ta.**
  - `JPK_PKPiR(3)` v1-0, obowiązuje od 01.01.2026 r. — nowa struktura dla **obowiązkowego**
    elektronicznego prowadzenia ksiąg PIT wprowadzonego od 2026 r. (wraz z `JPK_EWP(4)` i
    `JPK_ST(1)`, strona `gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych`). **Ta jest
    właściwa dla ** (JPK_PKPiR za 2026, termin 30.04.2027) — pobrana powyżej.

### Brak nowszego wariantu JPK_PKPiR

Sprawdzono, czy MF wydał wariant JPK_PKPiR dostosowany do nowego 19-kolumnowego wzoru
KPIR (rozporządzenie MFiG z 06.09.2025, Dz.U. 2025 poz. 1299), który mógłby usuwać konflikt
K_5A/K_5B (wymagane bezwarunkowo, mimo że reguła 5-7 każe je zostawiać puste, gdy NIP
kontrahenta jest w kolumnie 5). Źródła (fetch bezpośredni):

- [`https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych`](https://www.gov.pl/web/kas/struktury-jpk-w-podatkach-dochodowych) —
  publikuje wyłącznie `JPK_PKPIR(3) v1-0`, XSD pod `/attachment/70b78fa0-9183-400d-a967-
  eeacdcb87e57` (ten sam plik/URL co w tabeli wyżej).
- [`https://www.podatki.gov.pl/jednolity-plik-kontrolny/jpk_pd/pliki-do-pobrania`](https://www.podatki.gov.pl/jednolity-plik-kontrolny/jpk_pd/pliki-do-pobrania) —
  ta sama wersja `JPK_PKPiR(3)`, brak wzmianki o wariancie (4) ani o aktualizacji związanej z
  Dz.U. 2025 poz. 1299.
- Wyszukiwanie po `crd.gov.pl` i ogólne (frazy: "JPK_PKPiR wariant 4", "aktualizacja schemy JPK
  PKPiR 2026") — brak wyniku wskazującego na nowszy wariant lub zapowiedź jego publikacji.

**Wynik: wariantu nowszego niż `JPK_PKPiR(3)` v1-0 (ten w repo) NIE MA.** Konflikt
K_5A/K_5B nie jest więc kwestią "poczekać na aktualizację
schemy" — schema, wobec której trzeba walidować, to ta w repo.

## JPK_ST(1) — ustalenie obowiązku

Siódma schema w tabeli wyżej doszła razem z generatorem `eliczydlo/jpk/st.py`. Zanim powstał, sprawdzono u źródła, czy ten podatnik w ogóle podlega
obowiązkowi — bo `JPK_ST` bywa opisywany jako struktura „na żądanie", co jest
prawdą dla starszych struktur JPK i nieprawdą dla tej.

Przepisy: art. 24a ust. 1e pkt 1 ustawy o PIT (t.j. Dz.U. 2026 poz. 592, brzmienie
od 1.07.2026 po Dz.U. 2026 poz. 779) i art. 66 ust. 1 ustawy zmieniającej
(Dz.U. 2021 poz. 2105, brzmienie po Dz.U. 2022 poz. 1265 i Dz.U. 2023 poz. 1059).

**Wynik:** przesyłanie ewidencji środków trwałych jest roczne. Plik składa się
**po zakończeniu roku podatkowego, w terminie do dnia upływu terminu złożenia zeznania**,
czyli razem z JPK_PKPiR (30 kwietnia roku następującego). Za który rok plik jest
obowiązkowy, mówi art. 66 ust. 1: od roku 2026 dla podatnika składającego JPK_V7M,
od roku 2027 dla pozostałych. Rok 2026 z JPK_V7M to termin 30.04.2027.

`ZnacznikST` rozstrzyga, którą z dwóch gałęzi schemy wypełnia plik: `1` to
wykaz dla ryczałtu (`EWP`), `2` to ewidencja dla PKPiR (`PKPIR`). Ten program
wypełnia wyłącznie `2` — patrz `jpk/st.py`.

Schema importuje dokładnie te same dwie schemy pomocnicze co `JPK_PKPiR(3)`
(`StrukturyDanych_v10-0E.xsd`, `KodyUrzedowSkarbowych_v8-0E.xsd`), które leżą
już w tym katalogu — nie trzeba pobierać niczego więcej, a
rezolucja offline działa od pierwszego uruchomienia (dowód:
`test_core_xsd_offline.py::test_st_laduje_sie_offline`).

## Uwaga o teście `ksef_test` / walidacji realnymi schemami

Test jednostkowy walidatora XSD (`src/tests/test_core_xsd.py`) używa **własnej minimalnej
fixture'owej schemy** (`src/tests/fixtures/test_schema.xsd`), nie tych czterech plików — to
świadomy wybór: kryterium akceptacji ("walidator XSD odrzuca celowo zepsuty XML i
przyjmuje przykładowy poprawny") ma być deterministyczne i niezależne od tego, czy akurat mamy
pod ręką poprawny/niepoprawny przykładowy dokument FA(3)/JPK — te przyjdą jako złote pliki.
Kompilowalność tych sześciu plików sama w sobie jest zweryfikowana ręcznie (patrz
tabela wyżej — wszystkie sześć `xmlschema.XMLSchema(...)` bez wyjątku w dniu pobrania) i
automatycznie w `test_core_xsd_realne.py`.

## Importy i include'y schem nie idą przez sieć

Trzy z czterech schematów z grafu poniżej (FA(3), JPK_V7M, JPK_PKPiR) deklarują `xsd:import` (a jeden z zaimportowanych plików także `xsd:include`); UPO nie ma importów. Importy idą
na adresy `http://crd.gov.pl/...`. Domyślnie `xmlschema.XMLSchema(...)`
(a więc i `WalidatorXSD`) przy KAŻDEJ walidacji faktycznie łączy się z siecią, żeby ściągnąć te
zależne schemy — bez internetu walidacja nie działa wcale, a awaria serwera MF zapala cały
zestaw testów XSD na czerwono. Dlatego `eliczydlo/core/xsd.py` rozwiązuje te importy
WYŁĄCZNIE lokalnie (patrz sekcja "Wybór `uri_mapper=`" niżej) — dowód działania offline jest w
`src/tests/test_core_xsd_offline.py` (sieć tam jest jawnie i deterministycznie zablokowana).

### Graf zależności (zbadany rekurencyjnie — domknięty do zera zdalnych odwołań)

```
JPK_V7M(3)_schemat.xsd
├─ import → KodyKrajow_v13-0E.xsd                    (bez dalszych importów/include'ów)
├─ import → KodyUrzedowSkarbowych_v8-0E.xsd           (bez dalszych importów/include'ów)
└─ import → StrukturyDanych_v12-0E.xsd                (bez dalszych importów/include'ów)

JPK_PKPiR(3).xsd
├─ import → StrukturyDanych_v10-0E.xsd
│           └─ include → ElementarneTypyDanych_v10-0E.xsd
│                        └─ include → KodyKrajow_v10-0E.xsd   (bez dalszych)
└─ import → KodyUrzedowSkarbowych_v8-0E.xsd           (ten sam plik co wyżej)

schemat_FA(3)_v1-0E.xsd
└─ import → StrukturyDanych_v10-0E.xsd                (ten sam plik/poddrzewo co wyżej)

upo-v4-3.xsd
└─ (zero importów/include'ów — samowystarczalna)
```

Zweryfikowano: `grep -c schemaLocation` na każdym z czterech plików źródłowych daje dokładnie
tyle wystąpień, ile `xsd:import`/`xsd:include` znaleziono ręcznie (V7M: 3, PKPiR: 2, FA(3): 1,
UPO: 0) — graf jest kompletny, nic nie zostało pominięte.

### Nowo pobrane pliki zależne

Każdy plik zweryfikowany PRZED zapisem: pobrany bajt w bajt (`curl`, bez przeformatowania),
sparsowany jako XML i sprawdzony pod kątem `targetNamespace` zgodnego z atrybutem `namespace`
w importującym `xsd:import` (dla `xsd:include` — zgodnego z namespace'em dokumentu włączającego,
bo `xsd:include` z definicji nie zmienia przestrzeni nazw). `crd.gov.pl` przekierowuje `http://`
na swój portal WPS (`PA_E2_PI/zalacznik_oi/...`) i finalnie zwraca 200 z treścią XSD — dla
każdego pliku ręcznie sprawdzono, że to rzeczywiście XSD (nie strona błędu w przebraniu 200).

| Plik | `targetNamespace` (sprawdzony) | Pobrano z | Data | Powód obecności |
|---|---|---|---|---|
| `KodyKrajow_v13-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2023/09/06/eD/KodyKrajow/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2023/09/06/eD/KodyKrajow/KodyKrajow_v13-0E.xsd` | 26.08.2026 | `xsd:import` w `JPK_V7M(3)_schemat.xsd` |
| `KodyUrzedowSkarbowych_v8-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/KodyUrzedowSkarbowych_v8-0E.xsd` | 26.08.2026 | `xsd:import` w `JPK_V7M(3)_schemat.xsd` **i** w `JPK_PKPiR(3).xsd` |
| `StrukturyDanych_v12-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/StrukturyDanych_v12-0E.xsd` | 26.08.2026 | `xsd:import` w `JPK_V7M(3)_schemat.xsd` |
| `StrukturyDanych_v10-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/StrukturyDanych_v10-0E.xsd` | 26.08.2026 | `xsd:import` w `JPK_PKPiR(3).xsd` **i** w `schemat_FA(3)_v1-0E.xsd` |
| `ElementarneTypyDanych_v10-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/` (ta sama — `xsd:include`) | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/ElementarneTypyDanych_v10-0E.xsd` | 26.08.2026 | `xsd:include` wewnątrz `StrukturyDanych_v10-0E.xsd` (odkryte dopiero rekurencyjnie) |
| `KodyKrajow_v10-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/` (ta sama — `xsd:include`) | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/DefinicjeTypy/KodyKrajow_v10-0E.xsd` | 26.08.2026 | `xsd:include` wewnątrz `ElementarneTypyDanych_v10-0E.xsd` (drugi poziom rekursji) |

Uwaga terminologiczna: `KodyKrajow_v10-0E.xsd` (namespace `.../DefinicjeTypy/`, dołączony przez
`xsd:include`) to INNY plik niż `KodyKrajow_v13-0E.xsd` (namespace `.../KodyKrajow/`, dociągany
przez `xsd:import` do V7M) — obie nazwy zaczynają się tak samo, ale to niezależne schemy z
różnych rodzin (różne `targetNamespace`, różne wersje słownika krajów). Nie mylić przy
aktualizacji.

### Wybór `uri_mapper=` zamiast `locations=`/`base_url=`

`xmlschema` daje kilka sposobów podania alternatywnej lokalizacji zasobu. Zbadano kod źródłowy
biblioteki (`xmlschema/loaders.py`, `xmlschema/resources/xml_resource.py`, wersja 4.3.2 — patrz
`site-packages`) zamiast zgadywać z dokumentacji, bo dwa z trzech mechanizmów NIE działają
poprawnie na tym konkretnym układzie plików:

- **`base_url=`** — odrzucone. Zmienia tylko sposób rozwiązywania WZGLĘDNYCH adresów w
  `schemaLocation`. Każdy `schemaLocation` w naszych czterech plikach jest adresem
  BEZWZGLĘDNYM (`http://crd.gov.pl/...`) — `base_url` nigdy nie wchodzi do gry, `xmlschema` i tak
  próbuje otworzyć dosłowny adres z pliku. Zero efektu.

- **`locations=`** (mapowanie namespace → URL, przekazywane do `XMLSchema(..., locations=[...])`)
  — odrzucone, mimo że na pierwszy rzut oka wygląda jak dokładnie ten mechanizm. Zmierzone wprost
  (`SchemaLoader.import_namespace` w `loaders.py`): przy `xsd:import` biblioteka i tak PRÓBUJE
  najpierw oryginalnego `schemaLocation` z pliku, a lokalizację z `locations=` traktuje jako
  zapasową — czyli nadal wychodzi w sieć przy każdym imporcie (nie jest to "offline" w sensie
  "nigdy nie dotknij sieci", tylko "sieć może zawieść i wtedy spróbuj czegoś innego"). Gorzej:
  **`locations=` w ogóle nie obejmuje `xsd:include`** — `SchemaLoader.load_declared_schemas`
  wywołuje `include_schema(schema, location, ...)` wprost z literalnym `schemaLocation`,
  całkowicie z pominięciem mapy `locations`. Zmierzone empirycznie: załadowanie
  `JPK_PKPiR(3).xsd` z `locations=[(namespace_etd, sciezka_lokalna_StrukturyDanych_v10)]` przy
  zablokowanej sieci (`urlopen` podmieniony na funkcję rzucającą `URLError`) kończy się
  `XMLSchemaParseError: unknown type 'etd:TNaturalny'` — bo `xsd:include` schemy
  `ElementarneTypyDanych_v10-0E.xsd` (wywoływany WEWNĄTRZ `StrukturyDanych_v10-0E.xsd` na
  literalny adres `http://...`) nie ma szans się rozwiązać, `xmlschema` po cichu zamienia to w
  ostrzeżenie (`XMLSchemaIncludeWarning`) zamiast błędu i buduje niekompletną schemę, która potem
  wybucha przy pierwszym użyciu brakującego typu. Dla naszego układu (import → include → include)
  ta luka jest krytyczna, nie kosmetyczna.

- **`uri_mapper=`** (przyjęte) — funkcja/słownik przechwytujący KAŻDY adres zasobu w
  `XMLResource.get_url` (`xml_resource.py`), PRZED jakąkolwiek próbą otwarcia połączenia, i to
  jest ten sam mechanizm dla `xsd:import` I `xsd:include` (get_url jest wywoływane przy
  ładowaniu każdego zasobu, niezależnie od tego, co go zażądało). `WalidatorXSD` buduje
  `uri_mapper` jako funkcję: jeśli adres zaczyna się od `http://`/`https://` i plik o TEJ SAMEJ
  NAZWIE (basename z URL-a) istnieje w katalogu obok głównej schemy — podmień na
  `Path(...).resolve().as_uri()` (lokalny `file://`); w przeciwnym wypadku zostaw bez zmian
  (zachowanie identyczne jak przed naprawą — nie psuje żadnego innego katalogu XSD w produkcji,
  który akurat nie ma tych plików obok siebie). Efekt zmierzony: przy pełnej blokadzie sieci
  (patrz `test_core_xsd_offline.py`) wszystkie cztery schemy ładują się BEZ JEDNEJ próby
  wyjścia w sieć i bez ostrzeżeń (`schema.warnings == []`) — nie "próbuje sieci i ma zapasowy
  plan", tylko nigdy nie próbuje.

Interfejs `WalidatorXSD.__init__(self, sciezka_xsd: Path)` pozostał identyczny — wywołania w
`jpk/v7m.py`, `faktury/wystaw.py`, `ksef/pull.py` i istniejących testach nie wymagały żadnej
zmiany. Dodano tylko publiczną właściwość `target_namespace` (używaną w
`test_core_xsd_realne.py`) — reszta API bez zmian.

## Informacja VAT-UE i VAT-UEK (art. 100-101 ustawy o VAT)

Wzory pobrane z crd.gov.pl 07.12.2026, bajt w bajt (`curl`), sprawdzone pod kątem
`targetNamespace` i `schemaLocation` w każdym imporcie. Wybór wersji wg tabeli MF
„Struktury dokumentów XML”: VAT-UE(5) v2-0E (od 12.01.2021, pole „do” puste, czyli
bieżący) i VAT-UEK(5) v2-1E (od 26.01.2021, najnowszy wariant korekty w tabeli).
Wariant VAT-UEK v2-0E (nr 10294 na crd.gov.pl) pobrano tylko do porównania; nie jest w repo.

| Plik | `targetNamespace` | Pobrano z | Data | Powód obecności |
|---|---|---|---|---|
| `VAT-UE(5)_v2-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2021/01/12/10293/` | `https://crd.gov.pl/wzor/2021/01/12/10293/schemat.xsd` | 07.12.2026 | Walidacja informacji VAT-UE (`uslugi.vat_ue`); `kodSystemowy="VAT-UE (5)"`, `wersjaSchemy="2-0E"` |
| `VAT-UEK(5)_v2-1E_schemat.xsd` | `http://crd.gov.pl/wzor/2021/01/26/10316/` | `https://crd.gov.pl/wzor/2021/01/26/10316/schemat.xsd` | 07.12.2026 | Walidacja korekty VAT-UEK; `kodSystemowy="VATUEK (5)"`, `wersjaSchemy="2-1E"` |
| `StrukturyDanych_v6-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/StrukturyDanych_v6-0E.xsd` | 07.12.2026 | `xsd:import` w obu schematach VAT (typy `TPodmiotDowolnyBezAdresu3`, `TIdentyfikatorOsobyFizycznej2`) |
| `ElementarneTypyDanych_v6-0E.xsd` | ta sama (`xsd:include`) | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/ElementarneTypyDanych_v6-0E.xsd` | 07.12.2026 | `xsd:include` wewnątrz `StrukturyDanych_v6-0E.xsd` (typ `TKwotaC`, `TData`) |
| `KodyKrajow_v6-0E.xsd` | ta sama (`xsd:include`) | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/KodyKrajow_v6-0E.xsd` | 07.12.2026 | `xsd:include` wewnątrz `ElementarneTypyDanych_v6-0E.xsd` |
| `KodyUrzedowSkarbowych_v6-0E.xsd` | ta sama (`xsd:include`) | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2020/03/11/eD/DefinicjeTypy/KodyUrzedowSkarbowych_v6-0E.xsd` | 07.12.2026 | `xsd:include` wewnątrz `ElementarneTypyDanych_v6-0E.xsd` (typ `TKodUS` dla `KodUrzedu`) |

`KodyKrajowUE_v3-0E.xsd` (namespace `.../2021/01/04/eD/KodyUE/`, enumeracja `TKodKrajuUE` z
kodem `EL` dla Grecji) jest w repo wcześniej i jest bajt w bajt tą samą wersją, którą
importują schematy VAT-UE. Kanał składania: VAT-UE i VAT-UEK NIE są częścią JPK_V7M; składać je
można w e-formularzu MF albo w e-Urzędzie Skarbowym, program nie wysyła. Bramka
`edeklaracje` obsługuje tylko PIT-36L(21), więc nie jest kanałem VAT-UE.

## PIT-4R(13) — roczna deklaracja płatnika (lista płac)

| Plik | `targetNamespace` | Pobrano z | Data | Powód obecności |
|---|---|---|---|---|
| `PIT-4R(13)_v1-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2023/11/07/12978/` | `http://crd.gov.pl/wzor/2023/11/07/12978/schemat.xsd` (wzór 2023/11/07/12978; `wyroznik.xml`: wzór stosuje się do dochodów od 1.01.2023) | 09.12.2026 | Walidacja XML deklaracji PIT-4R przed zapisem pliku (`podatki/pit4r.py`). Plik bez edycji, końce linii LF jak w źródle. Importy `ORD-ZU(3)_v10-0E`, `StrukturyDanych_v12-0E` i `KodyUrzedowSkarbowych_v8-0E` są w repo, więc walidacja działa offline. |

Przed rokiem podatkowym 2027 sprawdź, czy MF nie wydał nowego wzoru PIT-4R. Nowy wzór to nowy plik obok tego, nie podmiana.

## e-Sprawozdanie finansowe — jednostka mała i mikro (wzory SFJMAZ(2) i SFJMIZ(2))

Źródło: strona Ministerstwa Finansów `https://www.podatki.gov.pl/e-sprawozdania-finansowe/`, sekcja „Struktury logiczne oraz informacje o nich”, pozycja „Aktualnie obowiązujące” (łącze do `https://www.gov.pl/web/kas/struktury-e-sprawozdan`, lista wzorów CRWDE). Wzory pobrano z `http://crd.gov.pl/wzor/2025/08/07/13818/schemat.xsd` (SFJMAZ(2), jednostka mała, w złotych) i `http://crd.gov.pl/wzor/2025/08/12/13821/schemat.xsd` (SFJMIZ(2), jednostka mikro, w złotych). Serwer crd.gov.pl odpowiada tylko na żądanie z nagłówkiem przeglądarki (inaczej 202). Importy zebrano rekurencyjnie z `schemaLocation`, każdy plik bajt w bajt z odpowiedzi serwera. Walidator ładuje je przez mapowanie po nazwie pliku (`core/xsd.py`), więc nazwy plików to nazwy z adresów importu.

| Plik | `targetNamespace` | Pobrano z | Data | Powód obecności |
|---|---|---|---|---|
| `SFJMAZ(2)_v1-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2025/08/07/13818/` | `http://crd.gov.pl/wzor/2025/08/07/13818/schemat.xsd` | 16.12.2026 | Wzór e-SF jednostki małej w złotych, walidacja XML przed zapisem pliku. |
| `SFJMIZ(2)_v1-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2025/08/12/13821/` | `http://crd.gov.pl/wzor/2025/08/12/13821/schemat.xsd` | 16.12.2026 | Wzór e-SF jednostki mikro w złotych. |
| `JednostkaMalaStrukturyDanychSprFin_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/JednostkaMalaStruktury/` | import wzoru 13818 | 16.12.2026 | Struktura jednostki małej (załącznik nr 5). |
| `JednostkaMikroStrukturyDanychSprFin_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/JednostkaMikroStruktury/` | import wzoru 13821 | 16.12.2026 | Struktura jednostki mikro (załącznik nr 4). |
| `JednostkaInnaStrukturyDanychSprFin_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/JednostkaInnaStruktury/` | import wzoru 13818 | 16.12.2026 | Struktura jednostki innej (zał. nr 1), importowana przez wzór 13818 bez użycia w programie. |
| `StrukturyDanychSprFin_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2025/07/31/eD/StrukturyDanychSprFin/` | import struktur e-SF | 16.12.2026 | Typy wspólne sprawozdania (nagłówek, kwoty pozycji, zakresy dat). |
| `struktura.xsd` | `http://crd.gov.pl/xml/schematy/struktura/2009/11/16/` | import wzoru | 16.12.2026 | Struktura dokumentu CRD. |
| `meta.xsd`, `instytucja.xsd`, `osoba.xsd`, `adres.xsd`, `CountryCode.xsd` | zob. nagłówek pliku | import wzoru i struktur | 16.12.2026 | Typy metadanych, instytucji, osoby, adresu i kraju. `CountryCode.xsd` pobrano z `http://crd.gov.pl/xml/schematy/zewnetrzne/2008/05/09/CountryCode.xsd`; import w strukturze wskazuje `unece.org`, a walidator mapuje go po nazwie pliku na tę kopię. |
| `KodyPKD_v3-0E.xsd`, `KodyPKD_v4-0E.xsd`, `KodyCechKrajowWaluty_v6-0E.xsd` | zob. nagłówek pliku | import struktur e-SF | 16.12.2026 | Słowniki PKD i cech krajowych waluty. |

Już w repozytorium i bajt w bajt zgodne z pobraniem: `StrukturyDanych_v12-0E.xsd` i `KodyKrajow_v13-0E.xsd`.

SHA-256 (pierwsze 16 znaków) pobranych plików: `JednostkaMalaStrukturyDanychSprFin_v2-0E.xsd` a599651a7d5d324b, `JednostkaMikroStrukturyDanychSprFin_v2-0E.xsd` 7fce74c846c53af8, `JednostkaInnaStrukturyDanychSprFin_v2-0E.xsd` a0077b666d973767, `StrukturyDanychSprFin_v2-0E.xsd` cbec85e7f791d9df, `struktura.xsd` 43357b41167c34ef, `meta.xsd` fe9e92f38474318a, `instytucja.xsd` 9ac928bc1c91449e, `osoba.xsd` 98ddc0fc996380f0, `adres.xsd` 4e09bc5931caba66, `CountryCode.xsd` bda9c6135f36fa70, `KodyPKD_v3-0E.xsd` 98ec0252fdb63630, `KodyPKD_v4-0E.xsd` e34cfb13eabe3bb7, `KodyCechKrajowWaluty_v6-0E.xsd` 215199738d3fa6e5, `SFJMAZ(2)_v1-0E_schemat.xsd` cde6d07a29272574, `SFJMIZ(2)_v1-0E_schemat.xsd` eb20e39ca85aafc3.

Przed rokiem podatkowym 2027 sprawdź, czy MF nie wydał nowego wzoru SFJMAZ ani SFJMIZ (lista CRWDE na stronie KAS). Nowy wzór to nowe pliki obok tych, nie podmiana.

### Generator e-Sprawozdania w XML (`ksiegi/sprawozdanie_xml.py`)

Generator bierze pozycje zał. 5 z `ksiegi/sprawozdanie_zal5.csv` i zwraca plik zwalidowany tym
wzorem przed zapisem (`WalidatorXSD`). Mikro (SFJMIZ(2), zał. 4) składa te same konta w pozycje
zał. 4; zasada złożenia jest w docstringu modułu.

- Teksty roku (P_4, P_5A–P_5C, informacja dodatkowa) wpisuje człowiek raz w roku poleceniem
  `ksiegi sprawozdanie tekst` (okno i strona: ten sam zapis). Tabela `sprawozdanie_teksty`, migracja 0188.
  Brak tekstu to odmowa z listą pól, nie wartość domyślna.
- Adres siedziby (`Siedziba` w `P_1A`) bierze się z kluczy `[firma] siedziba_*` przez
  `Konfiguracja.firma_siedziba`, tak jak w JPK_KR_PD. Brak któregokolwiek wymaganego klucza to odmowa
  z listą wszystkich naraz.
- Forma prawna to kod 17 (spółka z o.o.); KRS do `P_1D` i do wskazówki złożenia bierze się z `[spolka] krs`.
- Po zapisie pliku program podaje polecenie `zlozenia dodaj --kanal inny ... --uwagi 'KRS …'`.
  Złożenie w portalu robi człowiek; program go nie wysyła.

## CIT-8(35) — zeznanie roczne CIT-8 za 2026 (spółka, CIT klasyczny)

Wzór CIT-8(35), wersja schematu 1-0E, wyróżnik `http://crd.gov.pl/wzor/2026/10/16/14409/`
(opublikowany 16.10.2026; `wyroznik.xml`: „wzór stosuje się do osiągniętego dochodu
(poniesionej straty) od dnia 1 stycznia 2026 r.”, podstawa art. 28a ust. 1 pkt 2 ustawy o CIT,
Dz.U. 2026 poz. 554). Plik główny: `CIT-8(35)_v1-0E_schemat.xsd` (adres `schemat.xsd` na
crd.gov.pl). Pobrano 16.12.2026 przez `urllib`, bajt w bajt, bez zmian końców linii.

Skąd adres: lista struktur na podatki.gov.pl (archiwum podatki-arch, stan 04.02.2026) kończy się
na CIT-8(31) z 2022 r., więc numer wzoru sprawdzono w crd.gov.pl przez wyróżniki `wyroznik.xml`
(identyfikatory 14372–14520, daty publikacji 16.09–15.12.2026). Zgodność numeru: wykaz MF podaje
CIT-8(34) jako wersję papierową za 2025 r. (formularze-cit, 15.12.2025), a informacja producenta
oprogramowania z 10.12.2026 wskazuje CIT-8(35) dla lat podatkowych od 1.01.2026.

Import: główny schemat importuje wszystkie załączniki CIT (`CIT-8_O`, `CIT_BR`, `CIT-D`, `CIT_KW`,
`CIT_M`, `CIT_MIT`, `CIT_NZI`, `CIT_PD`, `CIT_PM`, `CIT_WW`, `CIT_IP`, `CIT_F`, `CIT_8S`,
`CIT_8SP`, `CIT_WOT`, `SSE-R(5)`, `SSE-R_A` i `SSE_A`, `ORD-ZU`, `KodyKrajow`,
`KodyUrzedowSkarbowych`, `StrukturyDanych`, `KodyKrajowUE`) i ich zależności, więc wszystkie są
w tym katalogu, a `WalidatorXSD` ładuje schemat bez sieci (zero ostrzeżeń). Pięć plików już tu
było i jest bajt w bajt tych samych (`KodyKrajowUE_v3-0E.xsd`, `KodyKrajow_v14-0E.xsd`,
`KodyUrzedowSkarbowych_v8-0E.xsd`, `ORD-ZU(3)_v12-0E.xsd`, `StrukturyDanych_v12-0E.xsd`).

| Plik | Adres źródłowy | Bajty | SHA-256 |
|---|---|---|---|
| `CIT-8(35)_v1-0E_schemat.xsd` | http://crd.gov.pl/wzor/2026/10/16/14409/schemat.xsd | 141559 | `b32fbf2966717a507996e7d39c99da813c1bcabc975cebf8b302f18ee9f69cfe` |
| `CIT-8_O(20)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CIT8O/CIT-8_O(20)_Z_v2-0E.xsd | 77642 | `0e9bf5e6221e56e78d82977010158671e8695062f73feffb0ad370d91cd66a5a` |
| `CIT-D(8)_Z_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITD/CIT-D(8)_Z_v3-0E.xsd | 19048 | `d026d8f7da7556cddef1bba0c3dc2ec9f2044b0122c5d2587f6f3e7d3657ef41` |
| `CIT_8S(7)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CIT8S/CIT_8S(7)_Z_v2-0E.xsd | 25313 | `9b115163f82b4a147425d13cfdda9545f7c276098389310130ec1984d6169fa6` |
| `CIT_8SP(7)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CIT8SP/CIT_8SP(7)_Z_v2-0E.xsd | 27166 | `379a0c652d60dd2e5dc65f19d7237c33c53edcf0308e1b081468f9a9e3dcbf0f` |
| `CIT_BR(10)_Z_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITBR/CIT_BR(10)_Z_v3-0E.xsd | 52763 | `921236bafea8083e95fa51df04c22dcdca38d4543ff0a3ace278d385f4d2fa99` |
| `CIT_F(1)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITF/CIT_F(1)_Z_v2-0E.xsd | 17486 | `6802f61e8996ef809bdd05c348e909f5a5fa165b5cdbaa3664248b01be514b87` |
| `CIT_IP(5)_Z_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITIP/CIT_IP(5)_Z_v3-0E.xsd | 23970 | `38bf4d43398956a648f280d7e517f8b494d737d7de38be6813b79679ea2132e6` |
| `CIT_KW(4)_Z_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITKW/CIT_KW(4)_Z_v3-0E.xsd | 34511 | `a2728c0041361ebbbc80f0179f9eb5db95a1e340697f977fb81aa5f2e37716b2` |
| `CIT_M(2)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITM/CIT_M(2)_Z_v2-0E.xsd | 9542 | `91df6a7121cb489b6b380820eb451e96b0c3cb2c87e9f3789d84eac7e78fd8d1` |
| `CIT_MIT(3)_Z_v8-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITMIT/CIT_MIT(3)_Z_v8-0E.xsd | 9939 | `b1860d4511441757d0d5e7afde2d4c9af53d3f71f7c61e5c2e91cc21b877cf6c` |
| `CIT_NZI(2)_Z_v9-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITNZI/CIT_NZI(2)_Z_v9-0E.xsd | 6659 | `9b183fdaca6eabbb6d54f0ceccbf312b7ab2ebab846aa70fd0d3d7a259d3db10` |
| `CIT_PD(2)_Z_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITPD/CIT_PD(2)_Z_v3-0E.xsd | 18176 | `79bacbfe800376509cfb29e981a344f4a336f271ec76827efb2be21d2ca3a94c` |
| `CIT_PM(1)_Z_v8-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITPM/CIT_PM(1)_Z_v8-0E.xsd | 7676 | `d1cd91bcca55b98597de79300854db3224f9f8cfa0c01cf1113ece9b7ac9dc1e` |
| `CIT_WOT(1)_Z_v2-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITWOT/CIT_WOT(1)_Z_v2-0E.xsd | 10954 | `c54976c362e506669b4124742dbf4eebbca28c0ded3759ce8686e918d767e538` |
| `CIT_WW(3)_Z_v7-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/01/eD/CITWW/CIT_WW(3)_Z_v7-0E.xsd | 7600 | `f1394ce83c163d8b7b1c06ba0053ce104eda6ab7465f656d2e81c87de5b432b0` |
| `KodyKrajowUE_v3-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2021/01/04/eD/KodyUE/KodyKrajowUE_v3-0E.xsd | 9439 | `443b082a889f9569beaef52219e8021366f86989b1b79ca57b5adc08a1d2fd25` |
| `KodyKrajow_v14-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/11/eD/KodyKrajow/KodyKrajow_v14-0E.xsd | 40938 | `5e1be66e57a69435ec38b2203bf56c225b6603396c356591395b92265b69d1be` |
| `KodyUrzedowSkarbowych_v8-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/01/05/eD/KodyUrzedowSkarbowych/KodyUrzedowSkarbowych_v8-0E.xsd | 70526 | `af27f583ea1ceb44ed37e0ec0d9bfdf2bfda74aadd5841ccbf0fc241175c2e91` |
| `ORD-ZU(3)_v12-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/28/eD/ORDZU/ORD-ZU(3)_v12-0E.xsd | 2408 | `56b55d9dde232f5c1eec29682b7e60e416ccace936d86632f9e41b927e26d0a5` |
| `SSE-R(5)_Z_v12-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSER/SSE-R(5)_Z_v12-0E.xsd | 28576 | `d5c00ac74811841368a30161d0aa5bd61c049c7304906a83ce1e2671889e9884` |
| `SSE-R_A(3)_Z_v11-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSERA/SSE-R_A(3)_Z_v11-0E.xsd | 52820 | `4cf729ffdd4abe2d5a6fd9a857318073eb98bf6ae696e91402932a7418c788a8` |
| `SSE_A(2)_Z_v11-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSEA/SSE_A(2)_Z_v11-0E.xsd | 12276 | `0307ff7e66353ae1ef3b2ad0814789a9437e217a69190e5b81ed99d24c3fecdd` |
| `StrukturyDanych_v12-0E.xsd` | http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2022/09/13/eD/DefinicjeTypy/StrukturyDanych_v12-0E.xsd | 23755 | `01c45f7515f46cfa9bec843feef1409c126af3bee4d4e25f0325ae6323a9d512` |
## PIT-36(32) — zeznanie roczne ze skalą, wzór 3-1E (od dochodów 2026)

Wzór z crd.gov.pl (`http://crd.gov.pl/wzor/2026/10/13/14405/`, `schemat.xsd` i `wyroznik.xml`, pobrane 16.12.2026). `wyroznik.xml` mówi: „wzór stosuje się do uzyskanych dochodów lub poniesionych strat od dnia 1 stycznia 2026 r.”. Nazwy plików są nazwami z adresów (procenty zdekodowane), `kodSystemowy="PIT-36 (32)"`, `wersjaSchemy="3-1E"`. Arkusz wyświetlania `styl36.xsl` nie jest w repo: służy do podglądu w przeglądarce, walidacji nie dotyczy.

Główny schemat wskazuje elementy wszystkich załączników (PIT/B, PIT/BR, PIT/O, PIT/DS, PIT/IP, PIT/SE, PIT/Z, PIT/ZG i pozostałe) w sekwencji sekcji zeznania. Bez nich kompilacja schematu nie przechodzi, więc w repo są wszystkie importy wzoru 14405, a nie tylko załączniki skali. Wspólne importy (`ORD-ZU(3)_v12-0E.xsd`, `KodyKrajow_v14-0E.xsd`, `KodyWalut_v2-0E.xsd`, `StrukturyDanych_v12-0E.xsd`, `KodyUrzedowSkarbowychExWUS_v8-0E.xsd`, `KodyKrajowUE_v3-0E.xsd`, `KodyDzialowSpecjalnychProdukcjiRolnej_v2-0E.xsd`, `PIT_WOT(1)_Z_v2-0E.xsd`) były już w katalogu i mają bajt w bajt tę samą zawartość co wzór 14405 (`cmp`), więc nie zostały dodane drugi raz.

Wszystkie zdalne odwołania rozwiązują się lokalnie: `src/tests/test_core_xsd_pit36.py` ładuje schemat z zablokowaną siecią.

Wersja 3-1E dla PIT-36(32) jest przyjęta wyborem za właściciela: to jedyna wersja z wyróżnikiem obowiązującym od 1.01.2026 na crd.gov.pl. Wzór na 2027 dostanie osobny plik obok tego, nie podmianę.

Główny schemat i trzy załączniki skali (`PIT_B(23)_Z36`, `PIT_BR(7)_Z36`, `PIT_O(31)_Z3X`) pobrano 16.12.2026 drugi raz i porównano bajt w bajt z kopią z wcześniejszego pobrania: sumy SHA-256 są równe. Pozostałe pliki pobrano tego samego dnia raz.

| Plik | `targetNamespace` | Pobrano z | SHA-256 |
|---|---|---|---|
| `PIT-36(32)_v3-1E_schemat.xsd` | `http://crd.gov.pl/wzor/2026/10/13/14405/` | `http://crd.gov.pl/wzor/2026/10/13/14405/schemat.xsd` | `58eebf4c94caefe20409d7e56ba58fd8207e852e0f5a8918fb12e7476f85ee25` |
| `PIT_B(23)_Z36_v1-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITB36/PIT_B(23)_Z36_v1-0E.xsd` | `349236e5389d4d57e765ebf562c1cb4a20363b37ed637e7f72004d40030b6ff0` |
| `PIT_BR(7)_Z36_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITBR36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITBR36/PIT_BR(7)_Z36_v2-0E.xsd` | `58df806a37321c9b31bb7454db3564a8919dfdd718ac41e64dcbfd100ac1f320` |
| `PIT_DS(6)_Z36_v3-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITDS36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITDS36/PIT_DS(6)_Z36_v3-0E.xsd` | `a2b623be5ef089da44d6329d87094f917d65a67a1f2551779ab5979eccf8d759` |
| `PIT_IP(5)_Z36_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITIP36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITIP36/PIT_IP(5)_Z36_v2-0E.xsd` | `0b68b87a79025e2fd9cb20f3b7f6e14efbc3bcbf188d009c82e200cfa047fbe0` |
| `SSE-R(5)_Z_v12-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSER/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSER/SSE-R(5)_Z_v12-0E.xsd` | `d5c00ac74811841368a30161d0aa5bd61c049c7304906a83ce1e2671889e9884` |
| `PIT_O(31)_Z3X_v1-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO3X/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO3X/PIT_O(31)_Z3X_v1-0E.xsd` | `6d23de3b64945d4e5c36e02a1df3e8229b586467d453b0a0076cac0dd41717cf` |
| `PIT_D(31)_Z_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITD/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITD/PIT_D(31)_Z_v2-0E.xsd` | `54b2a4122e9f92e8f1e032ca649b5b94bdff6e862ff98e018c1e7044d6fee164` |
| `PIT-2K(9)_Z_v3-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PIT2K/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PIT2K/PIT-2K(9)_Z_v3-0E.xsd` | `d956ce6e9296e35d8c9e17f6771bdf47e523028490be6f3a93c6134c486d7ae1` |
| `PIT_SE(5)_Z36_v1-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITSE36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITSE36/PIT_SE(5)_Z36_v1-0E.xsd` | `5ca1ece4afd7815f64b24be4882f67f04cba6f3697e4fc5f8de8f9055a427a5a` |
| `PIT_M(10)_Z_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITM/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITM/PIT_M(10)_Z_v2-0E.xsd` | `d948ce696e69ffc1bb1c31726210144d4a70c3a2734e2c5bb4c71d38119e4814` |
| `PIT_ZG(8)_Z36_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITZG36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITZG36/PIT_ZG(8)_Z36_v2-0E.xsd` | `7cc1e9bf75f6668619985ea31af2f3e036e23fc18782f936da3edc34b638dde9` |
| `PIT_Z(11)_Z36_v3-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITZ36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITZ36/PIT_Z(11)_Z36_v3-0E.xsd` | `d8d1b815ecc678565abab5609a43acfec41dd58a8f370c62067d9f34c5e6b6eb` |
| `PIT_MIT(2)_Z36_v6-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITMIT36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITMIT36/PIT_MIT(2)_Z36_v6-0E.xsd` | `a3daa39bcc5bd48d798128f1e0db9458ad9fbf0eaecd68903f4c2eb46d92a931` |
| `PIT_PM(1)_Z36_v6-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITPM36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITPM36/PIT_PM(1)_Z36_v6-0E.xsd` | `6f7b169db64a9460af7b1a3e08d171b514ac18d7039cca1f78c5a21cb1321ca4` |
| `PIT_NZI(1)_Z36_v6-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITNZI36/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PITNZI36/PIT_NZI(1)_Z36_v6-0E.xsd` | `93fde2feb524e192a69fdf5dc5022f79a97bfef0aea94e711de6467285928903` |
| `SSE_A(2)_Z_v11-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSEA/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSEA/SSE_A(2)_Z_v11-0E.xsd` | `0307ff7e66353ae1ef3b2ad0814789a9437e217a69190e5b81ed99d24c3fecdd` |
| `SSE-R_A(3)_Z_v11-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSERA/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/09/10/eD/SSERA/SSE-R_A(3)_Z_v11-0E.xsd` | `4cf729ffdd4abe2d5a6fd9a857318073eb98bf6ae696e91402932a7418c788a8` |

## KEDU 5.7 — dokumenty ZUS

| Plik | `targetNamespace` | Powód obecności |
|---|---|---|
| `kedu_5_7.xsd` | `http://www.zus.pl/2026/KEDU_5_7` | Schemat KEDU dla specyfikacji EWD 2.27 (BIP ZUS). Waliduje pliki z `zus/kedu.py` i `zus/kedu_platnika.py`. |
| `xmldsig-core-schema.xsd` | `http://www.w3.org/2000/09/xmldsig#` | Schemat W3C, importowany przez `kedu_5_7.xsd`. Czujka nie porównuje jego skrótu (`BEZ_ADRESU` w `src/scripts/sprawdz_wzory.py`). |

## PIT-36L(21) — zeznanie roczne, podatek liniowy

Wzór po roku wybiera `podatki/wzory_pit36l/`, XML waliduje `podatki/pit36l_xml.py`.

- Rok 2026: `PIT-36L(21)_v2-0E_schemat.xsd` (`http://crd.gov.pl/wzor/2026/09/17/14379/`). Załączniki: `PIT_B(23)_Z36X_v1-0E`, `PIT_IP(5)_Z36X_v2-0E`, `PIT_ZG(8)_Z36LX_v2-0E`, `PIT_BR(7)_Z36X_v2-0E`, `PIT_DS(6)_Z36L_v3-0E`, `PIT_Z(11)_Z36LX_v3-0E`, `PIT_PM(1)_Z36X_v6-0E`, `PIT_O(31)_Z36LX_v1-0E`, `PIT_NZI(1)_Z36X_v6-0E`, `PIT_MIT(2)_Z36X_v6-0E`, `PIT_SE(5)_Z36X_v1-0E`, `PIT_WOT(1)_Z_v2-0E`. Schemat główny importuje też `ORD-ZU(3)_v12-0E` i `KodyUrzedowSkarbowychExWUS_v8-0E`.
- Rok 2025 (wzór z `podatki/wzory_pit36l/pit36l_21_v1_0e.py`): `PIT-36L(21)_v1-0E_schemat.xsd` (`http://crd.gov.pl/wzor/2025/09/25/13874/`). Załączniki: `PIT_B(22)_Z36X_v1-0E`, `PIT_IP(5)_Z36X_v1-0E`, `PIT_ZG(8)_Z36LX_v1-0E`, `PIT_BR(7)_Z36X_v1-0E`, `PIT_DS(6)_Z36L_v2-0E`, `PIT_Z(11)_Z36LX_v2-0E`, `PIT_PM(1)_Z36X_v5-0E`, `PIT_O(30)_Z36LX_v1-0E`, `PIT_NZI(1)_Z36X_v5-0E`, `PIT_MIT(2)_Z36X_v5-0E`, `PIT_SE(4)_Z36X_v1-0E`, `PIT_WOT(1)_Z_v1-0E`. Schemat główny importuje też `ORD-ZU(3)_v10-0E` i `KodyUrzedowSkarbowychExWUS_v8-0E`.

## PIT-28(28) — ryczałt od przychodów ewidencjonowanych, wzór 1-1E (od 2026)

Wzór z crd.gov.pl (`http://crd.gov.pl/wzor/2026/09/14/14369/`, `schemat.xsd` i `wyr.xml` pobrane 16.12.2026). Wybór za właściciela: wzór 14369 z 14.09.2026, nie 14364 z 10.09.2026 (ten sam formularz, późniejsza wersja; 14364 nie jest w repo). Wyróżnik `wyr.xml` podaje `WaznoscWzoru` od 2026-06-10 i opis „PIT-28(28) ZEZNANIE O WYSOKOŚCI UZYSKANEGO PRZYCHODU, WYSOKOŚCI DOKONANYCH ODLICZEŃ I NALEŻNEGO RYCZAŁTU OD PRZYCHODÓW EWIDENCJONOWANYCH”, podstawa prawna: ustawa o zryczałtowanym podatku (Dz.U. 2025 poz. 843, z 2026 poz. 779). `kodSystemowy="PIT-28 (28)"`, `wersjaSchemy="1-1E"`, `Rok` z `minInclusive` 2026, więc za 2027 r. wzoru w programie nie ma i XML odmawia.

Import domknięty: schemat główny wskazuje PIT/O(31) Z28 i PIT-28/B(20) (wspólnicy spółki cywilnej) oraz wspólne importy, które były już w katalogu i są bajt w bajt równe (`cmp`): `PIT_D(31)_Z_v2-0E.xsd`, `PIT-2K(9)_Z_v3-0E.xsd`, `ORD-ZU(3)_v12-0E.xsd`, `KodyUrzedowSkarbowychExWUS_v8-0E.xsd`, `KodyKrajow_v14-0E.xsd`, `KodyWalut_v2-0E.xsd`, `StrukturyDanych_v12-0E.xsd`. Program nie składa PIT/O ani PIT-28/B, więc te załączniki w XML nie występują; schematy są potrzebne tylko do kompilacji.

Zdalne odwołania rozwiązują się lokalnie przez `uri_mapper` (`core/xsd.py`), bez sieci.

| Plik | `targetNamespace` | Pobrano z | SHA-256 |
|---|---|---|---|
| `PIT-28(28)_v1-1E_schemat.xsd` | `http://crd.gov.pl/wzor/2026/09/14/14369/` | `http://crd.gov.pl/wzor/2026/09/14/14369/schemat.xsd` | `ab3f294489360ce4b7a251542083b75161109018bf4a24e67ee1a6dffa5c1c33` |
| `PIT_O(31)_Z28_v1-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO28/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/24/eD/PITO28/PIT_O(31)_Z28_v1-0E.xsd` | `2d5090dff719b4701a89483d6248c2275abb713984e969ccd0a8a167984b7300` |
| `PIT-28_B(20)_Z_v2-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PIT28B/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/08/27/eD/PIT28B/PIT-28_B(20)_Z_v2-0E.xsd` | `2c050150d3fe806d3837338a477a1ab849ab95a4ed27ca3f5a4da56af9b5b860` |

## CIT-8E(5) — deklaracja ryczałtu od dochodów spółek (estoński CIT)

| Plik | `targetNamespace` | Pobrano z | Data | Powód obecności |
|---|---|---|---|---|
| `CIT-8E(5)_v1-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2026/10/22/14411/` | `http://crd.gov.pl/wzor/2026/10/22/14411/schemat.xsd` (wzór 2026/10/22/14411; `wyroznik.xml`: wzór stosuje się do dochodów w roku podatkowym rozpoczętym po 31.12.2026) | 16.12.2026 | Walidacja XML deklaracji CIT-8E przed zapisem pliku (`podatki/cit8e_xml.py`). Plik bez edycji, końce linii LF jak w źródle. SHA-256: `92150e7e8afa3b9f56d0cffb0cffedfda6f124ca25eea06dcf90b3dd6294d8c7`. |
| `CIT_EZ(3)_Z_v3-0E.xsd` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/07/eD/CITEZ/` | `http://crd.gov.pl/xml/schematy/dziedzinowe/mf/2026/10/07/eD/CITEZ/CIT_EZ(3)_Z_v3-0E.xsd` (import schematu CIT-8E, załącznik CIT/EZ) | 16.12.2026 | Import schematu CIT-8E, bez którego walidacja nie przechodzi offline. Bajt w bajt z adresu importu. SHA-256: `1fa17011e47b6875d7065b89ddf95af03cdd6dba3cf6cf61d989a8caef09b11c`. Importy `StrukturyDanych_v12-0E`, `KodyUrzedowSkarbowych_v8-0E`, `KodyKrajow_v14-0E` i `ORD-ZU(3)_v12-0E` są w repo i mają te same sumy co pliki pobrane z adresów importu schematu CIT-8E. |

Przed rokiem podatkowym 2027 sprawdź, czy MF nie wydał nowego wzoru CIT-8E. Nowy wzór to nowy plik obok tego, nie podmiana.

## PIT-8AR(14) — roczna deklaracja o zryczałtowanym podatku płatnika, wzór 1-0E (od dochodów 2024)

Wzór z crd.gov.pl (`http://crd.gov.pl/wzor/2024/10/10/13525/`, `schemat.xsd` pobrany 16.12.2026). Wyróżnik 13525 podaje wariant 14 i zastosowanie do dochodów od 1 stycznia 2024 r., podstawa: art. 45b ust. 1 pkt 1 ustawy o PIT. `kodSystemowy` w schemacie to „PT-8AR (14)”, tak jak go podaje wzór.

Przeszukano wyróżniki CRD od ID 11487 do 14459 (od 15.04.2022 do 16.12.2026), bez luk w zakresie. PIT-8AR są tam cztery razy: ID 11486 (wariant 12, 15.04.2022), ID 12088 (wariant 12 powtórnie, 18.01.2023), ID 12979 (wariant 13, 08.11.2023) i ID 13525 (wariant 14, 10.10.2024). Od 10.10.2024 do 16.12.2026 nowego wzoru nie ma. Strona podatki.gov.pl z listą „Struktury dokumentów XML” kończy PIT-8AR na wariancie 12 i jest archiwum, więc nie jest źródłem wariantu. Wybór za właściciela: wariant 14 (ID 13525), bo to najnowszy wzór w CRD.

Schemat importuje `ORD-ZU(3)_v10-0E.xsd`, `StrukturyDanych_v12-0E.xsd` i `KodyUrzedowSkarbowych_v8-0E.xsd`. Wszystkie są w repo i są bajt w bajt równe z CRD (`cmp`), więc nie zostały dodane drugi raz. Zdalne odwołania rozwiązują się lokalnie przez `uri_mapper`.

| Plik | `targetNamespace` | Pobrano z | SHA-256 |
|---|---|---|---|
| `PIT-8AR(14)_v1-0E_schemat.xsd` | `http://crd.gov.pl/wzor/2024/10/10/13525/` | `http://crd.gov.pl/wzor/2024/10/10/13525/schemat.xsd` | `e77eb4329a3c3600c37e4c577fe00909d17be9f4c9bd541cd1f9df9bba118829` |
