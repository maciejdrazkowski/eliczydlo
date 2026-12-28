"""Katalog terminów cyklicznych i jednorazowych + `najblizsze`. Pulpit GUI i CLI
czytają terminy z tego modułu, więc pokazują to samo.

Dwie reguły cykliczne co miesiąc (sekcja
"Cykliczne, co miesiąc"):
- do 20. dnia miesiąca: ZUS DRA z składką zdrowotną oraz (osobno)
  zaliczka PIT-36L za miesiąc poprzedni;
- do 25. dnia miesiąca: JPK_V7 i wpłata VAT za miesiąc poprzedni
  (dotyczy wyłącznie okresu, w którym podatnik jest czynnym podatnikiem
  VAT — ten moduł nie zna statusu VAT firmy, więc pokazuje termin
  zawsze, z zastrzeżeniem w opisie; decyzję, czy dotyczy, podejmuje
  człowiek, zgodnie z zasadą "program waliduje spójność, nie zastępuje
  osądu").

Jeden termin jednorazowy, wciąż aktualny na dzień pisania tego modułu:
JPK_PKPiR za 2026 r. do 30.04.2027.

Katalog jest KATALOGIEM, a nie listą: `najblizsze`
liczy ten zestaw terminów, który poda wołający, bo tylko on wie, jaką księgę
prowadzi podmiot. Reguła zaliczki CIT (art. 25 ust. 1a ustawy o CIT) leży tu
obok reguły ZUS/PIT-36L jako fakt kalendarzowy — moduł nie pyta, która z nich
dotyczy tej bazy, i nie wolno mu tego zapytać.

Przesunięcie terminu przypadającego w sobotę, niedzielę albo święto
ustawowe na najbliższy dzień roboczy — art. 12 § 5 Ordynacji podatkowej
(Dz.U. 2026 poz. 622), stosowany do składek przez art. 31 i art. 32 ust. 1
ustawy o systemie ubezpieczeń społecznych (Dz.U. 2026 poz. 1474) — patrz
`przesun_na_dzien_roboczy`.
"""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from eliczydlo.bledy import NieprawidloweDaneError
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz.swieta import swieta_ustawowe


@dataclass(frozen=True)
class Termin:
    """Jeden termin — cykliczny albo jednorazowy.

    `data` jest datą FAKTYCZNĄ (po ewentualnym przesunięciu z powodu
    weekendu/święta) — to ta data ma znaczenie prawne. `data_ustawowa`
    jest datą sprzed przesunięcia; równa `data`, gdy przesunięcia nie
    było. Pulpit GUI pokazuje `data`, ale `data_ustawowa` zostaje w
    strukturze, żeby dało się wyjaśnić różnicę bez ponownego liczenia.

    `naprawa` niesie polecenie odnotowania złożenia, gdy program dokumentu nie wytwarza
    (CIT-8, TPR, sprawozdanie). Podaje rodzaj i okres wprost, bo z tytułu terminu się ich nie odczyta."""

    data: date
    opis: str
    data_ustawowa: date
    naprawa: str | None = None


#: (dzień miesiąca, opis) — ZUS DRA i składka zdrowotna osoby opłacającej
#: składki wyłącznie za siebie: art. 47 ust. 1 pkt 4 ustawy o systemie
#: ubezpieczeń społecznych (t.j. Dz.U. 2026 poz. 1474, sprawdzone w ELI):
#: deklarację rozliczeniową przesyła się i składki opłaca
#: „do 20 dnia następnego miesiąca – dla pozostałych płatników składek”.
#: Przesunięcie na dzień roboczy składki zdrowotnej: art. 32 ust. 1 i art. 31
#: tej ustawy stosują do składek art. 12 § 5 Ordynacji podatkowej (t.j. Dz.U.
#: 2026 poz. 622), sprawdzone w ELI; `przesun_na_dzien_roboczy` to ta reguła.
#: Osobna pozycja od zaliczki PIT-36L, bo to dwa obowiązki w dwóch
#: urzędach, z osobnym śladem złożenia (rejestr `zlozenie`, kanał
#: `zus_dra`).
REGULA_DRA: tuple[str, str] = (
    rejestr_regul.DRA_DZIEN_POZOSTALI,
    "ZUS DRA i składka zdrowotna za poprzedni miesiąc",
)
#: (dzień miesiąca, opis) — ZUS DRA i RCA płatnika z OSOBOWOŚCIĄ PRAWNĄ:
#: art. 47 ust. 1 pkt 3 ustawy o systemie ubezpieczeń społecznych (t.j.
#: Dz.U. 2026 poz. 1474, sprawdzone w ELI; wcześniejszy tekst jednolity
#: poz. 199 wygasł 8.11.2026): deklarację rozliczeniową, imienne raporty
#: i składki przesyła się „do 15 dnia następnego miesiąca – dla płatników
#: składek posiadających osobowość prawną”; pkt 4 (dzień 20., jak
#: w `REGULA_DRA` wyżej) obejmuje pozostałych płatników. Przesunięcie na
#: dzień roboczy to ta sama reguła art. 12 § 5 Ordynacji podatkowej co przy
#: `REGULA_DRA` (komentarz tam).
#:
#: TO STAŁA KATALOGU, nie wybór: dzień wyłania się z OSOBOWOŚCI PRAWNEJ
#: płatnika, a nie z tego, jaką księgę prowadzi — działalność gospodarcza
#: prowadząca pełne księgi rachunkowe nadal składa do 20., spółka z o.o.
#: do 15. Tego wyboru tu nie ma, bo ten moduł nie pyta o cechy podmiotu;
#: dobór reguły robi warstwa usług (`uslugi.zus.regula_dra_terminu`).
REGULA_DRA_OSOBY_PRAWNEJ: tuple[str, str] = (
    rejestr_regul.DRA_DZIEN_OSOBY_PRAWNEJ,
    "ZUS DRA i RCA za poprzedni miesiąc",
)

#: (dzień miesiąca, opis) — zaliczka PIT-36L, art. 44 ust. 6 ustawy o PIT.
#: Miesięcznej deklaracji nie ma, obowiązkiem jest sama wpłata.
REGULA_ZALICZKA_PIT: tuple[str, str] = (
    rejestr_regul.ZALICZKA_PIT_DZIEN,
    "Zaliczka PIT za poprzedni miesiąc",
)

#: (dzień miesiąca, opis): wpłata na PFRON i deklaracja DEK-I-0 za poprzedni miesiąc, art. 49 ust. 2
#: ustawy o rehabilitacji (dzień 20 z rejestru). Art. 49 ust. 1 odsyła do ustawy o zobowiązaniach podatkowych
#: z 1980 r., której tekstu program nie ma. Przesunięcie na dzień roboczy przyjęto tak jak przy terminach
#: Ordynacji podatkowej (art. 12 § 5), bo ta sama reguła obowiązuje w programie dla wszystkich terminów.
REGULA_PFRON_WPLATA: tuple[str, str] = (
    rejestr_regul.PFRON_DZIEN_WPLATY,
    "Wpłata na PFRON i DEK-I-0 za poprzedni miesiąc",
)

#: (dzień miesiąca, opis) — zaliczka na podatek dochodowy od osób
#: prawnych, art. 25 ust. 1a ustawy o CIT: 20. dzień miesiąca
#: NASTĘPUJĄCEGO po okresie rozliczeniowym.
#:
# NIE JEST regułą cykliczną co miesiąc i od nie wolno jej
#: tak podawać: spółka na zaliczkach KWARTALNYCH płaci cztery razy w
#: roku, a które to miesiące, wie wyłącznie `podatki.cit
#: .miesiace_zaliczek` z kartoteki podatkowej. Ten moduł kartoteki nie
# zna i znać nie może, więc zostaje w nim sam DZIEŃ
#: miesiąca; miesiące wybiera `uslugi.skrzynka` i podaje gotowe terminy
#: jednorazowe.
REGULA_ZALICZKA_CIT: tuple[str, str] = (
    rejestr_regul.ZALICZKA_CIT_DZIEN,
    "Zaliczka CIT",
)

#: (dzień miesiąca, opis) — JPK_V7 i wpłata VAT; ten sam termin dla
#: każdego czynnego podatnika VAT, bez względu na to, jaką księgę
#: prowadzi.
REGULA_JPK_VAT: tuple[str, str] = (
    rejestr_regul.JPK_VAT_DZIEN,
    "JPK_V7 i wpłata VAT za poprzedni miesiąc (dotyczy okresu, w którym "
    "firma jest czynnym podatnikiem VAT)",
)

#: (dzień miesiąca, opis) — plik JPK_V7K za MIESIĄC 1 albo 2 kwartału
#: (ewidencja miesiąca; deklaracja kwartalna pójdzie dopiero w pliku za
#: ostatni miesiąc, art. 109 ust. 3c pkt 1 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263:
#: ewidencja do 25. dnia miesiąca następującego po każdym miesiącu kwartału).
#: Wpłata VAT w tych miesiącach NIE istnieje — przy kwartale jest JEDNA
#: wpłata za kwartał (art. 103 ust. 2, zaliczki miesięczne z ust. 2a-2g
#: uchylone) — dlatego reguła mówi tylko o pliku.
REGULA_JPK_V7K_EWIDENCJA: tuple[str, str] = (
    rejestr_regul.JPK_V7K_EWIDENCJA_DZIEN,
    "Plik JPK_V7K (ewidencja miesiąca kwartału) za poprzedni miesiąc — deklaracja "
    "kwartalna pójdzie w pliku za ostatni miesiąc kwartału (bez wpłaty VAT w tym "
    "miesiącu)",
)

#: (dzień miesiąca, opis) — plik JPK_V7K za OSTATNI miesiąc kwartału: plik
#: z deklaracją kwartalną PLUS jedyna wpłata VAT za kwartał (art. 109 ust. 3c
#: i art. 103 ust. 2 ustawy o VAT, t.j. Dz.U. 2026 poz. 1263).
REGULA_JPK_V7K_KWARTAL: tuple[str, str] = (
    rejestr_regul.JPK_V7K_KWARTAL_DZIEN,
    "Plik JPK_V7K z deklaracją kwartalną i wpłata VAT za kwartał — termin 25. dnia "
    "miesiąca następującego po kwartale",
)

#: (dzień miesiąca, opis) — VAT-UE, art. 100 ust. 3 ustawy o VAT: 25. dzień
#: miesiąca NASTĘPUJĄCEGO po miesiącu powstania obowiązku. Dotyczy miesiąca,
#: w którym były WDT albo usługi art. 28b na rzecz podatnika UE (program sprawdza
#: to w `uslugi.vat_ue`, nie w katalogu). Termin liczy `termin_vat_ue`.
REGULA_VAT_UE: tuple[str, str] = (
    rejestr_regul.VAT_UE_DZIEN,
    "VAT-UE za poprzedni miesiąc (WDT, usługi art. 28b na rzecz podatnika UE)",
)


def _liczba_z_rejestru(klucz: str, okres_od: date) -> int:
    """Dzień miesiąca albo liczba dni z rejestru dla terminu, wg reguły obowiązującej
    pierwszego dnia okresu, za który termin."""
    return int(rejestr_regul.wartosc(klucz, okres_od))


def dzien_terminu(regula: tuple[str, str], okres_od: date) -> int:
    """Dzień miesiąca terminu `regula` z rejestru na `okres_od` (pierwszy dzień okresu,
    za który termin). Przepis zmienia dzień, więc nie jest stałą modułu."""
    return _liczba_z_rejestru(regula[0], okres_od)


def _poczatek_okresu_przed(rok: int, miesiac: int) -> date:
    """Pierwszy dzień okresu, którego termin wypada w miesiącu `rok`-`miesiac`: okres to
    miesiąc poprzedni."""
    rok_o, miesiac_o = (rok - 1, 12) if miesiac == 1 else (rok, miesiac - 1)
    return date(rok_o, miesiac_o, 1)


def termin_vat_ue(okres: str) -> Termin:
    """Termin złożenia VAT-UE za `okres` ('RRRR-MM'): dzień `REGULA_VAT_UE`
    miesiąca następującego, przesunięty na dzień roboczy tak jak pozostałe
    terminy ustawowe (`przesun_na_dzien_roboczy`)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
    ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(rejestr_regul.VAT_UE_DZIEN, date(rok, miesiac, 1)))
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis=REGULA_VAT_UE[1],
        data_ustawowa=ustawowa,
    )

def dni_na_wycene_spisu(koniec_spisu: date) -> int:
    """Wycena spisu z natury: najpóźniej tyle dni od zakończenia spisu (§ 22 ust. 7 rozporządzenia
    o KPiR, DU/2025/1299). Liczba z rejestru na dzień zakończenia spisu, a nie dzień wyceny."""
    return _liczba_z_rejestru(rejestr_regul.WYCENA_SPISU_DNI, koniec_spisu)


#: Zaliczki PIT płatnika (art. 38 ust. 1, art. 42 ust. 1 ustawy o PIT, t.j. Dz.U. 2026
#: poz. 592): do 20. dnia miesiąca następującego po miesiącu wypłaty, na mikrorachunek
#: podatkowy. Dzień jest w rejestrze (`rejestr_regul.PIT4_DZIEN_ZALICZKI`); przesunięcie na
#: dzień roboczy jak przy pozostałych terminach ustawowych (`przesun_na_dzien_roboczy`).
def termin_viu_do(rok: int, kwartal: int) -> Termin:
    """Termin złożenia deklaracji VIU-DO za kwartał `kwartal` roku `rok` (art. 130c ust. 2
    ustawy o VAT): koniec miesiąca następującego po kwartale. Gdy ostatni dzień przypada na
    sobotę albo dzień ustawowo wolny, termin upływa również tego dnia (art. 130c ust. 3): nie
    przesuwa się na dzień roboczy."""
    miesiac = kwartal * 3 + 1
    rok_t, miesiac_t = (rok, miesiac) if miesiac <= 12 else (rok + 1, 1)
    ustawowa = date(rok_t, miesiac_t, calendar.monthrange(rok_t, miesiac_t)[1])
    return Termin(
        data=ustawowa,
        opis="deklaracja VIU-DO za kwartał (art. 130c ust. 2 ustawy o VAT)",
        data_ustawowa=ustawowa,
    )


def termin_ioss(rok: int, miesiac: int) -> Termin:
    """Termin złożenia deklaracji IOSS za miesiąc `miesiac` roku `rok` (art. 138g ust. 2 ustawy o VAT):
    koniec miesiąca następującego po miesiącu. Gdy ostatni dzień przypada na sobotę albo dzień ustawowo
    wolny, termin upływa również tego dnia (art. 138g ust. 3): nie przesuwa się na dzień roboczy."""
    rok_t, miesiac_t = (rok, miesiac + 1) if miesiac < 12 else (rok + 1, 1)
    ustawowa = date(rok_t, miesiac_t, calendar.monthrange(rok_t, miesiac_t)[1])
    return Termin(
        data=ustawowa,
        opis="deklaracja IOSS za miesiąc (art. 138g ust. 2 ustawy o VAT)",
        data_ustawowa=ustawowa,
    )


def termin_pit4(okres: str) -> Termin:
    """Termin wpłaty zaliczek PIT płatnika pobranych w miesiącu `okres` ('RRRR-MM',
    miesiąc wypłaty z zatwierdzonej listy)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
    ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(rejestr_regul.PIT4_DZIEN_ZALICZKI, date(rok, miesiac, 1)))
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis=(
            f"Zaliczki PIT od wynagrodżeń (PIT-4, art. 38 ust. 1 i art. 42 ust. 1 ustawy o PIT) za wypłaty {okres} — "
            "wpłata na mikrorachunek podatkowy"
        ),
        data_ustawowa=ustawowa,
    )


def termin_pit8ar_zlecen(okres: str) -> Termin:
    """Termin wpłaty zryczałtowanego podatku z zleceń 12 % (wiersz 6 PIT-8AR) pobranego przy wypłacie
    w miesiącu `okres` ('RRRR-MM'): 20. dnia miesiąca następującego (art. 42 ust. 1 ustawy o PIT), z tym
    samym dniem i przesunięciem na dzień roboczy co zaliczki PIT-4 (`termin_pit4`)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
    ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(rejestr_regul.PIT4_DZIEN_ZALICZKI, date(rok, miesiac, 1)))
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis=(
            f"Zryczałtowany podatek z zleceń 12 % (PIT-8AR, art. 30 ust. 1 pkt 5a i art. 42 ust. 1 ustawy o PIT) "
            f"za wypłaty {okres} — wpłata na mikrorachunek podatkowy"
        ),
        data_ustawowa=ustawowa,
    )


#: Wpłaty PPK (art. 28 ust. 4 ustawy o pracowniczych planach kapitałowych, t.j. Dz.U. 2026
#: poz. 192): do 15. dnia miesiąca następującego po miesiącu wypłaty, bo wpłaty oblicza się
#: i pobiera w terminie wypłaty (art. 28 ust. 3). Dzień jest w rejestrze (`rejestr_regul.PPK_WPLATY_DZIEN`);
#: przesunięcie na dzień roboczy jak przy pozostałych terminach ustawowych (`przesun_na_dzien_roboczy`).


def termin_wplat_ppk(okres: str) -> Termin:
    """Termin wpłat PPK od wypłat z miesiąca `okres` ('RRRR-MM'): 15. dnia miesiąca
    następującego, przesunięty na dzień roboczy."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
    ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(rejestr_regul.PPK_WPLATY_DZIEN, date(rok, miesiac, 1)))
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis=(
            f"Wpłaty PPK od wypłat za {okres}: pracodawcy i uczestnika do instytucji "
            "finansowej"
        ),
        data_ustawowa=ustawowa,
    )


def termin_zaliczki_za_okres(okres: str) -> Termin:
    """Termin wpłaty zaliczki PIT albo ryczałtu za `okres` (RRRR-MM): dzień z rejestru reguły
    `REGULA_ZALICZKA_PIT` w miesiącu następującym po okresie, po przesunięciu na dzień roboczy, tak jak
    w `wystapienia`. Zaliczka kwartalna ma okres ostatniego miesiąca kwartału, więc termin przypada po kwartale."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
    ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(REGULA_ZALICZKA_PIT[0], date(rok, miesiac, 1)))
    return Termin(data=przesun_na_dzien_roboczy(ustawowa), opis=REGULA_ZALICZKA_PIT[1], data_ustawowa=ustawowa)


def termin_zryczaltowanego_podatku(data_pobrania: date) -> Termin:
    """Wpłata zryczałtowanego podatku pobranego przy wypłacie dywidendy, zaliczki albo odsetek
    od pożyczki wspólnika (PIT art. 42 ust. 1): 20. dnia miesiąca następującego po miesiącu
    pobrania, z przesunięciem na dzień roboczy jak przy `termin_pit4`."""
    rok_t, miesiac_t = _nastepny_miesiac(data_pobrania.year, data_pobrania.month)
    dzien = _liczba_z_rejestru(
        rejestr_regul.PIT4_DZIEN_ZALICZKI, date(data_pobrania.year, data_pobrania.month, 1)
    )
    ustawowa = date(rok_t, miesiac_t, dzien)
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis=(
            f"Zryczałtowany podatek od wypłaty z {data_pobrania.strftime('%d.%m.%Y')} "
            "(dywidenda, zaliczka albo odsetki od pożyczki wspólnika): wpłata na mikrorachunek "
            "podatkowy"
        ),
        data_ustawowa=ustawowa,
    )


#: Zestaw liczony, gdy wołający nie poda własnego — DOKŁADNIE ten, który
#: liczył ten moduł przed rozgałęzieniem po formie prawnej. Domyślnik jest
#: tu ZGODNY z regułą „program nie zgaduje": nie zastępuje brakującej
#: danej wymyśloną wartością, tylko zachowuje zastane zachowanie jedynego
#: wołającego, który zestawu nie podaje (`uslugi.pulpit`). Wołający, który
#: rozgałęzia się po rodzaju prowadzonej księgi, MUSI podać zestaw jawnie:
#: robi to `uslugi.skrzynka._pozycje_terminow`.
_REGULY_CYKLICZNE: tuple[tuple[str, str], ...] = (
    REGULA_DRA,
    REGULA_ZALICZKA_PIT,
    REGULA_JPK_VAT,
)

def termin_zawiadomienia_kwartalnego(poczatek_kwartalu: date) -> Termin:
    """Zawiadomienie naczelnika US o przejściu na deklaracje kwartalne VAT (art. 99 ust. 3 pkt 1
    ustawy o VAT, t.j. Dz.U. 2026 poz. 1263): najpóźniej do 25. dnia drugiego miesiąca
    kwartału, za który po raz pierwszy będzie złożona kwartalna deklaracja. Przesunięcie na
    dzień roboczy jak przy pozostałych terminach ustawowych (`przesun_na_dzien_roboczy`).
    Dla podatnika na metodzie kasowej (art. 99 ust. 2) zawiadomienia nie ma."""
    ustawowa = date(
        poczatek_kwartalu.year,
        poczatek_kwartalu.month + 1,
        _liczba_z_rejestru(rejestr_regul.ZAWIADOMIENIE_KWARTALNE_VAT_DZIEN, poczatek_kwartalu),
    )
    return Termin(
        data=przesun_na_dzien_roboczy(ustawowa),
        opis="Zawiadomienie o kwartalnych deklaracjach VAT (art. 99 ust. 3 ustawy o VAT)",
        data_ustawowa=ustawowa,
    )


def przesun_na_dzien_roboczy(dzien: date) -> date:
    """Przesuwa `dzien` na najbliższy dzień roboczy, jeśli przypada w
    sobotę, niedzielę albo święto ustawowe.

    Brzmienie u źródła, tekst jednolity Ordynacji podatkowej (Dz.U. 2026
    poz. 622), art. 12 § 5: "Jeżeli ostatni dzień terminu do wykonania
    czynności przypada na sobotę lub dzień ustawowo wolny od pracy, za
    ostatni dzień terminu uważa się następny dzień po dniu lub dniach
    wolnych od pracy, chyba że ustawy podatkowe stanowią inaczej."
    Składki na ubezpieczenia społeczne i zdrowotne: art. 32 ust. 1 i art. 31
    ustawy o systemie ubezpieczeń społecznych (Dz.U. 2026 poz. 1474) stosują
    ten przepis odpowiednio do należności z tytułu składek.
    """
    swieta_zakres = swieta_ustawowe(dzien.year) | swieta_ustawowe(dzien.year + 1)
    while dzien.weekday() >= 5 or dzien in swieta_zakres:
        dzien += timedelta(days=1)
    return dzien


def termin_zapisu_przychodu(okres: str) -> date:
    """Ostatni dzień zapisu przychodów za `okres` ('RRRR-MM') w KPiR: 20. dzień miesiąca
    następującego po miesiącu uzyskania (§ 11 ust. 2 i § 14 rozporządzenia o KPiR,
    Dz.U. 2025 poz. 1299). Przypadający na sobotę, niedzielę albo święto przesuwa się na
    dzień roboczy (art. 12 § 5 Ordynacji podatkowej)."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    nastepny_rok, nastepny_miesiac = _nastepny_miesiac(rok, miesiac)
    dzien = _liczba_z_rejestru(rejestr_regul.ZAPIS_PRZYCHODU_KPIR_DZIEN, date(rok, miesiac, 1))
    return przesun_na_dzien_roboczy(date(nastepny_rok, nastepny_miesiac, dzien))


def ostrzezenie_zapisu_przychodu(okres: str, dzisiaj: date) -> str | None:
    """Zdanie o zapisie przychodu po terminie (`termin_zapisu_przychodu`), `None`, gdy
    termin jeszcze nie minął. Wpis zostaje w księdze: to tylko ostrzeżenie dla wołającego."""
    termin = termin_zapisu_przychodu(okres)
    if dzisiaj <= termin:
        return None
    return (
        f"Przychód za {okres} zapisano po terminie: do {termin.strftime('%d.%m.%Y')} "
        "(§ 11 ust. 2 rozporządzenia o KPiR, Dz.U. 2025 poz. 1299). Wpis został zapisany."
    )


def _nastepne_wystapienie_cykliczne(od_daty: date, klucz: str) -> tuple[date, date]:
    """Zwraca (data_ustawowa, data_efektywna) najbliższego, jeszcze
    nieminionego wystąpienia reguły cyklicznej `klucz` z rejestru liczonego
    od `od_daty` — porównanie po dacie EFEKTYWNEJ (po przesunięciu), nie
    ustawowej, żeby termin którego ustawowy dzień już minął, ale
    przesunięcie wypada dziś albo później, nie zniknął z listy."""
    rok, miesiac = od_daty.year, od_daty.month
    while True:
        ustawowa = date(rok, miesiac, _liczba_z_rejestru(klucz, _poczatek_okresu_przed(rok, miesiac)))
        efektywna = przesun_na_dzien_roboczy(ustawowa)
        if efektywna >= od_daty:
            return ustawowa, efektywna
        if miesiac == 12:
            rok, miesiac = rok + 1, 1
        else:
            miesiac += 1


def _nastepny_miesiac(rok: int, miesiac: int) -> tuple[int, int]:
    return (rok + 1, 1) if miesiac == 12 else (rok, miesiac + 1)


def _miesiac_pozniej(dzien: date) -> date:
    """Ten sam dzień miesiąca następnego; gdy go brak (31 → kwiecień), ostatni dzień."""
    rok, miesiac = _nastepny_miesiac(dzien.year, dzien.month)
    return date(rok, miesiac, min(dzien.day, calendar.monthrange(rok, miesiac)[1]))


def wystapienia(
    od: date, do: date, regula: tuple[str, str]
) -> list[tuple[str, Termin]]:
    """Wszystkie wystąpienia reguły miesięcznej dla okresów od miesiąca
    `od` włącznie, których data EFEKTYWNA (po przesunięciu na dzień
    roboczy) nie jest późniejsza niż `do`. Para `(okres 'RRRR-MM',
    termin)`: termin w dniu z rejestru (klucz `regula[0]`, wg okresu) miesiąca NASTĘPUJĄCEGO po okresie.

    `najblizsze` daje jedno, nieminione wystąpienie; ta funkcja daje
    przeszłe — z nich warstwa usług liczy zaległości."""
    klucz, opis = regula
    wynik: list[tuple[str, Termin]] = []
    rok, miesiac = od.year, od.month
    while True:
        rok_t, miesiac_t = _nastepny_miesiac(rok, miesiac)
        ustawowa = date(rok_t, miesiac_t, _liczba_z_rejestru(klucz, date(rok, miesiac, 1)))
        efektywna = przesun_na_dzien_roboczy(ustawowa)
        if efektywna > do:
            return wynik
        wynik.append(
            (f"{rok:04d}-{miesiac:02d}", Termin(data=efektywna, opis=opis, data_ustawowa=ustawowa))
        )
        rok, miesiac = rok_t, miesiac_t


#: Terminy roczne toru KPiR. Podstawy sprawdzone w ELI:
#: - zeznanie PIT-36L: art. 45 ust. 1 ustawy o PIT (t.j. Dz.U. 2026
#:   poz. 592) — „od dnia 15 lutego do dnia 30 kwietnia roku
#:   następującego po roku podatkowym”;
#: - roczne rozliczenie składki zdrowotnej: art. 81 ust. 2k ustawy o
#:   świadczeniach opieki zdrowotnej (t.j. Dz.U. 2025 poz. 1461) —
#:   dokument rozliczeniowy „za miesiąc, w którym upływa termin złożenia
#:   zeznania” z art. 45 ust. 1 PIT, czyli DRA za kwiecień, składana do
#:   20 maja (art. 47 ust. 1 pkt 4 ustawy o s.u.s.);
# - spis z natury: ust. 1 rozporządzenia w sprawie prowadzenia
#:   podatkowej księgi przychodów i rozchodów (Dz.U. 2025 poz. 1299) — „na
# koniec każdego roku podatkowego”; wycena: ust. 7 — „najpóźniej w
#:   terminie 14 dni od dnia zakończenia spisu z natury”.
#: Spisu i wyceny NIE przesuwa się na dzień roboczy: to stan na dzień i
#: termin z rozporządzenia, a przesunięcie byłoby błędem w stronę „jeszcze
# masz czas” (ten sam argument co w `najblizsze`).
def _rok_nastepnego(od_daty: date, miesiac: int, dzien: int, *, przesuwany: bool) -> int:
    rok = od_daty.year
    while True:
        ustawowa = date(rok, miesiac, dzien)
        efektywna = przesun_na_dzien_roboczy(ustawowa) if przesuwany else ustawowa
        if efektywna >= od_daty:
            return rok
        rok += 1


def rok_jpk_kpir_nastepny(od_daty: date) -> int:
    """Najbliższy rok `R`, dla którego termin JPK_PKPiR (30 kwietnia `R+1`,
    przesuwany na dzień roboczy) jeszcze nie minął. Czy za ten rok JPK
    obowiązuje, rozstrzyga wołający."""
    return _rok_nastepnego(od_daty, 4, 30, przesuwany=True) - 1


def termin_jpk_kpir(rok: int, uwaga: str = "", *, jpk_st: bool = True) -> tuple[date, str]:
    """`(data ustawowa, opis)` JPK_PKPiR, JPK_ST i dla ryczałtu JPK_EWP za
    `rok`. Termin to dzień upływu terminu złożenia zeznania (art. 24a ust. 1e pkt 1
    ustawy o PIT, art. 15 ust. 12 pkt 2 ustawy o ryczałcie), czyli 30 kwietnia
    roku następującego po roku podatkowym. Przesuwany jak inne terminy
    podatkowe (art. 12 § 5 Ordynacji podatkowej).

    Obowiązek za `rok` ustala wołający według art. 66 ust. 1 ustawy zmieniającej
    (Dz.U. 2021 poz. 2105, brzmienie po Dz.U. 2022 poz. 1265 i Dz.U. 2023 poz. 1059):
    od roku 2026 dla podatnika składającego JPK_V7M, od roku 2027 dla pozostałych.
    `jpk_st` to wynik zwolnienia z JPK_ST za `rok` (rozporządzenia z Dz.U. 2026 poz. 1695 i 1697,
    lata 2026–2028): bez JPK_ST termin nazywa tylko JPK_PKPiR.
    `uwaga` dokłada się do opisu w roku mieszanym."""
    if jpk_st:
        opis = f"JPK_PKPiR i JPK_ST (ryczałt: JPK_EWP) za {rok} r.: wysyłka do urzędu skarbowego"
    else:
        opis = f"JPK_PKPiR (ryczałt: JPK_EWP) za {rok} r.: wysyłka do urzędu skarbowego"
    if uwaga:
        opis = f"{opis}. {uwaga}"
    return date(rok + 1, 4, 30), opis


def regula_obowiazuje_do(regula: tuple[str, str], od_daty: date, koniec: date) -> bool:
    """Prawda, gdy najbliższy nieminiony termin cykliczny dotyczy okresu nie późniejszego
    niż miesiąc `koniec`. Okres to miesiąc PRZED miesiącem terminu (DRA, zaliczka, JPK za
    poprzedni miesiąc), więc po zakończeniu działalności termin za pierwszy miesiąc bez
    działalności przestaje istnieć. Termin ustawowy, nie efektywny, decyduje o okresie."""
    ustawowa, _ = _nastepne_wystapienie_cykliczne(od_daty, regula[0])
    if ustawowa.month == 1:
        okres = (ustawowa.year - 1, 12)
    else:
        okres = (ustawowa.year, ustawowa.month - 1)
    return okres <= (koniec.year, koniec.month)
def termin_wniosku_o_zwrot_skladki_zdrowotnej(rok_dochodu: int) -> date:
    """Termin wniosku RZS-R o zwrot nadpłaty z rozliczenia rocznego składki
    zdrowotnej za rok dochodu `rok_dochodu` (art. 81 ust. 2m–2o ustawy o
    świadczeniach): w terminie miesiąca od upływu terminu złożenia zeznania
    PIT za ten rok. Upływ to dzień po przesunięciu na dzień roboczy (art. 12
    Ordynacji podatkowej), więc miesiąc liczy się od tej daty, nie od 30.04
    ustawowego. Zwraca datę po przesunięciu."""
    zeznanie = przesun_na_dzien_roboczy(date(rok_dochodu + 1, 4, 30))
    return przesun_na_dzien_roboczy(_miesiac_pozniej(zeznanie))


def wniosek_o_zwrot_skladki_obowiazuje(rok_dochodu: int) -> bool:
    """Czy za `rok_dochodu` składa się wniosek RZS-R. Reguła czyta TERMIN wniosku, nie datę rozliczenia:
    wniosek za 2027 r. wypada 2.06.2028, a od 17.09.2027 zwrot idzie z urzędu bez wniosku. Przed początkiem
    kodowanego stanu prawnego (brak reguły) kalendarz nie wymyśla wniosku, więc zwraca `False`."""
    termin = termin_wniosku_o_zwrot_skladki_zdrowotnej(rok_dochodu)
    return rejestr_regul.obowiazuje_klucz(
        rejestr_regul.ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R, termin
    ) and rejestr_regul.wartosc(rejestr_regul.ZWROT_NADPLATY_SKLADKI_WNIOSEK_RZS_R, termin) == 1


def rok_wniosku_o_zwrot_skladki_nastepnego(od_daty: date) -> int:
    """Najbliższy rok dochodu `R`, którego termin wniosku RZS-R jeszcze nie minął. Wniosek ma własny termin
    (miesiąc po zeznaniu za R), więc nie znika z listy wraz z terminem DRA za kwiecień."""
    rok = od_daty.year - 2
    while termin_wniosku_o_zwrot_skladki_zdrowotnej(rok) < od_daty:
        rok += 1
    return rok


def rok_zeznania_nastepnego(od_daty: date) -> int:
    """Najbliższy rok `R`, za który zeznanie roczne PIT (30 kwietnia `R+1`, przesuwany na dzień
    roboczy) jeszcze nie minęło. Forma tego zeznania to forma z profilu na 1 stycznia `R`."""
    return _rok_nastepnego(od_daty, 4, 30, przesuwany=True) - 1


#: Nazwy z przepisów dla jednej formy opodatkowania z profilu. Wzory deklaracji (PIT-36L, PIT-36,
#: PIT-28) i nazwy wpłat zaliczkowych; ryczałt nie ma zaliczki PIT, tylko własną wpłatę.
@dataclass(frozen=True)
class OpisFormy:
    #: Wzór zeznania rocznego.
    zeznanie: str
    #: Nazwa wpłaty miesięcznej albo kwartalnej.
    zaliczka: str


OPISY_FORM: dict[str, OpisFormy] = {
    "liniowy": OpisFormy(zeznanie="PIT-36L", zaliczka="Zaliczka PIT-36L"),
    "skala": OpisFormy(zeznanie="PIT-36", zaliczka="Zaliczka PIT (PIT-36)"),
    "ryczalt": OpisFormy(
        zeznanie="PIT-28", zaliczka="Ryczałt od przychodów ewidencjonowanych"
    ),
}


def opis_formy(forma: str) -> OpisFormy:
    """Nazwy deklaracji rocznej i wpłaty dla formy z profilu. Forma spoza `OPISY_FORM` to odmowa:
    program nie podstawia PIT-36L za nieznaną formę."""
    try:
        return OPISY_FORM[forma]
    except KeyError:
        raise NieprawidloweDaneError(
            f"Forma opodatkowania „{forma}” nie ma nazw deklaracji w terminarzu.",
            kod="terminarz.forma_nieznana",
        ) from None


def zeznanie_roczne_opis(rok: int, forma: str) -> str:
    """Opis zeznania rocznego za `rok`: złożenie i wpłata podatku z zeznania (art. 45 ust. 1 i ust. 4
    pkt 1 ustawy o PIT; art. 21 ust. 2 pkt 2 ustawy o ryczałcie). Bez pauzy w opisie."""
    return f"Zeznanie {opis_formy(forma).zeznanie} za {rok} i wpłata podatku z zeznania"


def opis_kwartalu(okres: str) -> str:
    """Kwartał, za który płatna jest wpłata w miesiącu następującym po jego końcu, np. `2027-03` →
    `I kwartał 2027`. `okres` to RRRR-MM ostatniego miesiąca kwartału."""
    rok, miesiac = int(okres[:4]), int(okres[5:7])
    numer = {1: "I", 2: "II", 3: "III", 4: "IV"}[miesiac // 3 + (0 if miesiac % 3 == 0 else 1)]
    return f"{numer} kwartał {rok}"


def roczne_kpir(
    od_daty: date,
    *,
    jpk_za_rok: int | None,
    forma_zeznania: str | None,
    jpk_uwaga: str = "",
    jpk_st: bool = True,
    po_zakonczeniu: date | None = None,
) -> tuple[list[tuple[date, str]], list[tuple[date, str]]]:
    """`(przesuwane, nieprzesuwane)` — najbliższe nieminione terminy
    roczne toru KPiR, w postaci gotowej dla `najblizsze`
    (`terminy_jednorazowe`, `terminy_jednorazowe_nieprzesuwane`).
    `jpk_za_rok` to rok, za który JPK jest obowiązkowy i którego termin
    jeszcze nie minął (`None`, gdy nie ma takiego roku). `forma_zeznania` to forma z profilu
    na 1 stycznia roku zeznania; `None` (brak profilu) nie daje pozycji zeznania, wołający
    zgłasza brak. Podstawy: komentarz wyżej."""
    rok_pit = rok_zeznania_nastepnego(od_daty) + 1
    rok_dra = _rok_nastepnego(od_daty, 5, 20, przesuwany=True)
    rok_spisu = _rok_nastepnego(od_daty, 12, 31, przesuwany=False)
    # Wycena biegnie od zakończenia spisu z 31.12 roku poprzedniego.
    rok_wyceny = _rok_nastepnego(od_daty, 1, 14, przesuwany=False)
    przesuwane: list[tuple[date, str]] = []
    if forma_zeznania is not None:
        przesuwane.append(
            (
                date(rok_pit, 4, 30),
                zeznanie_roczne_opis(rok_pit - 1, forma_zeznania),
            )
        )
    przesuwane += [
        (
            date(rok_dra, 5, 20),
            "Roczne rozliczenie składki zdrowotnej za rok składkowy "
            f"02.{rok_dra - 1}–01.{rok_dra} — w ZUS DRA za kwiecień {rok_dra}",
        ),
    ]
    # Rok wniosku liczy się z jego własnego terminu, a nie z DRA: inaczej wniosek za 2026 zniknąłby po 20.05,
    # a jego termin wypada 31.05.
    rok_wniosku = rok_wniosku_o_zwrot_skladki_nastepnego(od_daty)
    if wniosek_o_zwrot_skladki_obowiazuje(rok_wniosku):
        przesuwane.append(
            (
                termin_wniosku_o_zwrot_skladki_zdrowotnej(rok_wniosku),
                f"Wniosek o zwrot nadpłaty składki zdrowotnej za {rok_wniosku} r. "
                "(RZS-R na eZUS) — tylko gdy wyszła nadpłata",
            )
        )
    if jpk_za_rok is not None:
        przesuwane.append(termin_jpk_kpir(jpk_za_rok, jpk_uwaga, jpk_st=jpk_st))
    nieprzesuwane = [
        (
            date(rok_spisu, 12, 31),
            f"Spis z natury (remanent) na koniec {rok_spisu} r. — sporządzenie i "
            "wpis do księgi (gdy są składniki z § 20 rozporządzenia: towary, "
            "materiały, produkcja w toku)",
        ),
        (
            date(rok_wyceny, 1, 14),
            f"Wycena spisu z natury z 31.12.{rok_wyceny - 1} — najpóźniej 14 dni "
            "od zakończenia spisu (spis zakończony później przesuwa ten dzień)",
        ),
    ]
    if po_zakonczeniu is not None:
        # Roczne zeznanie i rozliczenie ZUS za rok (rok składkowy) zostają tylko dla lat nie późniejszych
        # niż rok zakończenia.
        przesuwane = [(d, o) for d, o in przesuwane if d.year - 1 <= po_zakonczeniu.year]
        # Spis z 31.12 i jego wycena obowiązują nadal, gdy 31.12 wypada przed zakończeniem. Spis z dnia
        # zakończenia i jego wycenę podaje program z tej daty poza tą funkcją, więc tu ich nie ma.
        podstawy = (date(rok_spisu, 12, 31), date(rok_wyceny - 1, 12, 31))
        nieprzesuwane = [pozycja for pozycja, podstawa in zip(nieprzesuwane, podstawy) if podstawa < po_zakonczeniu]
    return przesuwane, nieprzesuwane


#: Informacja o cenach transferowych (TPR) toru JDG/PIT. Podstawa
#: sprawdzona w ELI: art. 23zf ust. 1 pkt 2 ustawy o PIT (t.j.
#: Dz.U. 2026 poz. 592) — informację składają podmioty obowiązane do
#: lokalnej dokumentacji (pkt 1) i realizujące transakcje z art. 23z pkt 1 do 2
#: lub 9 do 11 (pkt 2), „do końca jedenastego miesiąca” po zakończeniu
#: roku podatkowego, elektronicznie (ust. 1b). Rok R → 30.11.R+1,
# przesuwany na dzień roboczy jak inne terminy podatkowe (art. 12 
#: Ordynacji).
#: Od 1.01.2027 (Dz.U. 2026 poz. 1542 art. 4 pkt 3 lit. a) z art. 23z pkt 1 lit. a znika
#: wyraz „63a i”, a pkt 2 odsyła do art. 23z pkt 1, więc zakres transakcji się zmienia.
#: To PRZYPOMNIENIE, nie stwierdzenie obowiązku: przepis nie podaje progu
#: kwotowego i nie rozstrzygnięto, czy MF stosuje progi z art. 23w, a to,
#: czy faktury z znacznikiem TP są „transakcją kontrolowaną”, jest oceną
#: faktów. Dlatego opis każe sprawdzić, a które lata mają znacznik TP,
#: rozstrzyga wołający (ten moduł nie zna bazy).
def tpr_jdg(lata_z_tp: Sequence[int]) -> list[tuple[date, str]]:
    """Terminy informacji TPR (data ustawowa, opis) dla podanych lat
    podatkowych, w postaci gotowej dla `najblizsze`
    (`terminy_jednorazowe`, czyli z przesunięciem na dzień roboczy)."""
    return [
        (
            date(rok + 1, 11, 30),
            f"Informacja TPR za {rok} r. — sprawdź, czy obowiązek zachodzi "
            "(transakcje z podmiotem powiązanym, znacznik TP)",
        )
        for rok in sorted(set(lata_z_tp))
    ]


#: Informacja TPR spółki (księgi handlowe): art. 11t ust. 1 ustawy o CIT (t.j.
#: Dz.U. 2026 poz. 554, sprawdzone w ELI). Składa ją podmiot obowiązany do lokalnej
#: dokumentacji (art. 11k ust. 1) w zakresie transakcji objętych tym obowiązkiem
#: albo podmiot realizujący transakcje z art. 11n pkt 1 do 2 lub 10 do 12, w terminie
#: „do końca jedenastego miesiąca” po zakończeniu roku podatkowego, czyli okresu
#: obrotowego spółki. Progi dokumentacyjne (art. 11k ust. 2 i 2a) są kwotowe, a program
#: nie zna kwot transakcji, więc pozycja nie stwierdza obowiązku, tylko każe go sprawdzić.
#: Termin przesuwa się na dzień roboczy jak pozostałe terminy ustawowe (art. 12 § 5 Ordynacji).
def tpr_spolka(okresy_z_tp: Sequence[tuple[str, date]]) -> list[tuple[date, str]]:
    """Terminy informacji TPR spółki (data ustawowa, opis) dla okresów obrotowych
    `(nazwa, data_do)`, w których jest sprzedaż z podmiotem powiązanym. Termin to koniec
    jedenastego miesiąca po `data_do`: okres do 31.12.2027 daje 30.11.2028, a okres do
    30.06.2028 daje 31.05.2029. Przesunięcie na dzień roboczy robi `najblizsze`."""
    return [
        (
            _koniec_miesiaca_po(koniec, 11),
            (
                f"Informacja TPR za okres obrotowy „{nazwa}” (art. 11t ust. 1 ustawy o CIT)\n"
                "Sprawdź, czy przekroczono progi dokumentacyjne (art. 11k ust. 2 i 2a ustawy o CIT) "
                "albo czy transakcje są z art. 11n pkt 1 do 2 lub 10 do 12 (znacznik TP)."
            ),
        )
        for nazwa, koniec in okresy_z_tp
    ]


def _koniec_miesiaca_po(dzien: date, miesiace: int) -> date:
    """Ostatni dzień miesiąca oddalonego o `miesiace` od miesiąca `dzien`."""
    rok, miesiac = divmod(dzien.year * 12 + dzien.month - 1 + miesiace, 12)
    miesiac += 1
    return date(rok, miesiac, calendar.monthrange(rok, miesiac)[1])


def termin_cit8(dzien_bilansowy: date) -> date:
    """Termin złożenia CIT-8: koniec trzeciego miesiąca po dniu bilansowym (art. 27 ust. 1 ustawy o CIT).

    Liczony od dnia bilansowego okresu, nie od 31 grudnia: rok podatkowy spółki wolno przesunąć (migracja 0033),
    a wtedy kalendarzowe 30 kwietnia jest cudzą datą."""
    return _koniec_miesiaca_po(dzien_bilansowy, 3)


def pit4r_roczny(lata_z_lista_plac: Sequence[int]) -> list[tuple[date, str]]:
    """Terminy PIT-4R (data ustawowa, opis) dla lat, w których są zatwierdzone listy płac.

    Art. 38 ust. 1a i art. 42 ust. 1a ustawy o PIT: deklaracja w terminie do końca stycznia roku następującego
    po roku podatkowym. Data ustawowa to 31 stycznia; przesunięcie na dzień roboczy robi
    `najblizsze` (art. 12 § 5 Ordynacji podatkowej)."""
    return [
        (
            date(rok + 1, 1, 31),
            f"PIT-4R za {rok} r. — roczna deklaracja o zaliczkach płatnika (urząd skarbowy)",
        )
        for rok in sorted(set(lata_z_lista_plac))
    ]


def zus_iwa_roczny(
    lata: Sequence[int], potwierdzone_ciaglosc: Sequence[int] = ()
) -> list[tuple[date, str]]:
    """Terminy informacji ZUS-IWA (data ustawowa, opis) za lata, w których płatnik ma co najmniej
    10 ubezpieczonych do wypadkowego (art. 28 ust. 2 i art. 31 ust. 6 ustawy o ubezpieczeniach
    wypadkowych). Informację przekazuje się do 31 stycznia roku następującego po roku, za który
    jest. Przesunięcie na dzień roboczy robi `najblizsze`, tak jak przy PIT-4R.

    Obowiązek z art. 31 ust. 7 (zgłoszenie w ZUS nieprzerwanie przez cały rok) program nie sprawdza.
    Rok bez potwierdzenia człowieka dostaje w opisie zalecenie „sprawdź”, termin zostaje."""
    potwierdzone = set(potwierdzone_ciaglosc)
    wynik: list[tuple[date, str]] = []
    for rok in sorted(set(lata)):
        opis = (
            f"Informacja ZUS-IWA za {rok} r.: liczba ubezpieczonych zgłoszonych do wypadkowego "
            "(art. 31 ust. 6 ustawy o ubezpieczeniach wypadkowych)"
        )
        if rok not in potwierdzone:
            opis += (
                f". Sprawdź, czy płatnik był zgłoszony w ZUS nieprzerwanie od 1 stycznia do 31 grudnia "
                f"{rok} r. i przez co najmniej 1 dzień w styczniu (art. 31 ust. 7); potwierdź to na "
                "karcie kartoteki płacowej"
            )
        wynik.append((date(rok + 1, 1, 31), opis))
    return wynik


def zawiadomienie_stopy_roczne(lata_iwa: Sequence[int]) -> list[tuple[date, str]]:
    """Zawiadomienie ZUS o stopie wypadkowej na rok następny (data ustawowa, opis) za lata ZUS-IWA:
    płatnik z co najmniej 10 ubezpieczonymi dostaje stopę ustaloną przez ZUS, a ZUS zawiadamia o niej
    nie później niż 20 kwietnia (art. 28 ust. 2 i art. 32 ust. 1 ustawy o ubezpieczeniach wypadkowych).
    To termin urzędu, więc nie przesuwa się na dzień roboczy."""
    return [
        (
            date(rok + 1, 4, 20),
            f"Zawiadomienie ZUS o stopie wypadkowej na {rok + 1} r. (do 20 kwietnia, art. 32 ust. 1 "
            "ustawy o ubezpieczeniach wypadkowych): wpisz stopę ze zawiadomienia w Płacach",
        )
        for rok in sorted(set(lata_iwa))
    ]


def pit11_roczny(lata_z_wyplata: Sequence[int]) -> list[tuple[date, str]]:
    """Terminy PIT-11 (data ustawowa, opis) za lata z zatwierdzoną wypłatą.

    Art. 42g ust. 1 ustawy o PIT: informację przesyła się urzędowi skarbowemu do końca stycznia
    roku następującego po roku podatkowym (pkt 1), a podatnikowi do końca lutego (pkt 2).
    Przesunięcie na dzień roboczy robi `najblizsze` (art. 12 Ordynacji podatkowej)."""
    wynik: list[tuple[date, str]] = []
    for rok in sorted(set(lata_z_wyplata)):
        wynik.extend(_informacje_42g(rok, "PIT-11"))
    return wynik


def pit8c_roczny(lata: Sequence[int]) -> list[tuple[date, str]]:
    """Terminy PIT-8C (data ustawowa, opis) za lata podatkowe.

    Art. 42a ust. 1 w zw. z art. 42g ust. 1 ustawy o PIT: ten sam podział terminu co przy PIT-11.
    Przesunięcie na dzień roboczy robi `najblizsze` (art. 12 Ordynacji podatkowej)."""
    wynik: list[tuple[date, str]] = []
    for rok in sorted(set(lata)):
        wynik.extend(_informacje_42g(rok, "PIT-8C"))
    return wynik


def _informacje_42g(rok: int, nazwa: str) -> list[tuple[date, str]]:
    """Dwa terminy informacji z art. 42g ust. 1: urząd do 31 stycznia, podatnik do końca lutego."""
    koniec_lutego = date(rok + 1, 3, 1) - timedelta(days=1)
    return [
        (date(rok + 1, 1, 31), f"{nazwa} za {rok} r.: informacja o dochodach do urzędu skarbowego"),
        (koniec_lutego, f"{nazwa} za {rok} r.: informacja o dochodach do podatnika"),
    ]


def pit8ar_roczny(lata: Sequence[int]) -> list[tuple[date, str]]:
    """Termin PIT-8AR (data ustawowa, opis) za lata podatkowe.

    Art. 42 ust. 1a ustawy o PIT: płatnicy z art. 41 składają deklarację do końca stycznia
    roku następującego po roku podatkowym. Przesunięcie na dzień roboczy robi `najblizsze`."""
    return [
        (
            date(rok + 1, 1, 31),
            f"PIT-8AR za {rok} r.: roczna deklaracja o zryczałtowanym podatku (urząd skarbowy)",
        )
        for rok in sorted(set(lata))
    ]


def cit8e_roczny(lata: Sequence[int]) -> list[tuple[date, str]]:
    """Termin CIT-8E (data ustawowa, opis) za lata podatkowe w ryczałcie od dochodów spółek.

    Art. 28r ust. 1 ustawy o CIT: deklarację o dochodzie za rok podatkowy składa się do końca trzeciego miesiąca
    roku następnego, czyli do 31 marca. Przesunięcie na dzień roboczy robi `najblizsze`."""
    return [
        (
            date(rok + 1, 3, 31),
            f"CIT-8E za {rok} r.: deklaracja o dochodzie z ryczałtu od dochodów spółek (art. 28r ust. 1 ustawy o CIT)",
        )
        for rok in sorted(set(lata))
    ]


def pit4r_przy_zaprzestaniu(rok: int, data_zakonczenia: date) -> tuple[date, str]:
    """Termin PIT-4R za `rok` przy zaprzestaniu prowadzenia działalności (art. 38 ust. 1b ustawy o PIT).

    Płatnik, który zaprzestaje działalności przed końcem stycznia roku następującego po roku
    podatkowym, składa roczną deklarację w terminie do dnia zaprzestania. Ten dzień jest samym
    terminem, więc nie przesuwa się na dzień roboczy (zob. `terminy_jednorazowe_nieprzesuwane`).

    Data spoza okna od 1 stycznia `rok` do 31 stycznia `rok+1` to odmowa: wtedy obowiązuje zwykły
    termin z `pit4r_roczny`, a ta funkcja nie zgaduje."""
    if not date(rok, 1, 1) <= data_zakonczenia < date(rok + 1, 2, 1):
        raise NieprawidloweDaneError(
            f"Zaprzestanie {data_zakonczenia.strftime('%d.%m.%Y')} nie wchodzi w tryb PIT-4R "
            f"za {rok} r. przy zaprzestaniu (art. 38 ust. 1b). Obowiązuje zwykły termin 31 stycznia "
            f"{rok + 1} r.",
            kod="terminarz.pit4r_zaprzestanie",
        )
    return (
        data_zakonczenia,
        f"PIT-4R za {rok} r. przy zaprzestaniu działalności: złożyć do dnia zaprzestania "
        "(art. 38 ust. 1b ustawy o PIT)",
    )


def pit11_na_wniosek(data_wniosku: date) -> tuple[date, str]:
    """Termin PIT-11 po wniosku podatnika (data ustawowa, opis).

    Art. 39 ust. 2 ustawy o PIT: po ustaniu poboru zaliczek w ciągu roku płatnik w terminie 14 dni
    od złożenia wniosku sporządza i przekazuje informację (urząd i podatnik). Data wniosku
    to dzień jego złożenia, więc termin to ta data plus 14 dni, także po końcu roku. Terminy z art. 42g ust. 1
    są osobno w `pit11_roczny`, więc wcześniejszy z nich pozostaje widoczny."""
    return (
        data_wniosku + timedelta(days=14),
        f"PIT-11 po wniosku z {data_wniosku.strftime('%d.%m.%Y')}: informacja w 14 dni (art. 39 ust. 2)",
    )


#: Termin jednorazowy: (data ustawowa, opis), a dla terminu, który program dokumentu nie wytwarza,
#: także (data ustawowa, opis, polecenie naprawy) — patrz `Termin.naprawa`.
TerminJednorazowy = tuple[date, str] | tuple[date, str, str]


def najblizsze(
    od_daty: date,
    *,
    reguly_cykliczne: Sequence[tuple[str, str]] | None = None,
    terminy_jednorazowe: Sequence[TerminJednorazowy] | None = None,
    terminy_jednorazowe_nieprzesuwane: Sequence[TerminJednorazowy] | None = None,
) -> list[Termin]:
    """Najbliższe terminy liczone od `od_daty` (włącznie): dla każdej
    reguły cyklicznej najbliższe jeszcze nieminione wystąpienie, plus
    każdy termin jednorazowy, którego data efektywna nie minęła.
    Wynik posortowany rosnąco po dacie efektywnej.

    `terminy_jednorazowe_nieprzesuwane` idą tą samą drogą, ale BEZ
    `przesun_na_dzien_roboczy`: art. 12 Ordynacji podatkowej mówi o
    terminach PODATKOWYCH, a nie każdy termin w tym programie taki jest.
    Sporządzenie sprawozdania finansowego to obowiązek z art. 52 ust. 1
    ustawy o rachunkowości i Ordynacji nie podlega — przesunięcie go na
    poniedziałek byłoby błędem w stronę „jeszcze masz czas":
    `data_ustawowa` równa się wtedy `data`, bo przesunięcia nie
    było.

    KTÓRE terminy policzyć, rozstrzyga WOŁAJĄCY. Ten moduł
    umie przesuwać daty na dni robocze i szukać najbliższego wystąpienia
    reguły miesięcznej — i to jest cała jego wiedza. Nie wie i nie ma
    prawa wiedzieć, jaką księgę prowadzi podmiot: gdyby wiedział, ten sam
    warunek o formie prawnej stałby w dwóch warstwach naraz, a pilnuje
    tego test `test_terminarz_neutralny_wobec_formy_prawnej`.

    Pominięcie `reguly_cykliczne` daje zestaw zastany (`_REGULY_CYKLICZNE`),
    patrz komentarz przy tej stałej. Terminów jednorazowych nie ma domyślnie:
    roczne i jednorazowe daty podaje wołający, który zna ich podstawę."""
    terminy: list[Termin] = []

    for klucz, opis in (
        _REGULY_CYKLICZNE if reguly_cykliczne is None else reguly_cykliczne
    ):
        ustawowa, efektywna = _nastepne_wystapienie_cykliczne(od_daty, klucz)
        terminy.append(Termin(data=efektywna, opis=opis, data_ustawowa=ustawowa))

    for ustawowa, opis, *reszta in terminy_jednorazowe or ():
        efektywna = przesun_na_dzien_roboczy(ustawowa)
        if efektywna >= od_daty:
            terminy.append(
                Termin(data=efektywna, opis=opis, data_ustawowa=ustawowa, naprawa=reszta[0] if reszta else None)
            )

    for ustawowa, opis, *reszta in terminy_jednorazowe_nieprzesuwane or ():
        if ustawowa >= od_daty:
            terminy.append(
                Termin(data=ustawowa, opis=opis, data_ustawowa=ustawowa, naprawa=reszta[0] if reszta else None)
            )

    terminy.sort(key=lambda t: t.data)
    return terminy
