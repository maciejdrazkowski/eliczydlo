"""Estoński CIT (ryczałt od dochodów spółek): warunki wejścia, terminy, podatek i pomniejszenie PIT.

Przepisy: rozdział 6b ustawy o CIT (art. 28h–28t) i art. 30a ust. 19 ustawy o PIT. Program nie
wybiera formy za podatnika. Wejście opiera się na oświadczeniach człowieka (każdy warunek z
art. 28j i 28k) i na zawiadomieniu ZAW-RD, którego data decyduje o terminie. Program nie zgaduje
stawki: mały podatnik albo rozpoczynający wskazuje ją człowiek, a brak wartości z rejestru to
odmowa, nie wartość domyślna.

- art. 28j ust. 1 pkt 7: zawiadomienie o wyborze ryczałtu do końca pierwszego miesiąca pierwszego
  roku podatkowego, w którym ma być opodatkowany ryczałtem.
- art. 28j ust. 5 (uchylony od 1.01.2027 przez DU/2026/1585): wybór w trakcie roku. Od 2027
  wybór możliwy wyłącznie od początku roku podatkowego albo od dnia rozpoczęcia działalności.
- art. 28n i 28m: podstawa to podział zysku (rok uchwały), pokrycie straty, ukryte zyski i wydatki
  niezwiązane z działalnością (miesiąc wypłaty lub wydatku).
- art. 28o ust. 1: 10 % dla małego podatnika i rozpoczynającego, 20 % dla pozostałych.
- art. 28t ust. 1 pkt 1: podział zysku płacony do końca trzeciego miesiąca roku następującego po
  roku uchwały. Pkt 4: ukryte zyski i wydatki do 20. dnia miesiąca następującego po miesiącu
  zdarzenia.
- art. 30a ust. 19: pomniejszenie PIT wspólnika o 90 % (stawka 10 %) albo 70 % (stawka 20 %)
  iloczynu udziału wspólnika i ryczałtu od zysku podzielonego.
"""

from __future__ import annotations

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from eliczydlo.bledy import PodatkiError
from eliczydlo.podatki import rejestr_regul
from eliczydlo.terminarz import model as terminarz_model

RODZAJ_PODZIELONY_ZYSK = "podzielony_zysk"
RODZAJ_POKRYCIE_STRAT = "pokrycie_strat"
RODZAJ_UKRYTE_ZYSKI = "ukryte_zyski"
RODZAJ_WYDATKI_NIEZWIAZANE = "wydatki_niezwiazane"
RODZAJE_PODSTAWY: tuple[str, ...] = (
    RODZAJ_PODZIELONY_ZYSK,
    RODZAJ_POKRYCIE_STRAT,
    RODZAJ_UKRYTE_ZYSKI,
    RODZAJ_WYDATKI_NIEZWIAZANE,
)
#: Pozycje z uchwały o podziale albo pokryciu: rok zysku jest ich częścią i termin liczy się od uchwały.
RODZAJE_Z_UCHWALA: tuple[str, ...] = (RODZAJ_PODZIELONY_ZYSK, RODZAJ_POKRYCIE_STRAT)

#: Ten sam zbiór co `profil_cit.status_podatnika` bez `ryczalt`: formę programu wskazuje
#: kartoteka, a stawkę ryczałtu wskazuje ten status (zawiadomienie zapisuje go osobno).
STATUSY_STAWKI: tuple[str, ...] = ("maly", "rozpoczynajacy", "pozostaly")
#: Etykiety dla okien i stron: ten sam tekst w każdym kanale.
ETYKIETY_STATUSU: dict[str, str] = {
    "maly": "mały podatnik, stawka 10 %",
    "rozpoczynajacy": "rozpoczynający działalność, stawka 10 %",
    "pozostaly": "pozostały, stawka 20 %",
}
ETYKIETY_RODZAJU: dict[str, str] = {
    RODZAJ_PODZIELONY_ZYSK: "podział zysku z uchwały",
    RODZAJ_POKRYCIE_STRAT: "pokrycie straty z uchwały",
    RODZAJ_UKRYTE_ZYSKI: "ukryte zyski (wypłata bez uchwały)",
    RODZAJ_WYDATKI_NIEZWIAZANE: "wydatki niezwiązane z działalnością",
}

#: Podział zysku płaci się do końca trzeciego miesiąca roku następnego po uchwale (art. 28t ust. 1 pkt 1).
MIESIAC_PLATNOSCI_PODZIALU = 3


@dataclass(frozen=True)
class Oswiadczenie:
    """Jeden warunek wejścia w ryczałt, który człowiek potwierdza albo odrzuca."""

    kod: str
    tekst: str
    podstawa: str


#: Warunki wejścia z art. 28j ust. 1 pkt 2–6 i art. 28k ust. 1 (brzmienie po DU/2026/1585 od 1.01.2027).
#: Pkt 1 uchylony, pkt 7 to zawiadomienie ZAW-RD i jest osobnym krokiem usługi, nie oświadczeniem.
OSWIADCZENIA: tuple[Oswiadczenie, ...] = (
    Oswiadczenie(
        "przychody_pasywne_ponizej_50",
        "Mniej niż 50 % przychodów z działalności w poprzednim roku podatkowym, liczonych z VAT, "
        "pochodzi z wierzytelności, odsetek i pożytków od pożyczek, części odsetkowej raty leasingowej, "
        "poręczeń i gwarancji, praw autorskich i przemysłowych, instrumentów finansowych oraz z transakcji "
        "z podmiotami powiązanymi bez wartości dodanej.",
        "art. 28j ust. 1 pkt 2 (w pierwszym roku podatkowym warunek uznaje się za spełniony, ust. 2 pkt 1)",
    ),
    Oswiadczenie(
        "zatrudnienie_lub_wydatki",
        "Spółka zatrudnia na umowę o pracę co najmniej 3 osoby w przeliczeniu na pełne etaty przez 300 dni "
        "roku podatkowego (albo 82 % dni roku niekalendarzowego), albo ponosi miesięcznie wydatki na "
        "wynagrodzenia z umów z co najmniej 3 osobami w kwocie co najmniej trzykrotności przeciętnego "
        "wynagrodzenia w sektorze przedsiębiorstw. Mały podatnik w pierwszym roku ryczałtu spełnia ten warunek, "
        "gdy zatrudnia na umowę o pracę co najmniej 1 osobę w pełnym etacie albo gdy ponosi miesięcznie wydatki "
        "na wynagrodzenia z umów innych niż o pracę co najmniej 1 osoby w kwocie co najmniej przeciętnego "
        "wynagrodzenia w sektorze przedsiębiorstw i jest płatnikiem podatku albo składek. Podatnik rozpoczynający "
        "działalność nie odpowiada na ten warunek w roku rozpoczęcia i dwóch kolejnych latach, ale od drugiego "
        "roku podatkowego ma co roku zwiększać zatrudnienie o co najmniej 1 etat, aż do osiągnięcia wielkości "
        "z tego przepisu. Program tego obowiązku nie pilnuje.",
        "art. 28j ust. 1 pkt 3 lit. a i b (w brzmieniu DU/2026/1585); ust. 2 pkt 2 i ust. 3 dla rozpoczynającego "
        "i małego podatnika",
    ),
    Oswiadczenie(
        "wspolnicy_osoby_fizyczne",
        "Spółka z ograniczoną odpowiedzialnością, akcyjna, prosta spółka akcyjna, komandytowa albo "
        "komandytowo-akcyjna, której udziałowcami, akcjonariuszami lub wspólnikami są wyłącznie osoby "
        "fizyczne nieposiadające praw z fundacji, trustu albo podobnego stosunku (z wyjątkiem fundatorów "
        "i beneficjentów fundacji rodzinnej).",
        "art. 28j ust. 1 pkt 4",
    ),
    Oswiadczenie(
        "brak_udzialow_w_innych_podmiotach",
        "Spółka nie posiada udziałów (akcji) w kapitale innej spółki, tytułów uczestnictwa w funduszu "
        "inwestycyjnym ani ogółu praw i obowiązków w spółce niebędącej osobą prawną, ani praw z fundacji, "
        "trustu lub podobnego stosunku.",
        "art. 28j ust. 1 pkt 5",
    ),
    Oswiadczenie(
        "brak_sprawozdan_msr",
        "Spółka nie sporządza za okres opodatkowania ryczałtem sprawozdania finansowego według MSR "
        "(art. 45 ust. 1a i 1b ustawy o rachunkowości).",
        "art. 28j ust. 1 pkt 6",
    ),
    Oswiadczenie(
        "brak_wylaczen_art_28k",
        "Spółka nie jest przedsiębiorstwem finansowym ani instytucją pożyczkową, nie osiąga dochodów z art. 17 "
        "ust. 1 pkt 34 i 34a, nie jest w upadłości ani likwidacji i nie powstała z połączenia, podziału "
        "ani wkładu niepieniężnego w rozumieniu art. 28k ust. 1 pkt 5 i 6.",
        "art. 28k ust. 1",
    ),
)
KODY_OSWIADCZEN: tuple[str, ...] = tuple(o.kod for o in OSWIADCZENIA)
#: Warunki, których nie dotyczy podatnik w roku rozpoczęcia działalności i dwóch kolejnych latach (art. 28j ust. 2 pkt 2).
#: Dla nich program nie wymaga odpowiedzi i nie blokuje zawiadomienia, bo „nie” nie przekreśla wejścia.
KODY_NIEDOTYCZACE_ROZPOCZECIA: tuple[str, ...] = ("zatrudnienie_lub_wydatki",)


def oswiadczenie(kod: str) -> Oswiadczenie:
    for o in OSWIADCZENIA:
        if o.kod == kod:
            return o
    raise PodatkiError(
        f"Nie ma warunku {kod!r}. Dozwolone: {', '.join(KODY_OSWIADCZEN)}.",
        kod="podatki.estonski_nieznany_warunek",
    )


def rok_bez_zatrudnienia(okres_od: date, data_rozpoczecia: date | None) -> bool:
    """Czy ryczałt od `okres_od` przypada na rok rozpoczęcia działalności albo na dwa kolejne lata (art. 28j ust. 2
    pkt 2 ustawy o CIT). Bez daty rozpoczęcia to „nie”: warunek trzeba wypełnić, program nie zgaduje roku startu."""
    return data_rozpoczecia is not None and data_rozpoczecia.year <= okres_od.year <= data_rozpoczecia.year + 2


def oswiadczenia_dla_okresu(okres_od: date, data_rozpoczecia: date | None) -> tuple[Oswiadczenie, ...]:
    """Warunki, na które za ten okres trzeba odpowiedzieć. W roku rozpoczęcia i dwóch kolejnych latach pomija
    warunek zatrudnienia, niezależnie od statusu stawki."""
    if rok_bez_zatrudnienia(okres_od, data_rozpoczecia):
        return tuple(o for o in OSWIADCZENIA if o.kod not in KODY_NIEDOTYCZACE_ROZPOCZECIA)
    return OSWIADCZENIA


def niespelnione(
    odpowiedzi: Mapping[str, bool], *, okres_od: date, data_rozpoczecia: date | None
) -> tuple[Oswiadczenie, ...]:
    """Warunki wymagane za ten okres, na które człowiek odpowiedział „nie” albo których nie wypełnił."""
    return tuple(
        o for o in oswiadczenia_dla_okresu(okres_od, data_rozpoczecia) if odpowiedzi.get(o.kod) is not True
    )


def stawka_klucz(status: str) -> str:
    """Klucz rejestru reguł stawki ryczałtu dla statusu (art. 28o ust. 1)."""
    if status in ("maly", "rozpoczynajacy"):
        return rejestr_regul.CIT_EST_STAWKA_MALY
    if status == "pozostaly":
        return rejestr_regul.CIT_EST_STAWKA_POZOSTALY
    raise PodatkiError(
        f"Status stawki {status!r} nie jest znany. Dozwolone: {', '.join(STATUSY_STAWKI)}.",
        kod="podatki.estonski_status",
    )


def stawka(status: str, na_dzien: date) -> Decimal:
    return rejestr_regul.wartosc(stawka_klucz(status), na_dzien)


def _zaokragl_do_zlotych(wartosc: Decimal) -> int:
    """Pełne złote, połówki w górę (art. 63 § 1 Ordynacji podatkowej)."""
    return int(wartosc.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def podatek_okresu_grosze(podstawa_okresu_grosze: int, status: str, na_dzien: date) -> int:
    """Należny ryczałt okresu w groszach: podstawa okresu (miesiąc albo rok uchwały) zaokrąglona do pełnych
    złotych, a od niej podatek zaokrąglony do pełnych złotych (art. 28o i art. 63 § 1 OP). Pozycjom okresu
    przypisuje się udział w tej kwocie, nie liczy się ich osobno."""
    podstawa_zl = _zaokragl_do_zlotych(Decimal(podstawa_okresu_grosze) / 100)
    return _zaokragl_do_zlotych(Decimal(podstawa_zl) * stawka(status, na_dzien)) * 100


def pomniejszenie_pit_grosze(cit_grosze: int, udzial_bps: int, status: str, na_dzien: date) -> int:
    """Pomniejszenie PIT wspólnika z art. 30a ust. 19 w groszach, zaokrąglone do pełnych złotych.

    90 % (stawka 10 %) albo 70 % (stawka 20 %) iloczynu udziału wspólnika w zysku i ryczałtu od
    zysku podzielonego. Udział w punktach bazowych (10000 = 100 %)."""
    klucz = (
        rejestr_regul.PIT_EST_POMNIEJSZENIE_POZOSTALY
        if status == "pozostaly"
        else rejestr_regul.PIT_EST_POMNIEJSZENIE_MALY
    )
    wspolczynnik = rejestr_regul.wartosc(klucz, na_dzien)
    surowe = Decimal(cit_grosze) / 100 * Decimal(udzial_bps) / 10000 * wspolczynnik
    return int(surowe.quantize(Decimal("1"), rounding=ROUND_HALF_UP)) * 100


def koniec_pierwszego_miesiaca(okres_od: date) -> date:
    """Ostatni dzień pierwszego miesiąca roku podatkowego zaczynającego się `okres_od`."""
    return date(okres_od.year, okres_od.month, calendar.monthrange(okres_od.year, okres_od.month)[1])


def termin_zawiadomienia(okres_od: date) -> date:
    """Ostatni dzień ZAW-RD: koniec pierwszego miesiąca roku podatkowego, a gdy przypada na sobotę, niedzielę
    albo dzień ustawowo wolny od pracy, następny dzień roboczy (art. 12 § 5 Ordynacji podatkowej)."""
    return terminarz_model.przesun_na_dzien_roboczy(koniec_pierwszego_miesiaca(okres_od))


def sprawdz_termin_zawiadomienia(okres_od: date, data_zlozenia: date) -> None:
    """ZAW-RD w terminie z art. 28j ust. 1 pkt 7 ustawy o CIT (termin z `termin_zawiadomienia`)."""
    termin = termin_zawiadomienia(okres_od)
    if data_zlozenia > termin:
        raise PodatkiError(
            f"Zawiadomienie ZAW-RD z {data_zlozenia.isoformat()} jest po terminie: upływa "
            f"{termin.isoformat()} (koniec pierwszego miesiąca roku podatkowego od "
            f"{okres_od.isoformat()}, art. 28j ust. 1 pkt 7 ustawy o CIT, z przesunięciem z dnia wolnego, "
            "art. 12 § 5 OP). Po terminie program nie wybiera ryczałtu. Spółka pozostaje na zasadach ogólnych.",
            kod="podatki.estonski_zaw_po_terminie",
        )


def sprawdz_wybor_w_roku(okres_od: date, data_rozpoczecia: date | None) -> None:
    """Od 1.01.2027 wybór ryczałtu w trakcie roku nie jest możliwy (DU/2026/1585 uchyla art. 28j ust. 5).

    Dozwolony początek: 1 stycznia roku albo dzień rozpoczęcia działalności. Wybór w trakcie roku
    w 2026 wymagałby zamknięcia ksiąg na dzień poprzedzający pierwszy miesiąc ryczałtu, czego program
    nie sprawdza, więc też odmawia."""
    if okres_od.month == 1 and okres_od.day == 1:
        return
    if data_rozpoczecia is not None and okres_od == data_rozpoczecia:
        return
    raise PodatkiError(
        f"Ryczałt od {okres_od.isoformat()} jest wyborem w trakcie roku, którego program nie obsługuje. "
        "Od 1.01.2027 przepis wyboru w trakcie roku jest uchylony (DU/2026/1585). Ryczałt można wybrać "
        "od 1 stycznia roku albo od dnia rozpoczęcia działalności.",
        kod="podatki.estonski_wybor_w_roku",
    )


def sprawdz_status_stawki(status: str, okres_od: date, data_rozpoczecia: date | None) -> None:
    """„Rozpoczynający” to tylko pierwszy rok działalności, więc musi się zaczynać dniem jej rozpoczęcia."""
    if status not in STATUSY_STAWKI:
        raise PodatkiError(
            f"Status stawki {status!r} nie jest znany. Dozwolone: {', '.join(STATUSY_STAWKI)}.",
            kod="podatki.estonski_status",
        )
    if status == "rozpoczynajacy" and okres_od != data_rozpoczecia:
        raise PodatkiError(
            "Stawka 10 % dla podatnika rozpoczynającego działalność przysługuje w roku, który zaczyna "
            "się dniem rozpoczęcia działalności. Data rozpoczęcia w konfiguracji to "
            f"{data_rozpoczecia.isoformat() if data_rozpoczecia else 'nieustawiona'}, a ryczałt od "
            f"{okres_od.isoformat()}.",
            kod="podatki.estonski_rozpoczynajacy",
        )


def sprawdz_status_roku(status: str, rok: int, data_rozpoczecia: date | None) -> None:
    """Status stawki za rok podatkowy (art. 28o ust. 1). „Rozpoczynający” przysługuje tylko w roku rozpoczęcia
    działalności, więc status za inny rok z tą wartością to odmowa."""
    if status not in STATUSY_STAWKI:
        raise PodatkiError(
            f"Status stawki {status!r} nie jest znany. Dozwolone: {', '.join(STATUSY_STAWKI)}.",
            kod="podatki.estonski_status",
        )
    if status == "rozpoczynajacy" and (data_rozpoczecia is None or data_rozpoczecia.year != rok):
        raise PodatkiError(
            "Stawka 10 % dla podatnika rozpoczynającego działalność przysługuje tylko w roku rozpoczęcia "
            f"działalności. Data rozpoczęcia w konfiguracji to "
            f"{data_rozpoczecia.isoformat() if data_rozpoczecia else 'nieustawiona'}, a status podano za {rok} rok.",
            kod="podatki.estonski_rozpoczynajacy",
        )


def termin_podzialu(rok_uchwaly: int) -> date:
    """Podział zysku płaci się do końca trzeciego miesiąca roku następującego po roku uchwały (art. 28t ust. 1 pkt 1)."""
    return terminarz_model.przesun_na_dzien_roboczy(date(rok_uchwaly + 1, MIESIAC_PLATNOSCI_PODZIALU, 31))


def termin_ukrytych_zyskow(data_zdarzenia: date) -> date:
    """Ukryte zyski i wydatki płaci się do 20. dnia miesiąca następującego po zdarzeniu (art. 28t ust. 1 pkt 4)."""
    return terminarz_model.termin_zryczaltowanego_podatku(data_zdarzenia).data
