# Moduł zus

Pliki KEDU 5.7 dla ZUS i terminy zgłoszeń do ubezpieczeń. Wzory dokumentów są w rozporządzeniu
Ministra Rodziny, Pracy i Polityki Społecznej z 9.04.2026 (Dz.U. 2026 poz. 518), schemat w
`core/schematy_xsd/kedu_5_7.xsd`.

## Moduły

- `kedu.py`: deklaracja DRA za miesiąc (`buduj_xml`), w styczniu i w pierwszym miesiącu Małego ZUS Plus blok ZUSDRA2 (DRA cz. II, `DaneDraCz2`), zgłoszenia osobowe ZUA i ZZA
  (`buduj_zgloszenie_xml`), wyrejestrowanie ZWUA (`buduj_wyrejestrowanie_xml`), zgłoszenie płatnika
  ZPA (`buduj_zgloszenie_platnika_xml`), terminy (`termin_zgloszenia`, `termin_wyrejestrowania`).
- `kedu_platnika.py`: deklaracja DRA płatnika z pracownikami i imienne raporty RCA. Gdy właściciel JDG jest na Małym ZUS Plus w styczniu albo w pierwszym miesiącu tej formy, ten sam plik niesie ZUSRCA2 (RCA cz. II, `DaneDraCz2`, art. 18c ust. 9 pkt 1 u.s.u.s.) zamiast ZUSDRA2: osoby zgłoszone raportują w RCA, a DRA cz. II tylko dla właściciela bez osób (pkt 2, art. 47 ust. 2).

## Zgłoszenie osobowe (ZUA, ZZA)

`buduj_zgloszenie_xml(rodzaj, osoba, kod_tytulu, data_powstania, *, nip_platnika, producent,
symbol, wersja, katalog_xsd)` zwraca bajty KEDU z jednym zgłoszeniem:

- `rodzaj`: `"ZUA"` (zgłoszenie do ubezpieczeń społecznych i zdrowotnego) albo `"ZZA"` (do
  ubezpieczenia zdrowotnego);
- `osoba`: `OsobaZgloszenia` (PESEL, nazwisko, imię, data urodzenia); PESEL jest sprawdzany
  cyfrą kontrolną i datą urodzenia;
- `kod_tytulu`: sześć cyfr kodu tytułu ubezpieczenia (załącznik nr 24 do DU/2026/518), np.
  `"011000"`;
- `data_powstania`: data powstania obowiązku ubezpieczenia, zapisywana w bloku I p3;
- `nip_platnika`: NIP płatnika składek (blok II), `producent`, `symbol` i `wersja` to dane
  programu w nagłówku KEDU.

Plik przechodzi walidację `kedu_5_7.xsd` przed zwróceniem. Niezgodny plik nie powstaje i funkcja
zgłasza błąd z kodem `zus.zgloszenie_niezgodne_z_schematem`.

Blok IV (dane osobowe) i pola klasyfikacji zgłoszenia (I p1, p2) nie są wypełniane. Schemat ich
nie wymaga, a program nie ma źródła ich wartości.

Umowa o dzieło (RUD) jest odmawiana kodem `zus.zgloszenie_brak_wzoru`: schemat `kedu_5_7.xsd` nie ma
typu RUD. Komunikat podaje kanał według zus.pl: formularz do wypełnienia i wydruku z PDF oraz na
eZUS.

## Wyrejestrowanie (ZWUA)

`buduj_wyrejestrowanie_xml(osoba, kod_tytulu, ostatni_dzien_tytulu, kod_przyczyny, *, nip_platnika,
producent, symbol, wersja, katalog_xsd)` zwraca bajty KEDU z ZWUA:

- `ostatni_dzien_tytulu`: ostatni dzień tytułu do ubezpieczeń. Wyrejestrowanie idzie z dniem
  następnym (poradnik ZUS ZWUA, przykład: zatrudniony do 12.01.2019 r., wyrejestrowany z dniem
  13.01.2019 r.), więc blok IV p2 dostaje dzień późniejszy;
- `kod_przyczyny`: kod z `KODY_PRZYCZYN_WYREJESTROWANIA` (blok IV p3, wykaz z załącznika nr 24 do
  DU/2026/518, pkt VII): 100 ustanie tytułu, 500 zgon, 600 inna, 700 zawieszenie działalności,
  750 zawieszenie statusu marynarza, 800 przejście zakładu pracy. Program nie wybiera przyczyny;
- kod tytułu z grupy 01 (pracownik) odmawia kodem `zus.zgloszenie_brak_bloku_v`: blok V (rozwiązanie
  stosunku pracy) nie jest wypełniany.

Termin zgłoszenia wyrejestrowania liczy `termin_wyrejestrowania(ostatni_dzien_tytulu, opis)`: 7 dni od
ostatniego dnia tytułu. Ustawa (art. 36 ust. 11 ustawy o systemie ubezpieczeń społecznych) liczy od
zaistnienia faktu wygaśnięcia tytułu bez wskazania dnia, więc wybrano wcześniejszy z dopuszczalnych
terminów.

## Zgłoszenie płatnika (ZPA)

`buduj_zgloszenie_platnika_xml(*, nazwa, nip_platnika, wpis, data_powstania_skladek, producent,
symbol, wersja, katalog_xsd)` zwraca bajty KEDU ze zgłoszeniem spółki wpisanej do KRS:

- `wpis`: `WpisRejestrowy` (data wpisu, numer KRS z 10 cyfr, nazwa organu rejestrowego) do bloku III
  p6 do p8;
- `data_powstania_skladek`: blok III p9, „Data powstania obowiązku opłacania składek” z formularza
  ZUS ZPA (zus.pl, wzór `zpa.pdf`).

Bloku III p2 do p4 (jednostka budżetowa, zakład budżetowy, organ założycielski) generator nie
wypełnia. ZUS przygotowuje ZPA spółki sam na podstawie danych z KRS (zus.pl, zgłoszenie spółki KRS);
zgłoszenie z tego modułu jest potrzebne tylko wtedy, gdy płatnik składa je sam.

## Termin zgłoszenia

`termin_zgloszenia(data_powstania, opis)` zwraca parę `(data, opis)`: 7 dni od daty powstania
obowiązku (art. 36 ust. 4 ustawy o systemie ubezpieczeń społecznych). Termin nie przesuwa się na
dzień roboczy, więc para idzie do `terminarz.najblizsze(terminy_jednorazowe_nieprzesuwane=...)`.
Przykład: umowa od 4.01.2027 daje termin 11.01.2027; od 2.01.2027 daje 9.01.2027, sobota, która
zostaje bez przesunięcia.

## Klienci

Generator nie ma polecenia CLI, ekranu ani strony. Wołają go kroki, które wypełniają zgłoszenia
z kartoteki: zgłoszenie współwłaściciela JDG, zgłoszenie przy zmianie tytułu i zgłoszenie przy
likwidacji spółki.
