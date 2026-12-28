# vat_ue

Informacja podsumowująca VAT-UE i korekta VAT-UEK z rejestrów VAT: sprzedaży, nabyć, przemieszczeń i call-off
(art. 100 ust. 1 pkt 1, 2, 4 i 5, art. 100 ust. 3, art. 101 ustawy o VAT).
Moduł zbiera stan z rejestrów VAT, buduje plik XML, sprawdza go
wzorcem XSD i zapisuje. **Program nie wysyła niczego**: VAT-UE nie idzie
przez bramkę JPK ani e-Deklaracje (bramka `edeklaracje` obsługuje tylko
PIT-36L), plik składa właściciel w e-formularzu MF albo w e-Urzędzie
Skarbowym, a złożenie odnotowuje w programie.

## Z czego się składa

| Plik | Odpowiada za |
|---|---|
| `dane.py` | Zbieranie pozycji z rejestru sprzedaży (`rejestr_vat_sprzedaz` złączony z `faktura_sprzedazy`), nabyć, przemieszczeń i call-off; okres korekty z korzenia łańcucha `koryguje_fakture_id`; odmowy |
| `model.py` | Klucz pozycji (grupa, kraj, numer VAT UE, flaga), zaokrąglenie do pełnych złotych, różnica stanów BYŁO/JEST |
| `xml.py` | Budowa XML VAT-UE(5) v2-0E i VAT-UEK(5) v2-1E; każdy dokument przechodzi `WalidatorXSD` przed zwróceniem bajtów |

Warstwa usług, którą wołają CLI (`vat-ue generuj|zloz|lista|odnotuj-call-off`),
ekran w oknie i strona — ta sama funkcja przez `klienci.polecenia` —
jest w `uslugi/vat_ue.py`. Termin i pozycja skrzynki pracy: `uslugi/skrzynka.py`
(`_pozycje_vat_ue`) i `terminarz/model.py` (`REGULA_VAT_UE`, `termin_vat_ue`).

## Grupy i flagi

Grupa1 (WDT, art. 42) i Grupa3 (usługi art. 28b na rzecz podatnika z UE)
pochodzą wprost z kolumn rejestru: `k_21` (0 WDT) i `k_12` (np II) przy
nabywcy o rodzaju `vat_ue`. WDT i usługa art. 28b wchodzą do informacji
TYLKO przy nabywcy z numerem VAT UE z innego państwa UE — to reguła tego
modułu (`vat_ue.dane`), zgodna z poprawką po stronie faktur (np II tylko
przy `rodzaj_id == "vat_ue"`). Flaga pozycji: `0` usługa, `1` zwykła WDT,
`2` WDT z pośrednikiem (transakcja trójstronna z art. 136, pole P_Dd = 2). WDT bez zapisanego dowodu wywozu nie wchodzi do informacji (wyjątek: pośrednik), a program pokazuje ją w ostrzeżeniach. Po wpisaniu dowodu pozycja wchodzi do informacji za okres obowiązku podatkowego; jeśli ta informacja była już złożona, idzie korektą VAT-UEK (sekcja Korekta).

Kwoty są w pełnych złotych (`TKwotaC` to `xsd:integer`), a zaokrąglenie
następuje RAZ na sumie kontrahenta — nie suma zaokrągleń pojedynczych
faktur. Pozycja zaokrąglona do zera wypada z informacji i trafia do
ostrzeżeń (nie znika po cichu).

## Korekta (VAT-UEK)

Korekta liczy różnicę względem ostatnio ZŁOŻONEJ informacji: BYŁO zapisane
w rejestrze złożeń (odnotowanie `vat-ue zloz` po skrócie sha256 pliku),
JEST policzony z rejestru sprzedaży. Okres korekty to okres transakcji
PIERWOTNEJ — korzeń łańcucha `koryguje_fakture_id` — nie miesiąc wystawienia
korekty. Okresów sprzed programu nie da się skorygować w programie: nie ma ręcznego wpisu BYŁO (odnotować można tylko plik wygenerowany przez program). Taką korektę składa się poza programem.

Odmowy (wyjątek `VatUeError`, nie cicha pozycja):

* WDT bez numeru VAT UE nabywcy albo nabywca z polskim numerem VAT UE;
* ujemna suma kontrahenta (zmniejszenie idzie VAT-UEK za okres pierwotny);
* korekta bez złożonej informacji za okres pierwotny;
* odnotowanie złożenia skrótem, którego plik nie wyszedł z programu;
* korekta, której korzeń nie ma wiersza w rejestrze;
* korekta VAT-UEK pozycji call-off (grupa 4): program jej nie robi. Sama zmiana call-off to odmowa z listą i kodem; zmiana mieszana to plik bez grupy 4 z ostrzeżeniem. Korektę CO składa się poza programem i odnotowuje `vat-ue odnotuj-call-off --okres RRRR-MM --potwierdzam KOD` (okno i strona: „Odnotuj korektę call-off”); KOD to kod listy z odmowy, ostrzeżenia albo `vat-ue odnotuj-call-off` bez flagi.

## Termin

25. dzień miesiąca następującego po miesiącu, w którym powstał obowiązek
podatkowy — art. 100 ust. 3 ustawy o VAT (Dz.U. 2026 poz. 1263):
„Informacje podsumowujące składa się za okresy miesięczne, za pomocą środków
komunikacji elektronicznej, w terminie do 25. dnia miesiąca następującego
po miesiącu, w którym: 1) powstał obowiązek podatkowy z tytułu dokonania
transakcji, o których mowa w ust. 1 pkt 1–4". Dzień wolny przesuwa termin
na następny dzień po dniach wolnych — art. 12 § 5 Ordynacji podatkowej
(Dz.U. 2026 poz. 622, t.j., ze zm. z Dz.U. 2026 poz. 846, od 1.10.2026): „Jeżeli ostatni dzień terminu do wykonania czynności przypada na
sobotę lub dzień ustawowo wolny od pracy, za ostatni dzień terminu uważa
się następny dzień po dniu lub dniach wolnych od pracy, chyba że ustawy
podatkowe stanowią inaczej"; ustawa o VAT wyjątku dla art. 100 ust. 3 nie
przewiduje (przykład z testów: 25.10.2026 to niedziela, więc skrzynka
pokazuje 26.10.2026). Skrzynka pracy pokazuje pozycję `vat-ue:<okres>`
dopóki informacja nie jest odnotowana jako złożona.

Korektę reguluje art. 101 ustawy o VAT: „W przypadku stwierdzenia
jakichkolwiek błędów w złożonej informacji podsumowującej podmiot, który
złożył informację podsumowującą, jest obowiązany złożyć niezwłocznie
korektę tej informacji za pomocą środków komunikacji elektronicznej."

## Schematy i poza zakresem

Wzory VAT-UE(5) v2-0E i VAT-UEK(5) v2-1E wraz z zależnościami leżą
w `core/schematy_xsd/` — źródło, daty pobrania i powody obecności opisuje
README tamże. WNT (Grupa2) idzie z rejestru nabyć (`rejestr_vat/nabycie.py`),
P_Nd zawsze 1 (program nie prowadzi trójstronnych nabyć). Poza zakresem modułu:
call-off stock (Grupa4) — ten moduł nie prowadzi rejestru wysyłek. Pozycje grupy 4 (wysyłka z flagą 1, powrót z flagą 2) czyta `vat_ue.dane` z `rejestr_vat_call_off` i zdarzeń wysyłki.
