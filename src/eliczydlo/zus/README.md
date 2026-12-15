# Moduł zus

Pliki KEDU 5.7 dla ZUS i terminy zgłoszeń do ubezpieczeń. Wzory dokumentów są w rozporządzeniu
Ministra Rodziny, Pracy i Polityki Społecznej z 9.04.2026 (Dz.U. 2026 poz. 518), schemat w
`core/schematy_xsd/kedu_5_7.xsd`.

## Moduły

- `kedu.py`: deklaracja DRA za miesiąc (`buduj_xml`), zgłoszenia osobowe ZUA i ZZA
  (`buduj_zgloszenie_xml`), termin zgłoszenia (`termin_zgloszenia`).
- `kedu_platnika.py`: deklaracja DRA płatnika z pracownikami i imienne raporty RCA.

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

Odmowa z kodem `zus.zgloszenie_brak_wzoru`:

- ZWUA (wyrejestrowanie): wymaga kodu przyczyny z wykazu, którego program nie ma;
- ZPA (płatnik): pole III p9 ma nieustalone znaczenie;
- RUD (umowa o dzieło): brak typu w `kedu_5_7.xsd`.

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
