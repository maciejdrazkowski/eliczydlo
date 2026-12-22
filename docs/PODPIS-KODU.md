# Polityka podpisu kodu i prywatności

## Stan podpisu

Instalator Windows (`eliczydlo-<wersja>-instalator.exe` w [wydaniach](https://github.com/maciejdrazkowski/eliczydlo/releases)) nie jest dziś podpisany kodem, więc Windows pokazuje ostrzeżenie SmartScreen. Projekt ubiega się o darmowy podpis kodu dla projektów otwartych w [SignPath Foundation](https://signpath.org). Po przyznaniu podpisu w tym miejscu i na stronie [eliczydlo.pl](https://eliczydlo.pl) pojawi się dopisek SignPath, a wydawcą widocznym w Windows będzie SignPath Foundation.

## Co jest podpisywane

Wyłącznie instalator zbudowany przez GitHub Actions (`.github/workflows/instalator-windows.yml`) z tagu `v*` tego repozytorium, z kodu w tym repozytorium. Pliki zbudowane poza GitHub Actions, na komputerze autora albo z cudzych gałęzi, nie są podpisywane.

## Role

| Rola | Kto |
|---|---|
| Autor (commit do `main`) | właściciel repozytorium, [@maciejdrazkowski](https://github.com/maciejdrazkowski) |
| Recenzent (zmiany od osób spoza projektu) | właściciel repozytorium |
| Zatwierdzający (każde żądanie podpisu) | właściciel repozytorium |

Wszystkie konta z prawem zapisu do repozytorium mają włączone uwierzytelnianie dwuskładnikowe. Każde wydanie zatwierdza się ręcznie przed podpisaniem.

## Prywatność

Program nie wysyła autorom żadnych danych: nie ma telemetrii ani analityki. Łączy się z usługami publicznymi (KSeF, bramka JPK i e-Deklaracje Ministerstwa Finansów, biała lista podatników VAT, kursy NBP, rejestr REGON, VIES) oraz z serwerem poczty i chmurą kopii wskazanymi przez użytkownika, tylko na jego polecenie albo według harmonogramu, który sam włączył (na serwerze albo w Harmonogramie zadań Windows). Jedyne połączenie z autorami to zapytanie do GitHub Releases o najnowsze wydanie (`aktualizacja sprawdz`, przycisk w oknie i na stronie): powstaje na polecenie użytkownika, a przy starcie tylko wtedy, gdy w `config.toml` ustawi `[aktualizacja] sprawdzaj_przy_starcie = true` (domyślnie wyłączone). Zapytanie nie niesie danych firmy. Kopie zapasowe trafiają tylko tam, gdzie wskaże je użytkownik, i są szyfrowane przed wysłaniem. Strona eliczydlo.pl nie używa ciasteczek ani analityki.
