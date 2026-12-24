<p align="center">
  <img src="docs/logo.svg" alt="" width="88" height="88">
</p>

<h1 align="center">eLiczydło</h1>

<p align="center">
  <strong>Otwarty program księgowy dla polskich małych firm.</strong><br>
  Faktury w KSeF, JPK_V7M, KPiR dla jednoosobowej działalności i pełna księgowość spółki z o.o.,<br>
  w oknie na Windows i Linuksie albo w przeglądarce.
</p>

<p align="center">
  <a href="https://eliczydlo.pl">Strona</a> ·
  <a href="docs/INSTALACJA-WINDOWS.md">Instalacja na Windows</a> ·
  <a href="docs/INSTALACJA-LINUX.md">Instalacja na Linuksie</a> ·
  <a href="docs/INSTALACJA-SERWERA.md">Instalacja na serwerze</a> ·
  <a href="#zrzuty-ekranu">Zrzuty ekranu</a> ·
  <a href="CHANGELOG.md">Historia zmian</a> ·
  <a href="LICENSE">Licencja MIT</a>
</p>

<p align="center">
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/tests.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/tests.yml/badge.svg" alt="Testy"></a>
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/instalator-windows.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/instalator-windows.yml/badge.svg" alt="Instalator Windows"></a>
  <a href="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/serwer.yml"><img src="https://github.com/maciejdrazkowski/eliczydlo/actions/workflows/serwer.yml/badge.svg" alt="Instalacja serwera"></a>
</p>

<p align="center">
  <a href="docs/zrzuty/okno-01-pulpit.png"><img src="docs/zrzuty/okno-01-pulpit.png" alt="Okno eLiczydła: pulpit fikcyjnej firmy z siedmioma krokami rozliczenia miesiąca i najbliższymi terminami ustawowymi" width="860"></a>
</p>

## W skrócie

- **Trzy formy prawne:** jednoosobowa działalność (KPiR, PIT liniowy, skala i ryczałt), spółka cywilna i spółka z o.o. (księgi handlowe, CIT).
- **Trzy wejścia, jedna logika:** okno na Windows i Linuksie, strona w przeglądarce i wiersz poleceń wołają te same funkcje.
- **Dane u Ciebie:** baza SQLite leży na Twoim komputerze albo serwerze, a z urzędami program łączy się na Twoje polecenie. Pobieranie faktur z KSeF według harmonogramu włącza administrator serwera.
- **Bez zgadywania:** gdy brakuje wymaganej wartości, program się zatrzymuje i mówi czego. KSeF działa domyślnie w środowisku testowym.

Program jest jednostanowiskowy. Dane w tym repozytorium (firmy, NIP, adresy, rachunki, numery faktur) są fikcyjne.

## Co robi

- **Faktury:** wystawianie w FA(3) i wysyłka do KSeF, korekty, faktury cykliczne i pobieranie faktur zakupu.
- **VAT:** rejestry sprzedaży i zakupu, miesięczny JPK_V7M i kwartalny JPK_V7K, procedury OSS i IOSS.
- **Działalność jednoosobowa:** księga przychodów i rozchodów, remanenty, środki trwałe, zaliczki i zeznania PIT.
- **Spółka z o.o.:** plan kont, dziennik, rozrachunki, amortyzacja, sprawozdanie finansowe, zaliczki CIT i CIT-8.
- **ZUS i płace:** deklaracja DRA i zgłoszenia w pliku KEDU, listy płac, PIT-4R i PIT-11.
- **Bank i terminy:** import wyciągów, lista „Do zapłaty”, prognoza gotówki i skrzynka z terminami ustawowymi.
- **Kopie zapasowe** razem z próbnym odtworzeniem.

Każdą funkcję z poleceniami i przepisami opisuje [`docs/FUNKCJE.md`](docs/FUNKCJE.md).

## Czego nie robi

- Nie udziela porad podatkowych i nie zastępuje księgowego.
- Nie składa wniosków ani pism w urzędzie, tylko prowadzi ich rejestr.
- JPK_PKPiR i JPK_ST zapisuje do pliku, ale ich nie wysyła.
- Nie wysyła faktur przez PEF ani Peppol i nie ma modułu kasy.

Gdy program zna przypadek, ale nie umie go policzyć, odmawia i podaje przepis. Pełna lista: [`docs/FUNKCJE.md`](docs/FUNKCJE.md#czego-program-nie-robi).

## Zrzuty ekranu

<table>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-03-faktury-sprzedazy.png"><img src="docs/zrzuty/okno-03-faktury-sprzedazy.png" alt="Faktury sprzedaży w oknie" width="400"></a><br><sub>Okno: faktury sprzedaży ze statusem wysyłki i numerem KSeF.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-07-podatki.png"><img src="docs/zrzuty/okno-07-podatki.png" alt="Podatki" width="400"></a><br><sub>Okno: zaliczka na PIT z opisem, skąd się wzięła.</sub></td>
</tr>
<tr>
<td width="50%" valign="top"><a href="docs/zrzuty/okno-11-dziennik-spolki.png"><img src="docs/zrzuty/okno-11-dziennik-spolki.png" alt="Dziennik spółki" width="400"></a><br><sub>Okno: dziennik spółki z o.o.</sub></td>
<td width="50%" valign="top"><a href="docs/zrzuty/strona-02-pulpit.png"><img src="docs/zrzuty/strona-02-pulpit.png" alt="Pulpit strony" width="400"></a><br><sub>Strona: pulpit z siedmioma krokami miesiąca.</sub></td>
</tr>
</table>

Pozostałe zrzuty okna, strony i pracy z księgą na serwerze: [`docs/ZRZUTY.md`](docs/ZRZUTY.md).

## Instalacja

- **Windows:** instalator `.exe`, bez Pythona i bez uprawnień administratora: [`docs/INSTALACJA-WINDOWS.md`](docs/INSTALACJA-WINDOWS.md).
- **Linux (Ubuntu, Kubuntu):** paczka z wydania albo skrypt ze źródeł, bez roota: [`docs/INSTALACJA-LINUX.md`](docs/INSTALACJA-LINUX.md).
- **Własny serwer:** strona w przeglądarce, kopie zapasowe i pobieranie z KSeF według harmonogramu: [`docs/INSTALACJA-SERWERA.md`](docs/INSTALACJA-SERWERA.md). Okno na komputerze może pracować z księgą na tym serwerze.
- **Ze źródeł:** Python 3.14, konfiguracja i pierwsze polecenia: [`docs/URUCHOMIENIE.md`](docs/URUCHOMIENIE.md).
- **Serwer MCP do odczytu** dla klientów MCP: [`docs/MCP-ODCZYT.md`](docs/MCP-ODCZYT.md).

Instrukcje instalacji sprawdza GitHub Actions na czystych maszynach.

## Bezpieczeństwo danych

Przed operacją na prawdziwej bazie zrób zrzut (`backup zrzut`). KSeF w środowisku `prod` przyjmuje faktury nieodwołalnie. Lukę w zabezpieczeniach zgłoś prywatnie, według [`SECURITY.md`](SECURITY.md).

## Pomoc i rozwój

- **Błąd albo pomysł:** zgłoszenie na GitHubie. Zgłoszenia są publiczne, więc nie wklejaj NIP-u, kwot ani faktur, tylko zmyślony przykład.
- **Pytanie o własne podatki:** Krajowa Informacja Skarbowa albo księgowy.
- **Chcesz pomóc:** jak uruchomić testy i przygotować zmianę, opisuje [`CONTRIBUTING.md`](CONTRIBUTING.md), a zasady pracy nad kodem [`AGENTS.md`](AGENTS.md).
- **Historia zmian:** [`CHANGELOG.md`](CHANGELOG.md).

## Licencja

MIT, pełny tekst w pliku `LICENSE`. Program wolno używać, zmieniać, rozpowszechniać i sprzedawać, także w programach zamkniętych, pod warunkiem dołączenia informacji o prawach autorskich i tekstu licencji. Program jest bez gwarancji.

**Program nie zastępuje księgowego ani doradcy podatkowego: za deklaracje, faktury i wpłaty odpowiada ten, kto je składa i wysyła, więc przed wysyłką do urzędu sprawdź wynik.**
