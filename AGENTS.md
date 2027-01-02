# eLiczydło: zasady pracy nad kodem

Program księgowy dla jednoosobowej działalności gospodarczej (KPiR, PIT liniowy i skala, VAT, JPK_V7M, KSeF, ZUS DRA) oraz dla spółki z o.o. (księgi handlowe, CIT). Opis dla użytkownika: `README.md`. Ten plik zbiera zasady dla każdego, kto zmienia program. Nową zasadę dopisujesz tutaj, razem z powodem. Plik ma najwyżej 200 linii.

Humanizer stosujesz na prozie zapisywanej dla człowieka albo innej sesji, w tym przy `memory_write`. Przed zadaniem wołasz `memory_recall`.

## Znaczniki
- `Powód`: powód reguły.
- Data: decyzja albo zdarzenie z tą datą.

## Spis treści
- [Reguły twarde][twarde]
- [Układ repozytorium](docs/reguly/uklad-repozytorium.md)
- [Testy i kontrola jakości](docs/reguly/testy-i-kontrola-jakosci.md)
- [Konwencje](docs/reguly/konwencje.md)
- [Dokumentacja](docs/reguly/dokumentacja.md)

## Zmieniasz → Najpierw przeczytaj

| Zmieniasz | Najpierw przeczytaj |
|---|---|
| układ repozytorium | `docs/reguly/uklad-repozytorium.md` |
| testy, kontrolę jakości | `docs/reguly/testy-i-kontrola-jakosci.md` |
| konwencje | `docs/reguly/konwencje.md` |
| dokumentację | `docs/reguly/dokumentacja.md` |
| deklaracje operacji, polecenia, spis kluczy | `docs/reguly/operacje.md` |
| wygląd, składniki, wzornik, straż wyglądu | `docs/reguly/wyglad.md` |
| reguły twarde | ten plik, [twarde] |

<a id="twarde"></a>
## Reguły twarde

1. **Żadne dane prawdziwe nie wchodzą do repozytorium.** Dotyczy to skanów, PDF, obrazów, dokumentów biurowych, baz, certyfikatów, tokenów, haseł, a także NIP, REGON, PESEL, numerów rachunków, numerów KSeF, adresów i nazwisk prawdziwych osób i firm. Dane testowe są fikcyjne. NIP, REGON, PESEL i IBAN mają poprawną sumę kontrolną tam, gdzie program ją sprawdza. `.gitignore` jest umową bezpieczeństwa, każdy nowy wyjątek ma komentarz z uzasadnieniem.
2. **Nie eksperymentuj na prawdziwej bazie.** Przed operacją na danych zrób zrzut (`backup zrzut`). Pracuj na kopii albo na bazie w katalogu tymczasowym. Skutki w urzędzie, w ZUS i w KSeF są nieodwracalne.
3. **Status na ekranie i w konsoli jest deklaracją, nie dowodem.** Dowodem jest wiersz w bazie, bajt w katalogu eksportu, wpis w `dziennik_zdarzen`, linia w logu albo wynik walidacji XSD.
4. **Okno i strona nie liczą niczego same.** Każdy przycisk i każdy POST woła tę samą funkcję co polecenie CLI (`klienci/polecenia.py` albo `uslugi.kolejka.zlec`). W nowym programie wspólną drogą jest `operacje/wykonanie.py`. Rozjazd okno, strona, CLI to defekt klienta. `web/` i `worker/` nie importują `sqlite3` ani `decimal`, szablony nie mają arytmetyki. Pilnują tego reguły w `src/tests/test_architektura.py`.
5. **Program nie zgaduje.** Brak stawek na rok albo brak wymaganego pola to zatrzymanie z komunikatem, nigdy wartość domyślna. Wypełniacz w polu, które trafia do urzędu, jest błędem.
6. **Dwa tory ksiąg, jeden predykat.** JDG prowadzi KPiR, spółka księgi handlowe. Nowe rozgałęzienie według formy prawnej to nowy wpis na listach reguł w `test_architektura.py`, nie `if` w kliencie.
7. **Produkcja jest osobnym środowiskiem.** KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie. Zmiana na serwerze (wdrożenie, konfiguracja, pliki danych) wymaga osobnej zgody właściciela serwera. Zgoda na poprzednią zmianę nie przechodzi na następną.
8. **Walidacja przed krokiem nieodwracalnym.** Wszystko, co może odmówić (kody GTU, sekcja `[faktura]` w configu, ograniczenie z art. 9a ustawy o PIT), sprawdza się przed rezerwacją numeru i wysyłką do KSeF. Kod biegnący po kroku KSeF zwraca odmowę wynikiem, nie wyjątkiem.
9. **Program jest dla jak największej liczby firm, nie dla jednej.** Funkcja, wartość domyślna, kolejność prac i przykład nie mogą zakładać formy prawnej, opodatkowania, statusu VAT ani branży konkretnego użytkownika. To, co zależy od firmy, wynika z jej konfiguracji i danych. Zmiana mówi wprost, których form dotyczy (JDG na KPiR, ryczałt, spółka cywilna, spółka z o.o., czynny i zwolniony z VAT) i co widzą pozostałe. Powód: rozwiązanie dopasowane do jednej firmy jest dla innych błędne albo bezużyteczne.
10. **Podpowiedź podatkowa jest pomocą, nie poradą.** Każdy ekran, wydruk i wynik CLI, który pokazuje warianty postępowania, ma stałe zastrzeżenie z jednego wspólnego szablonu: to nie jest porada podatkowa, prawna ani inwestycyjna, stan prawny jest na podaną datę, decyzję podejmuje użytkownik. Powód: program zna tylko dane z księgi, a nie całą sytuację.
11. **Przepis powołany w komentarzu ma stałą `Podstawa`.** Przepis powołany w komentarzu musi mieć stałą `Podstawa` w tym module, inaczej zmiana ustawy nie wskaże tego miejsca. Pilnuje tego `src/scripts/mapa_prawa.py --sprawdz`. Powód: mapa prawa szuka miejsc przez `Podstawa`, a komentarz jest dla człowieka.

## Moduły

- Układ repozytorium: `docs/reguly/uklad-repozytorium.md`
- Testy i kontrola jakości: `docs/reguly/testy-i-kontrola-jakosci.md`
- Konwencje: `docs/reguly/konwencje.md`
- Dokumentacja: `docs/reguly/dokumentacja.md`
